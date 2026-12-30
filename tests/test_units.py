import asyncio
import os
import time

import pytest

from eyeline.conversation import local_command, utf16
from eyeline.hub import REPLAY_SECONDS, GlassesError, Hub
from eyeline.labels import cue_text, tool_label
from eyeline.media import ImageStore, decode_data_url
from eyeline.speech import MAX_SPOKEN_CHARS, SentenceChunker, Speech, clean_transcript, speakable
from eyeline.transport import describe_approval, describe_message
from helpers import PNG, FakeBackend, FakeSocket, until


def test_local_commands_match_whole_requests_only():
    for text in ("new conversation", "Start a new chat.", "گفتگوی جدید", "forget this"):
        assert local_command(text) == "reset"
    for text in ("stop", "Never mind.", "بس کن"):
        assert local_command(text) == "stop"
    for text in ("read it again", "please repeat that", "دوباره بخون"):
        assert local_command(text) == "replay"
    for text in ("stop the music", "read it again to Dana", "how do I start a new conversation with my boss"):
        assert local_command(text) is None


def test_tool_labels_are_friendly():
    assert tool_label("eyeline_capture_photo") == "Looking"
    assert tool_label("mcp__ha__turn_on") == "Controlling your home"
    assert tool_label("mcp__ha__get_state") == "Checking your home"
    assert tool_label("terminal", "notmuch search tag:unread") == "Checking email"
    assert tool_label("terminal", "ls") == "Working"
    assert tool_label("mystery_tool") == "Working"
    assert cue_text("Checking email") == "One moment, checking email."


def test_chunker_releases_whole_sentences():
    chunker = SentenceChunker()
    assert chunker.push("It is 3.5 deg") == []
    assert chunker.push("rees. Bring a") == ["It is 3.5 degrees."]
    assert chunker.push(" coat! ") == [" Bring a coat!"]
    assert chunker.flush() == " "


def test_chunker_keeps_code_whole():
    chunker = SentenceChunker()
    assert chunker.push("Run this:\n```sh\nls. ") == ["Run this:\n"]
    assert chunker.push("-la\n```\nDone.\n") == ["```sh\nls. -la\n```", "\nDone."]
    assert chunker.flush() == "\n"


def test_speakable_strips_markup_and_caps_length():
    assert speakable("**Hi** [there](https://x.y) https://a.b `now`\n```\ncode\n```") == "Hi there now"
    long = speakable("This is a sentence. " * 400)
    assert len(long) <= MAX_SPOKEN_CHARS and long.endswith(".")


def test_clean_transcript():
    assert clean_transcript("[background noise]") == ""
    assert clean_transcript("(music) turn it off") == "turn it off"
    assert clean_transcript("...") == ""


def test_utf16_counts_like_a_browser():
    assert utf16("a😀") == 3


def test_describe_approval():
    text = "⚠️ Hermes wants to run a command\n\n```\nrm -rf /tmp/x\n```\nWhy it was flagged: delete in root path\nMore."
    assert describe_approval(text) == ("delete in root path", "rm -rf /tmp/x")
    assert describe_approval("Allow this?") == ("Allow this?", "")


def test_scheduled_jobs_show_their_name_not_the_chat_wrapper():
    wrapped = (
        "Cronjob Response: leave\n(job_id: 83894b45bd37)\n-------------\n\nTime to leave.\n\nTake keys.\n\n"
        'To stop or manage this job, send me a new message (e.g. "stop reminder leave").'
    )
    assert describe_message(wrapped) == ("leave", "Time to leave.\n\nTake keys.")
    assert describe_message("Your bus is late") == ("Hermes", "Your bus is late")


async def test_hub_replays_only_missed_messages_and_never_requests():
    now = [0.0]
    hub, first, second = Hub(clock=lambda: now[0]), FakeSocket(), FakeSocket()
    hub.attach(first, {"type": "hello"})
    hub.send({"type": "delta", "text": "one"})
    waiting = asyncio.create_task(hub.request("photo", {}, 5))
    await asyncio.sleep(0)
    hub.detach(first)
    with pytest.raises(GlassesError, match="disconnected"):
        await waiting
    hub.send({"type": "delta", "text": "two"})
    hub.attach(second, {"type": "hello"}, hub.epoch, 1)
    assert [m.get("text") or m["type"] for m in second.sent] == ["hello", "two"]

    other = FakeSocket()
    hub.attach(other, {"type": "hello"}, "another-epoch", 0)
    assert len(other.sent) == 1 and second.closed == 4000

    now[0] = REPLAY_SECONDS + 1
    late = FakeSocket()
    hub.attach(late, {"type": "hello"}, hub.epoch, 1)
    assert [m["type"] for m in late.sent] == ["hello", "ping"]


async def test_hub_requests():
    hub, socket = Hub(), FakeSocket()
    with pytest.raises(GlassesError, match="not open"):
        await hub.request("photo", {}, 1)
    hub.attach(socket, {"type": "hello"})
    waiting = asyncio.create_task(hub.request("confirm", {"question": "?"}, 1))
    await asyncio.sleep(0)
    hub.resolve({"id": socket.of("request")[0]["id"], "ok": True, "result": {"confirmed": True}})
    assert await waiting == {"confirmed": True}
    assert not socket.of("cancel")
    with pytest.raises(GlassesError, match="in time"):
        await hub.request("photo", {}, 0.01)
    assert socket.of("cancel")


def test_images(tmp_path):
    assert decode_data_url(PNG)[0] == "image/png"
    for bad in ("data:text/html;base64,aGk=", "https://x.y/a.png", "data:image/png;base64,a"):
        with pytest.raises(ValueError):
            decode_data_url(bad)
    store = ImageStore(tmp_path / "images", retention_days=1)
    source = tmp_path / "chart.png"
    source.write_bytes(b"png")
    image_id = store.add(str(source))
    assert store.load(image_id) == ("image/png", b"png")
    assert store.load("../../etc/passwd") is None
    (tmp_path / "notes.txt").write_text("private")
    assert store.add(str(tmp_path / "notes.txt")) is None
    saved = next((tmp_path / "images").iterdir())
    os.utime(saved, (time.time() - 90_000,) * 2)
    store.purge()
    assert store.load(image_id) is None


async def test_speech_is_lazy_and_leaves_no_files(tmp_path):
    backend = FakeBackend(tmp_path)
    speech = Speech(backend, tmp_path / "recordings")
    assert await speech.transcribe(b"audio", "audio/webm;codecs=opus") == "hello"
    assert backend.recording.suffix == ".webm" and not backend.recording.exists()
    assert speech.prepare("```\ncode\n```") is None
    for _ in range(2):
        cue = speech.prepare("One moment.", cache=True)
        assert backend.spoken in ([], ["One moment."])
        assert await speech.audio(cue) == ("audio/mpeg", b"One moment.")
    assert backend.spoken == ["One moment."]
    assert await speech.audio("unknown") is None
    assert not list(tmp_path.glob("*.mp3"))


async def test_until_helper_times_out():
    with pytest.raises(TimeoutError):
        await until(lambda: False, 0.02)
