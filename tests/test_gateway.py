"""Pinchlight in a real Hermes gateway. Skipped unless HERMES_SRC names a prepared Hermes checkout."""

import asyncio
import json
import os
import socket
import time

import aiohttp
import pytest

pytestmark = pytest.mark.skipif("HERMES_SRC" not in os.environ, reason="HERMES_SRC is not set")
PNG = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAAKElEQVR4nO3NsQ0AAAzCMP5/"
    "un0CNkuZ41wybXsHAAAAAAAAAAAAxR4yw/wuPL6QkAAAAABJRU5ErkJggg=="
)


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    from stack import Stack

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    # Another allowlist must not lock the wearer out.
    running = Stack(tmp_path_factory.mktemp("stack"), port, env={"GATEWAY_ALLOWED_USERS": "someone-else"})
    try:
        running.start()
        yield running
    finally:
        running.stop()


class Glasses:
    def __init__(self, stack, socket):
        self.stack, self.socket, self.seen = stack, socket, []

    async def next(self, wanted, seconds=40, **match):
        async with asyncio.timeout(seconds):
            while True:
                message = await self.socket.receive_json()
                self.seen.append(message)
                if message["type"] == wanted and all(message.get(key) == value for key, value in match.items()):
                    return message

    async def say(self, text, **extra):
        self.seen.clear()
        await self.socket.send_json({"type": "ask", "text": text, **extra})

    async def reply(self, request, result=None, error=None):
        answer = {"type": "reply", "id": request["id"], "ok": error is None, "result": result, "error": error}
        await self.socket.send_json(answer)


@pytest.fixture
async def glasses(stack):
    async with aiohttp.ClientSession(stack.url, headers=stack.headers) as web, web.ws_connect("/ws") as live:
        app = Glasses(stack, live)
        app.web = web
        await app.next("hello")
        await live.send_json({"type": "reset"})
        await app.next("reset")
        yield app


async def test_answer_streams_and_is_spoken(glasses, stack):
    await glasses.say("how is the weather")
    speak = await glasses.next("speak")
    assert speak["sentence"] == "It is sunny and warm in Amsterdam today."
    async with glasses.web.get(f"/audio/{speak['audio']}") as audio:
        assert audio.status == 200 and audio.content_type == "audio/mpeg" and "Content-Length" not in audio.headers
        # About half a second of 64 kbit/s MP3.
        assert 3000 < len(await audio.read()) < 8000
    assert stack.speech.requests[-1] == (speak["sentence"], "pcm")
    final = await glasses.next("final")
    assert final["text"].endswith("Bring sunglasses.")
    spoken = [m["sentence"] for m in glasses.seen if m["type"] == "speak"]
    assert " ".join(spoken) == final["text"] and len(spoken) in (2, 3)


async def test_answer_is_spoken_when_the_provider_cannot_stream(glasses, stack):
    stack.speech.can_stream = False
    try:
        await glasses.say("how is the weather")
        speak = await glasses.next("speak")
        async with glasses.web.get(f"/audio/{speak['audio']}") as audio:
            assert audio.status == 200 and len(await audio.read()) > 1000
        assert stack.speech.requests[-1][1] != "pcm"
        await glasses.next("final")
    finally:
        stack.speech.can_stream = True


async def test_recording_is_transcribed(glasses):
    async with glasses.web.post("/api/stt", data=b"webm", headers={"Content-Type": "audio/webm"}) as heard:
        assert await heard.json() == {"text": "what time is it"}


async def test_conversations_are_separate_sessions(glasses, stack):
    await glasses.say("hello one")
    await glasses.next("final")
    await glasses.say("hello two")
    await glasses.next("final")
    body = json.dumps(stack.model.main_requests()[-1]["messages"])
    assert "hello one" in body
    await glasses.say("new conversation")
    await glasses.next("reset")
    await glasses.say("hello three")
    await glasses.next("final")
    body = json.dumps(stack.model.main_requests()[-1]["messages"])
    assert "hello one" not in body and "Ray-Ban Display glasses" in body


async def test_camera_tool_runs_without_asking_in_the_wearers_turn(glasses):
    await glasses.say("look around")
    request = await glasses.next("request")
    assert request["kind"] == "photo" and request["args"] == {"reason": "to see"}
    await glasses.reply(request, {"dataUrl": PNG})
    assert (await glasses.next("final"))["text"] == "I see your photo."
    assert "Looking" in [m.get("label") for m in glasses.seen]


