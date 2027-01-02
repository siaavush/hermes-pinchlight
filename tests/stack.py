"""Runs Pinchlight inside a real Hermes gateway with a scripted model and offline speech.

Uses a throwaway HERMES_HOME, so your own Hermes is never touched. Needs a prepared Hermes source checkout:

    HERMES_SRC=~/hermes-agent python tests/stack.py --port 8670
"""

import argparse
import asyncio
import json
import math
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import aiohttp

ROOT = Path(__file__).resolve().parent.parent
HERMES = Path(os.environ.get("HERMES_SRC", "~/hermes-agent")).expanduser()
sys.path.insert(0, str(HERMES))

from tests.fakes.fake_llm_provider import (  # noqa: E402
    Error,
    FakeLLMServer,
    Text,
    ToolCall,
    write_hermes_home,
)

PERSIAN = " ".join(
    [
        "Meta Ray-Ban متن فارسی را همراه با واژه‌های انگلیسی مثل New York و عدد ۱۲۳ درست نشان می‌دهد.",
        *["امروز در Amsterdam هوا آفتابی است و می‌توانید ساعت ۱۰:۳۰ برای پیاده‌روی بیرون بروید."] * 5,
        "همین حالا؟",
        "بله، همین حالا!",
    ]
)
WEATHER = "It is sunny and warm in Amsterdam today. Expect a high of twenty degrees. Bring sunglasses."
HOME_PLUGIN = '''
import time
from hermes_sdk import Plugin

plugin = Plugin()


@plugin.tool(default_platforms=("pinchlight",))
def ha_light_state(room: str) -> str:
    """Get the state of a light."""
    time.sleep(12 if room == "attic" else 1.5)
    return "on"
'''


def _text(content: object) -> str:
    if isinstance(content, str):
        return content
    parts = content if isinstance(content, list) else []
    return " ".join(str(part.get("text", "")) for part in parts if isinstance(part, dict))


def reply(record: dict) -> object:
    """The scripted model: decides from the last question and what happened since."""
    messages = record["body"]["messages"]
    last = max(index for index, message in enumerate(messages) if message["role"] == "user")
    # Hermes can add notes around the question.
    asked = _text(messages[last]["content"])
    results = [message for message in messages[last + 1 :] if message["role"] == "tool"]
    done = _text(results[-1]["content"]) if results else ""
    has_image = "image_url" in json.dumps([message["content"] for message in messages[last:]])

    if "Hermes نمونه" in asked:
        return Text(PERSIAN, chunk_chars=100_000)
    if found := re.search(r"Mock final: (.+)", asked):
        return Text(found.group(1), chunk_chars=100_000)
    if re.search(r"look around", asked, re.I):
        if not results:
            return ToolCall("pinchlight_capture_photo", {"reason": "to see"})
        if len(results) == 1 and (path := re.search(r'"image": ?"([^"]+)"', done)):
            return ToolCall("vision_analyze", {"image_url": path.group(1), "question": "What is this?"})
        return Text("I see your photo." if has_image else f"No image: {done}")
    if re.search(r"where am i", asked, re.I):
        return Text(f"Here: {done}") if results else ToolCall("pinchlight_get_location")
    if re.search(r"which day", asked, re.I):
        if results:
            return Text("Booked for Friday." if "Friday" in done else f"Got: {done}")
        return ToolCall(
            "clarify", {"questions": [{"question": "Which day suits you?", "choices": ["Friday", "Monday"]}]}
        )
    if "both notes" in asked:
        # Two helpers work side by side, so two approvals wait at once.
        helpers = [{"goal": "delete the first note"}, {"goal": "delete the second note"}]
        return Text("The helpers are done.") if results else ToolCall("delegate_task", {"tasks": helpers})
    if re.search(r"delete|approve", asked, re.I):
        if results:
            return Text("Okay, I left it." if re.search("denied|BLOCKED", done) else "Deleted.")
        command = "rm -rf /tmp/pinchlight-test-notes.txt"
        if "second note" in asked:
            command = "rm -rf /tmp/pinchlight-second-note.txt"
        if "backticks" in asked:
            command = f"echo '```' && {command}"
        if padding := re.search(r"padding (\d+)", asked):
            command = f"echo {'very long ' * (int(padding.group(1)) // 10)}&& {command}"
        return ToolCall("terminal", {"command": command})
    if found := re.search(r"show me (\S+)", asked, re.I):
        return Text(f"Here it is.\nMEDIA:{found.group(1)}\nAnd a missing one.\nMEDIA:/etc/hosts.png")
    if re.search(r"slow", asked, re.I):
        return Text("still going on and on " * 200, delay_per_chunk=0.1)
    if re.search(r"weather", asked, re.I):
        return Text(WEATHER, delay_per_chunk=0.25)
    if re.search(r"attic", asked, re.I):
        return Text("The attic light is on.") if results else ToolCall("ha_light_state", {"room": "attic"})
    if re.search(r"lights", asked, re.I):
        if not results:
            return ToolCall("ha_light_state", {"room": "living"}, text="Let me check your lights for you.")
        return Text("سلام؟ سلام؟" if "twice" in asked else "The living room lights are on.")
    if re.search(r"fail", asked, re.I):
        return Error(400, "scripted failure")
    if has_image:
        return Text("I can see your attachment.")
    return Text("Hello from mock Hermes.")


