import asyncio
import os
import shutil
import threading
import time

import pytest

from helpers import PNG, FakeBackend, FakeSocket, NewerBackend, read, until
from pinchlight.conversation import local_command, utf16
from pinchlight.hub import REPLAY_SECONDS, GlassesError, Hub
from pinchlight.labels import cue_text, tool_label
from pinchlight.languages import SpokenLanguages
from pinchlight.media import ImageStore, decode_data_url
from pinchlight.speech import MAX_SPOKEN_CHARS, SentenceChunker, SentenceGrouper, Speech, clean_transcript, speakable
from pinchlight.transport import describe_approval, describe_message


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
    assert tool_label("pinchlight_capture_photo") == "Looking"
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
    assert not hub.can_resume(hub.epoch, 1) and hub.can_resume(hub.epoch, 2)
    hub.send({"type": "delta", "text": "three"})
    assert hub.can_resume(hub.epoch, 2) and not hub.can_resume(hub.epoch, 1)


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
        assert await read(await speech.audio(cue)) == ("audio/mpeg", b"One moment.")
    assert backend.spoken == ["One moment."]
    assert await speech.audio("unknown") is None
    assert not list(tmp_path.glob("*.mp3"))


async def test_until_helper_times_out():
    with pytest.raises(TimeoutError):
        await until(lambda: False, 0.02)


def grouped(text):
    chunker, grouper = SentenceChunker(), SentenceGrouper()
    groups = [group for part in [*chunker.push(text), chunker.flush()] for group in grouper.add(part)]
    return [group for group in [*groups, grouper.flush()] if group.strip()]


def test_sentences_are_grouped_after_the_first():
    text = "One. Two. Three.\nFour. Five. ```\ncode. x\n``` Six. Seven."
    groups = grouped(text)
    assert [g.strip() for g in groups] == ["One.", "Two. Three.", "Four. Five.", "```\ncode. x\n```", "Six. Seven."]
    assert "".join(groups) == text
    long = grouped("Start. " + "This sentence is forty characters long. " * 20)
    assert "".join(long).count("forty") == 20 and max(map(len, long)) <= 240 and len(long) == 5


def test_stray_phrases_in_another_alphabet():
    spoken = SpokenLanguages.parse("en, fa")
    for text in ("谢谢", "Спасибо.", "ありがとう", "감사합니다", "Продолжение следует"):
        assert spoken.is_stray(text) and not SpokenLanguages.parse("").is_stray(text)
    for text in ("yes", "بله", "OK بله", "Gracias", "42", "ну да конечно можно", "谢谢 Dana"):
        assert not spoken.is_stray(text)
    assert not SpokenLanguages.parse("en,zh-CN").is_stray("谢谢") and not SpokenLanguages.parse("fa").is_stray("Dana")
    with pytest.raises(ValueError, match="english"):
        SpokenLanguages.parse("english, fa")


def test_stray_phrases_by_detected_language():
    spoken = SpokenLanguages.parse("en, fa")
    assert spoken.is_stray("Gracias.", "es", 0.99) and spoken.is_stray("So him", "en", 0.4)
    assert not spoken.is_stray("Lights off", "en", 0.95) and not spoken.is_stray("Lights off", "en")
    for text in ("Stop.", "no", "نه", "بله"):
        assert not spoken.is_stray(text, "es", 0.3), "a clear answer is never dropped"
    assert not spoken.is_stray("Dónde está Dana", "es", 0.99), "longer speech is never dropped"
    assert not SpokenLanguages().is_stray("Gracias.", "es", 0.2)
    assert not SpokenLanguages.parse("nb").is_stray("Tusen takk", "no", 0.9)


async def test_stray_phrase_is_not_a_question(tmp_path):
    english = SpokenLanguages.parse("en")
    backend = FakeBackend(tmp_path, heard="谢谢")
    assert await Speech(backend, tmp_path, languages=english).transcribe(b"a", "audio/webm") == ""
    assert await Speech(backend, tmp_path).transcribe(b"a", "audio/webm") == "谢谢"
    newer = NewerBackend(tmp_path, "Gracias.", "es", 0.97)
    assert await Speech(newer, tmp_path, languages=english).transcribe(b"a", "audio/webm") == ""
    newer.language = "en"
    assert await Speech(newer, tmp_path, languages=english).transcribe(b"a", "audio/webm") == "Gracias."


needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
QUARTER_SECOND = b"\x10\x20" * 6000


@needs_ffmpeg
async def test_speech_is_passed_on_while_it_is_made(tmp_path):
    backend, more = FakeBackend(tmp_path), threading.Event()
    backend.pcm = [QUARTER_SECOND] * 4 + [lambda: more.wait(5)] + [QUARTER_SECOND] * 4
    speech = Speech(backend, tmp_path, ffmpeg=shutil.which("ffmpeg"))
    mime, chunks = await speech.audio(speech.prepare("Hello there.", cache=True))
    first = await anext(chunks)
    assert mime == "audio/mpeg" and first and backend.passed == 4
    more.set()
    whole = first + b"".join([data async for data in chunks])
    assert 14_000 < len(whole) < 19_000 and backend.spoken == []  # Two seconds at 64 kbit/s.
    assert await read(await speech.audio(speech.prepare("Hello there."))) == ("audio/mpeg", whole)
    assert backend.passed == 8


@needs_ffmpeg
async def test_closing_the_stream_stops_the_provider(tmp_path):
    backend, more = FakeBackend(tmp_path), threading.Event()
    backend.pcm = [QUARTER_SECOND] * 4 + [lambda: more.wait(5)] + [QUARTER_SECOND] * 100
    speech = Speech(backend, tmp_path, ffmpeg=shutil.which("ffmpeg"))
    _, chunks = await speech.audio(speech.prepare("Hello there."))
    await anext(chunks)
    await chunks.aclose()
    more.set()
    await asyncio.sleep(0.2)
    assert backend.passed == 5


@needs_ffmpeg
@pytest.mark.parametrize("problem", [None, RuntimeError("no streaming")])
async def test_whole_files_are_used_when_streaming_does_not_work(tmp_path, problem):
    backend = FakeBackend(tmp_path)
    backend.stream_error = problem
    speech = Speech(backend, tmp_path, ffmpeg=shutil.which("ffmpeg"))
    assert await read(await speech.audio(speech.prepare("Hello."))) == ("audio/mpeg", b"Hello.")
    broken = Speech(backend, tmp_path, ffmpeg="/bin/false")
    backend.stream_error, backend.pcm = None, [QUARTER_SECOND] * 8
    assert (await read(await broken.audio(broken.prepare("Bye."))))[1] == b"Bye."


@needs_ffmpeg
@pytest.mark.parametrize("streams", [True, False])
async def test_newer_hermes_is_told_what_was_said_before(tmp_path, streams):
    backend = NewerBackend(tmp_path)
    backend.pcm = [QUARTER_SECOND] * 4 if streams else []
    speech = Speech(backend, tmp_path, ffmpeg=shutil.which("ffmpeg") if streams else None)
    await read(await speech.audio(speech.prepare("One.")))
    await read(await speech.audio(speech.prepare("Two.", "One.")))
    await read(await speech.audio(speech.prepare("Three.", "word " * 200)))
    assert backend.hints[:2] == [None, "One."]
    assert backend.hints[2].startswith("word ") and 490 < len(backend.hints[2]) <= 500