async def test_attached_photo_reaches_the_model(glasses):
    await glasses.say("what is this", images=[PNG])
    assert (await glasses.next("final"))["text"] == "I can see your attachment."


async def test_location_and_refusal(glasses):
    await glasses.say("where am I")
    request = await glasses.next("request", kind="location")
    await glasses.reply(request, {"latitude": 52.37, "longitude": 4.9, "accuracy": 10})
    assert "52.37" in (await glasses.next("final"))["text"]
    await glasses.say("where am I now")
    await glasses.reply(await glasses.next("request", kind="location"), error="Location is off")
    assert "Location is off" in (await glasses.next("final"))["text"]


@pytest.mark.parametrize(("choice", "answer"), [("once", "Deleted."), ("deny", "Okay, I left it.")])
async def test_approval(glasses, choice, answer):
    await glasses.say(f"delete my notes ({choice})")
    asked = await glasses.next("approval")
    assert asked["command"] == "rm -rf /tmp/pinchlight-test-notes.txt" and asked["blocked"] is None
    await glasses.socket.send_json({"type": "approval", "id": "another", "choice": choice})
    await glasses.socket.send_json({"type": "approval", "id": asked["id"], "choice": choice})
    assert (await glasses.next("final"))["text"] == answer


@pytest.mark.parametrize("extra", ["backticks", "padding 2500"])
async def test_approval_shows_the_whole_command(glasses, extra):
    await glasses.say(f"delete my notes ({extra})")
    asked = await glasses.next("approval")
    assert asked["command"].startswith("echo ") and asked["command"].endswith(
        "&& rm -rf /tmp/pinchlight-test-notes.txt"
    )
    assert asked["blocked"] is None
    await glasses.socket.send_json({"type": "approval", "id": asked["id"], "choice": "once"})
    assert (await glasses.next("final"))["text"] == "Deleted."


async def test_approval_needs_a_single_waiting_request(glasses):
    await glasses.say("delete both notes")
    async with asyncio.timeout(40):
        while "2 requests are waiting" not in ((asked := await glasses.next("approval"))["blocked"] or ""):
            pass
    await glasses.socket.send_json({"type": "approval", "id": asked["id"], "choice": "once"})
    assert "2 requests are waiting" in (await glasses.next("approval"))["blocked"]
    await glasses.socket.send_json({"type": "approval", "id": asked["id"], "choice": "deny"})
    assert (await glasses.next("final"))["text"] == "The helpers are done."  # It would still wait if one were left.


async def test_approval_of_a_command_too_long_to_show_can_only_be_denied(glasses):
    await glasses.say("delete my notes (padding 4000)")
    asked = await glasses.next("approval")
    assert "too long" in asked["blocked"]
    await glasses.socket.send_json({"type": "approval", "id": asked["id"], "choice": "once"})
    assert "too long" in (await glasses.next("approval"))["blocked"]
    await glasses.socket.send_json({"type": "approval", "id": asked["id"], "choice": "deny"})
    assert (await glasses.next("final"))["text"] == "Okay, I left it."


async def test_question_from_hermes(glasses):
    await glasses.say("which day can we meet")
    question = await glasses.next("final")
    assert "Which day suits you?" in question["text"] and "Friday" in question["text"]
    await glasses.say("Friday")
    assert (await glasses.next("final"))["text"] == "Booked for Friday."


async def test_stop_and_new_question(glasses):
    await glasses.say("a slow one")
    await glasses.next("delta")
    started = time.monotonic()
    await glasses.say("hello instead")
    assert (await glasses.next("final"))["text"] == "Hello from mock Hermes."
    assert time.monotonic() - started < 5
    assert not [m for m in glasses.seen if m["type"] in ("final", "error") and "Hello" not in str(m)]


async def test_words_added_while_a_tool_runs_join_the_same_answer(glasses, stack):
    await glasses.say("is the attic light on")
    await glasses.next("status", label="Checking your home")
    await glasses.say("hello lamp", add=True)
    assert (await glasses.next("question"))["text"] == "is the attic light on\nhello lamp"
    final = await glasses.next("final")
    assert final["text"] == "Hello from mock Hermes."
    asked = json.dumps(stack.model.main_requests()[-1]["messages"])
    assert "hello lamp" in asked and "ha_light_state" in asked
    await glasses.say("hello again")
    assert (await glasses.next("question"))["new"] is True
    await glasses.next("final")
    assert len([m for m in glasses.seen if m["type"] == "final"]) == 1