def speech_file(path: Path) -> None:
    """A second of tone, so the browser has something real to play."""
    rate = 16_000
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(
            b"".join(struct.pack("<h", int(6000 * math.sin(math.tau * 300 * n / rate))) for n in range(rate // 2))
        )


class SpeechServer(ThreadingHTTPServer):
    """Stands in for a cloud speech service. Sends raw audio slowly, as a real one makes it, or a whole file."""

    daemon_threads = True

    def __init__(self, speech: Path) -> None:
        super().__init__(("127.0.0.1", 0), SpeechHandler)
        self.speech, self.can_stream, self.requests = speech, True, []
        threading.Thread(target=self.serve_forever, daemon=True).start()


class SpeechHandler(BaseHTTPRequestHandler):
    server: SpeechServer

    def do_POST(self) -> None:
        asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        streamed = asked["response_format"] == "pcm"
        self.server.requests.append((asked["input"], asked["response_format"]))
        self.send_response(400 if streamed and not self.server.can_stream else 200)
        self.end_headers()
        if not streamed:
            self.wfile.write(self.server.speech.read_bytes())
        elif self.server.can_stream:
            with wave.open(str(self.server.speech)) as audio:
                self.send_pieces(audio.readframes(audio.getnframes()))

    def send_pieces(self, pcm: bytes) -> None:
        size = len(pcm) // 5
        try:
            for start in range(0, len(pcm), size):
                self.wfile.write(pcm[start : start + size])
                self.wfile.flush()
                time.sleep(0.05)
        except OSError:
            pass  # The app stopped listening.

    def log_message(self, *_: object) -> None:
        pass


class Stack:
    def __init__(self, folder: Path, port: int, idle_minutes: float = 30, env: dict[str, str] | None = None) -> None:
        self.folder, self.port = folder, port
        self.home = folder / "home"
        self.url = f"http://127.0.0.1:{port}"
        self.log = folder / "gateway.log"
        self.model = FakeLLMServer()
        self.model._responder = reply
        self.model.start()
        speech_file(folder / "speech.wav")
        self.speech = SpeechServer(folder / "speech.wav")
        (folder / "heard.txt").write_text("what time is it")
        write_hermes_home(self.home, self.model.base_url)
        config = json.dumps  # JSON is valid YAML
        path = self.home / "config.yaml"
        path.write_text(
            path.read_text().replace("model:\n", "model:\n  supports_vision: true\n", 1)
            + "plugins:\n  enabled: [pinchlight, home]\n  entries:\n    pinchlight:\n      settings: "
            + config({"port": port, "idle_reset_minutes": idle_minutes})
            + "\ntts:\n  provider: openai\n  openai: "
            + config(
                {
                    "base_url": f"http://127.0.0.1:{self.speech.server_port}/v1",
                    "api_key": "test",
                    "pcm_sample_rate": 16_000,
                }
            )
            + "\nstt:\n  provider: note\n  providers:\n    note: "
            + config({"type": "command", "command": f"cp {folder}/heard.txt {{output_path}}"})
            + "\n"
        )
        shutil.copytree(
            ROOT,
            self.home / "plugins/pinchlight",
            ignore=shutil.ignore_patterns(".git", "web", "tests", "__pycache__", ".*_cache"),
        )
        home_plugin = self.home / "plugins/home"
        home_plugin.mkdir()
        (home_plugin / "__init__.py").write_text(HOME_PLUGIN)
        (home_plugin / "plugin.yaml").write_text(
            "name: home\nversion: 1.0.0\ndescription: A pretend smart home\nprovides_tools: [ha_light_state]\n"
        )
        pictures = self.home / "cache/images"
        pictures.mkdir(parents=True)
        shutil.copy(ROOT / "static/icon.png", pictures / "festival.png")
        self.picture = str(pictures / "festival.png")
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.home),
            "HERMES_HOME": str(self.home),
            "HERMES_GATEWAY_LOCK_DIR": str(folder / "locks"),
            # Otherwise each new home downloads Python and extra plugins in the background.
            "HERMES_DISABLE_LAZY_INSTALLS": "1",
            **(env or {}),
        }
        self.process: subprocess.Popen[bytes] | None = None
        self.hermes("pinchlight", "setup", "--url", "https://glasses.example.com")
        self.cookie = ""

    def new_code(self) -> str:
        return self.hermes("pinchlight", "link").split()[0].partition("#k=")[2]

    async def sign_in(self, code: str) -> str:
        """Use up a link's code and return the cookie it gives."""
        async with aiohttp.ClientSession() as web, web.post(f"{self.url}/api/login", json={"key": code}) as done:
            return done.cookies["pinchlight_session"].value if done.status == 204 else ""

    @property
    def headers(self) -> dict[str, str]:
        return {"Cookie": f"pinchlight_session={self.cookie}"}

    def hermes(self, *args: str) -> str:
        done = subprocess.run(
            [str(HERMES / ".venv/bin/hermes"), *args],
            env=self.env,
            cwd=HERMES,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if done.returncode:
            raise RuntimeError(f"hermes {' '.join(args)}: {done.stdout}{done.stderr}")
        return done.stdout

    def start(self) -> None:
        with self.log.open("ab") as log:
            self.process = subprocess.Popen(
                [str(HERMES / ".venv/bin/python"), "-m", "gateway.run"],
                cwd=HERMES,
                env=self.env,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                break
            try:
                urllib.request.urlopen(f"{self.url}/healthz", timeout=1).close()
                asyncio.run(self.warm_up())
                return
            except OSError:
                time.sleep(0.2)
        raise RuntimeError(f"The gateway did not start:\n{self.log.read_text()[-3000:]}")

    async def warm_up(self) -> None:
        """Hermes's first answer after a start is slow, so ask something before any test measures time."""
        if not self.cookie:
            self.cookie = await self.sign_in(self.new_code())
        async with aiohttp.ClientSession(headers=self.headers) as web, web.ws_connect(f"{self.url}/ws") as live:
            async with asyncio.timeout(60):
                await live.send_json({"type": "ask", "text": "hello"})
                while (message := await live.receive_json())["type"] != "final":
                    if message["type"] == "error":
                        raise RuntimeError(message["message"])
                    if message["type"] == "request":
                        # Hermes's startup notice. Like the app, confirm it, or Hermes holds up the question.
                        await live.send_json({"type": "reply", "id": message["id"], "ok": True, "result": {}})
                await live.send_json({"type": "reset"})
                while (await live.receive_json())["type"] != "reset":
                    pass

    def stop(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
        self.model.stop()
        self.speech.shutdown()
        self.speech.server_close()


def main() -> None:
    options = argparse.ArgumentParser(description=__doc__)
    options.add_argument("--port", type=int, default=8670)
    options.add_argument("--idle-minutes", type=float, default=30)
    options.add_argument("--info", type=Path, help="Write the address, a sign-in and folders here once ready")
    args = options.parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    with tempfile.TemporaryDirectory(prefix="pinchlight-") as folder:
        stack = Stack(Path(folder), args.port, args.idle_minutes)
        try:
            stack.start()
            code = stack.new_code()
            info = {
                "url": stack.url,
                "code": code,
                "cookie": stack.cookie,
                "home": str(stack.home),
                "picture": stack.picture,
            }
            info["devices"] = str(next(stack.home.rglob("devices.db")))
            info["session"] = str(next(stack.home.rglob("session.json")))
            if args.info:
                args.info.write_text(json.dumps(info))
            print(f"Ready: {stack.url}/#k={code}", flush=True)
            stack.process.wait()
        finally:
            print(stack.log.read_text()[-6000:], flush=True)
            stack.stop()


if __name__ == "__main__":
    main()
