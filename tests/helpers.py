"""Stand-ins for Hermes and the glasses app."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from pinchlight.conversation import Conversation
from pinchlight.hub import Hub
from pinchlight.speech import Speech

PNG = "data:image/png;base64,iVBORw0KGgo="


class FakeSocket:
    def __init__(self):
        self.sent = []
        self.closed = None

    def send(self, data):
        self.sent.append(json.loads(data))

    def close(self, code, reason):
        self.closed = code

    def of(self, kind):
        return [message for message in self.sent if message["type"] == kind]


class FakeBackend:
    """Hermes's speech service: each spoken clip is a file holding its text."""

    def __init__(self, folder: Path, heard="hello"):
        self.folder, self.heard, self.spoken = folder, heard, []
        self.pcm, self.stream_error, self.passed = [], None, 0

    def transcribe(self, path):
        self.recording = Path(path)
        assert self.recording.is_file()
        return SimpleNamespace(text=self.heard)

    def synthesize(self, text):
        self.spoken.append(text)
        path = self.folder / f"clip{len(self.spoken)}.mp3"
        path.write_text(text)
        return SimpleNamespace(paths=[str(path)])

    def stream_pcm(self, text, receive):
        """Sends the chunks in `pcm`; a chunk can be a function to wait on."""
        for chunk in self.pcm:
            if callable(chunk):
                chunk()
                continue
            self.passed += 1
            if not receive(chunk, 24_000):
                break
        if self.stream_error:
            raise self.stream_error
        return self.passed > 0


async def read(clip):
    """A clip's type and all its bytes."""
    mime, chunks = clip
    return mime, b"".join([data async for data in chunks])


class NewerBackend(FakeBackend):
    """Hermes after 1.1.2: reports the language heard and takes what was said before."""

    def __init__(self, folder: Path, heard="hello", language=None, probability=None):
        super().__init__(folder, heard)
        self.language, self.probability, self.hints = language, probability, []

    def transcribe(self, path):
        text = super().transcribe(path).text
        return SimpleNamespace(text=text, language=self.language, language_probability=self.probability)

    def synthesize(self, text, *, previous_text=None):
        self.hints.append(previous_text)
        return super().synthesize(text)

    def stream_pcm(self, text, receive, *, previous_text=None):
        self.hints.append(previous_text)
        return super().stream_pcm(text, receive)


class FakeGateway:
    def __init__(self):
        self.asked, self.commands, self.steers, self.conversation = [], [], [], None
        self.confirm_stop = True
        self.during_steer = None

    async def store(self, photos):
        return [data for _, data in photos]

    async def ask(self, session, message_id, text, photos):
        self.asked.append(SimpleNamespace(session=session, id=message_id, text=text, photos=photos))

    async def steer(self, session, message_id, text):
        self.steers.append(SimpleNamespace(session=session, id=message_id, text=text))
        if self.during_steer:
            await self.during_steer()

    async def command(self, session, text):
        self.commands.append(text)
        if text == "/stop" and self.confirm_stop:
            await self.conversation.on_finished(self.asked[-1].id, "cancelled")


class Rig:
    def __init__(self, folder: Path, backend=None, **options):
        self.now = 1000.0
        self.hub, self.socket = Hub(), FakeSocket()
        self.backend = backend or FakeBackend(folder)
        self.speech = Speech(self.backend, folder / "recordings")
        self.gateway = FakeGateway()
        options = {"cue_seconds": 0, **options}
        self.talk = Conversation(self.hub, self.speech, self.gateway, folder, clock=lambda: self.now, **options)
        self.gateway.conversation = self.talk
        self.hub.attach(self.socket, self.talk.hello(history=True))

    async def answer(self, text, turn="t1", outcome="success"):
        self.talk.on_delta(turn, text)
        self.talk.on_final(text)
        await self.talk.on_finished(self.gateway.asked[-1].id, outcome)

    def said(self):
        clips = [m for m in self.socket.sent if m["type"] in ("speak", "final") and m.get("sentence")]
        return [clip["sentence"] for clip in clips]


async def until(check, seconds=3.0):
    async with asyncio.timeout(seconds):
        while not check():
            await asyncio.sleep(0.01)