async def test_words_added_before_hermes_starts_are_answered_too(glasses):
    await glasses.say("how is the weather")
    await glasses.say("hello early", add=True)
    final = await glasses.next("final")
    assert final["text"].startswith("It is sunny") and final["text"].endswith("Hello from mock Hermes.")


async def test_stop_works_after_words_were_added(glasses):
    await glasses.say("is the attic light on")
    await glasses.next("status", label="Checking your home")
    await glasses.say("hello lamp", add=True)
    await glasses.next("question", new=False)
    await glasses.say("stop", add=True)
    await glasses.next("status", phase="idle")
    await glasses.say("hello")
    assert (await glasses.next("final"))["text"] == "Hello from mock Hermes."
    assert len([m for m in glasses.seen if m["type"] == "final"]) == 1


async def test_reopening_shows_the_work_and_the_waiting_approval(glasses, stack):
    await glasses.say("is the attic light on")
    await glasses.next("status", label="Checking your home")
    async with glasses.web.ws_connect("/ws") as live:
        app = Glasses(stack, live)
        current = (await app.next("hello"))["current"]
        assert current["question"] == "is the attic light on" and current["label"] == "Checking your home"
        assert (await app.next("final"))["text"] == "The attic light is on."
        await app.say("delete my notes")
        asked = await app.next("approval")
        async with glasses.web.ws_connect("/ws") as again:
            app = Glasses(stack, again)
            assert (await app.next("approval"))["id"] == asked["id"]
            await again.send_json({"type": "approval", "id": asked["id"], "choice": "once"})
            assert (await app.next("final"))["text"] == "Deleted."


async def test_image_in_an_answer(glasses, stack):
    await glasses.say(f"show me {stack.picture}")
    text = (await glasses.next("final"))["text"]
    path = text.split("MEDIA:")[1].split()[0]
    async with glasses.web.get(path) as image:
        assert image.content_type == "image/png"
    assert "/etc/hosts" not in text


async def test_failure_is_reported(glasses):
    await glasses.say("please fail")
    async with asyncio.timeout(40):
        while (message := await glasses.socket.receive_json())["type"] not in ("final", "error"):
            pass
    assert message


async def test_doctor_finds_the_missing_address_and_leaves_the_app_alone(stack, glasses):
    with pytest.raises(RuntimeError) as failed:  # glasses.example.com does not exist
        await asyncio.to_thread(stack.hermes, "pinchlight", "doctor", "--speech")
    report = str(failed.value)
    assert f"✓ The gateway is running Pinchlight on {stack.url}" in report
    assert "✗ https://glasses.example.com" in report and "1 problem to fix" in report
    assert "✓ Text-to-speech works (openai)" in report and 'It heard: "what time is it"' in report
    assert "✓ Your model can see photos" in report
    await glasses.say("hello")
    assert (await glasses.next("final"))["text"] == "Hello from mock Hermes."


def test_setup_command(stack):
    for bad in ("http://glasses.example.com", "https://glasses.example.com/path", "glasses.example.com"):
        with pytest.raises(RuntimeError, match="must look like"):
            stack.hermes("pinchlight", "setup", "--url", bad)
    stack.hermes("pinchlight", "setup")  # Running it again signs nobody out.
    assert "1  added" in stack.hermes("pinchlight", "devices")


async def test_setup_command_links_work_once_and_devices_can_be_signed_out(stack, glasses):
    unused, code = stack.new_code(), stack.new_code()
    assert len(code) >= 43 and not await stack.sign_in(unused)
    other = await stack.sign_in(code)
    assert other and other != stack.cookie and not await stack.sign_in(code)
    assert "2  added" in stack.hermes("pinchlight", "devices")
    assert code not in stack.log.read_text()

    with pytest.raises(RuntimeError, match="no device 99"):
        stack.hermes("pinchlight", "sign-out", "99")
    stack.hermes("pinchlight", "sign-out", "2")
    page = {"Cookie": f"pinchlight_session={other}"}
    async with aiohttp.ClientSession(stack.url, headers=page) as web, web.get("/") as gone:
        assert gone.status == 401
    await glasses.say("hello")  # The glasses stay signed in.
    assert (await glasses.next("final"))["text"] == "Hello from mock Hermes."

    assert "Signed out: 1" in stack.hermes("pinchlight", "sign-out", "--all")
    await glasses.say("hello")
    async with asyncio.timeout(10):
        while (message := await glasses.socket.receive()).type is aiohttp.WSMsgType.TEXT:
            pass
    assert message.type is aiohttp.WSMsgType.CLOSE and message.data == 4001
    stack.cookie = ""
