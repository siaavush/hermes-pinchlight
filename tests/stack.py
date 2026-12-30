"""Runs Eyeline inside a real Hermes gateway with a scripted model and offline speech.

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
import time
import urllib.request
import wave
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


@plugin.tool(default_platforms=("eyeline",))
def ha_light_state(room: str) -> str:
    """Get the state of a light."""
    time.sleep(1.5)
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
            return ToolCall("eyeline_capture_photo", {"reason": "to see"})
        if len(results) == 1 and (path := re.search(r'"image": ?"([^"]+)"', done)):
            return ToolCall("vision_analyze", {"image_url": path.group(1), "question": "What is this?"})
        return Text("I see your photo." if has_image else f"No image: {done}")
    if re.search(r"where am i", asked, re.I):
        return Text(f"Here: {done}") if results else ToolCall("eyeline_get_location")
    if re.search(r"which day", asked, re.I):
        if results:
            return Text("Booked for Friday." if "Friday" in done else f"Got: {done}")
        return ToolCall(
            "clarify", {"questions": [{"question": "Which day suits you?", "choices": ["Friday", "Monday"]}]}
        )
    if re.search(r"delete|approve", asked, re.I):
        if results:
            return Text("Okay, I left it." if re.search("denied|BLOCKED", done) else "Deleted.")
        return ToolCall("terminal", {"command": "rm -rf /tmp/eyeline-test-notes.txt"})
    if found := re.search(r"show me (\S+)", asked, re.I):
        return Text(f"Here it is.\nMEDIA:{found.group(1)}\nAnd a missing one.\nMEDIA:/etc/hosts.png")
    if re.search(r"slow", asked, re.I):
        return Text("still going on and on " * 200, delay_per_chunk=0.1)
    if re.search(r"weather", asked, re.I):
        return Text(WEATHER, delay_per_chunk=0.25)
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
        (folder / "heard.txt").write_text("what time is it")
        write_hermes_home(self.home, self.model.base_url)
        config = json.dumps  # JSON is valid YAML
        path = self.home / "config.yaml"
        path.write_text(
            path.read_text().replace("model:\n", "model:\n  supports_vision: true\n", 1)
            + "plugins:\n  enabled: [eyeline, home]\n  entries:\n    eyeline:\n      settings: "
            + config({"port": port, "idle_reset_minutes": idle_minutes})
            + "\ntts:\n  provider: tone\n  providers:\n    tone: "
            + config({"type": "command", "command": f"cp {folder}/speech.wav {{output_path}}", "output_format": "wav"})
            + "\nstt:\n  provider: note\n  providers:\n    note: "
            + config({"type": "command", "command": f"cp {folder}/heard.txt {{output_path}}"})
            + "\n"
        )
        shutil.copytree(
            ROOT,
            self.home / "plugins/eyeline",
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
        self.hermes("eyeline", "setup", "--url", "https://glasses.example.com")
        link = self.hermes("eyeline", "link").strip().splitlines()[-1]
        self.token = link.partition("#k=")[2]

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
        headers = {"Authorization": f"Bearer {self.token}"}
        async with aiohttp.ClientSession(headers=headers) as web, web.ws_connect(f"{self.url}/ws") as live:
            async with asyncio.timeout(60):
                await live.send_json({"type": "ask", "text": "hello"})
                while (message := await live.receive_json())["type"] != "final":
                    if message["type"] == "error":
                        raise RuntimeError(message["message"])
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


def main() -> None:
    options = argparse.ArgumentParser(description=__doc__)
    options.add_argument("--port", type=int, default=8670)
    options.add_argument("--idle-minutes", type=float, default=30)
    options.add_argument("--info", type=Path, help="Write the address, token and folders here once ready")
    args = options.parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    with tempfile.TemporaryDirectory(prefix="eyeline-") as folder:
        stack = Stack(Path(folder), args.port, args.idle_minutes)
        try:
            stack.start()
            info = {"url": stack.url, "token": stack.token, "home": str(stack.home), "picture": stack.picture}
            info["session"] = str(next(stack.home.rglob("session.json")))
            if args.info:
                args.info.write_text(json.dumps(info))
            print(f"Ready: {stack.url}/#k={stack.token}", flush=True)
            stack.process.wait()
        finally:
            print(stack.log.read_text()[-6000:], flush=True)
            stack.stop()


if __name__ == "__main__":
    main()
