"""Turns answers into short audio clips, and recordings into text, with Hermes's own speech settings."""

import asyncio
import contextlib
import logging
import re
import time
import uuid
from collections.abc import AsyncGenerator, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .languages import is_stray
from .streaming import MIME, stream_mp3

logger = logging.getLogger(__name__)

ByteStream = AsyncGenerator[bytes, None]

MAX_SPOKEN_CHARS = 2500
CLIP_SECONDS = 600.0
MAX_CACHED_PHRASES = 100
GROUP_CHARS = 240
MEDIA_TAG = re.compile(r"MEDIA:(\S+)")

_FENCE = re.compile(r"```[\s\S]*?```")
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_URL = re.compile(r"https?://\S+")
_MARKUP = re.compile(r"[*_#>`|]")
_SPACE = re.compile(r"\s+")


def speakable(text: str) -> str:
    """The words worth saying: no code, links or markup, cut at a sentence end when very long."""
    plain = _URL.sub(" ", _LINK.sub(r"\1", _FENCE.sub(" ", text)))
    plain = _SPACE.sub(" ", _MARKUP.sub("", plain)).strip()
    if len(plain) <= MAX_SPOKEN_CHARS:
        return plain
    cut = plain[:MAX_SPOKEN_CHARS]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    return cut[: end + 1] if end > 200 else cut


def clean_transcript(text: str) -> str:
    """Drop sound tags such as "[background noise]". Empty when no words are left."""
    plain = _SPACE.sub(" ", re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", text)).strip()
    return plain if any(char.isalpha() for char in plain) else ""


_SENTENCE_END = re.compile(r"```[\s\S]*?(?:```|$)|[.!?؟…]+[\"'”’»)\]]*(?=\s)|[。！？]+|\n+")


class SentenceChunker:
    """Splits streamed text into sentences as soon as each one is complete."""

    def __init__(self) -> None:
        self._buffer = ""

    def push(self, delta: str) -> list[str]:
        self._buffer += delta
        chunks: list[str] = []
        cut = 0
        for match in _SENTENCE_END.finditer(self._buffer):
            end = match.end()
            if match.group().startswith("```"):
                # Keep code fences whole, even across deltas, so they can be left out of speech.
                if match.start() > cut:
                    chunks.append(self._buffer[cut : match.start()])
                cut = match.start()
                if len(match.group()) < 6 or not match.group().endswith("```"):
                    break
            elif not self._buffer[cut:end].strip():
                continue
            chunks.append(self._buffer[cut:end])
            cut = end
        self._buffer = self._buffer[cut:]
        return chunks

    def flush(self) -> str:
        rest, self._buffer = self._buffer, ""
        return rest


class SentenceGrouper:
    """Joins sentences so they are spoken with one tone. The first goes out alone, so speech starts early."""

    def __init__(self) -> None:
        self._waiting = ""
        self._first = True

    @property
    def waiting(self) -> bool:
        return bool(self._waiting.strip())

    def add(self, sentence: str) -> list[str]:
        """The groups that are ready. Code and line breaks always end a group."""
        body = sentence.lstrip()
        code = body.startswith("```")
        line_break = "\n" in sentence[: len(sentence) - len(body)]
        groups: list[str] = []
        if self.waiting and (code or line_break or len(self._waiting) + len(sentence) > GROUP_CHARS):
            groups.append(self.flush())
        self._waiting += sentence
        if self.waiting and (self._first or code or sentence.endswith("\n")):
            groups.append(self.flush())
        if not code and any(char.isalnum() for char in body):
            self._first = False
        return groups

    def flush(self) -> str:
        group, self._waiting = self._waiting, ""
        return group

    def restart(self) -> None:
        """Say the next sentence at once again, for example after a tool call."""
        self._first = True


class SpeechAudio(Protocol):
    @property
    def paths(self) -> Sequence[str]: ...


class Transcript(Protocol):
    @property
    def text(self) -> str: ...


class SpeechBackend(Protocol):
    """The part of Hermes's `MediaService` used here."""

    def transcribe(self, path: str) -> Transcript: ...

    def synthesize(self, text: str) -> SpeechAudio: ...

    def stream_pcm(self, text: str, receive: Callable[[bytes, int], bool]) -> bool: ...


@dataclass(slots=True)
class _Clip:
    text: str
    expires: float
    cache: bool


AUDIO_TYPES = {
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
}
RECORDING_TYPES = {
    "audio/webm": ".webm",
    "audio/mp4": ".m4a",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/mpeg": ".mp3",
}


class Speech:
    """Clips are synthesized only when the app asks for them, so unheard speech costs nothing."""

    def __init__(
        self,
        backend: SpeechBackend,
        scratch: Path,
        clock: Callable[[], float] = time.monotonic,
        *,
        ffmpeg: str | None = None,
        scripts: frozenset[str] = frozenset(),
    ) -> None:
        """Speech is streamed only with `ffmpeg`. `scripts` turns on the filter for stray short phrases."""
        self._backend = backend
        self._scratch = scratch
        self._ffmpeg = ffmpeg
        self._scripts = scripts
        self._clock = clock
        self._clips: dict[str, _Clip] = {}
        self._phrases: dict[str, tuple[str, bytes]] = {}

    async def transcribe(self, audio: bytes, mime: str) -> str:
        """Raises whatever the backend raises. The recording is deleted right after."""
        suffix = RECORDING_TYPES.get(mime.split(";")[0].strip().lower(), ".webm")

        def run() -> str:
            self._scratch.mkdir(parents=True, exist_ok=True, mode=0o700)
            path = self._scratch / f"{uuid.uuid4()}{suffix}"
            try:
                path.touch(mode=0o600)
                path.write_bytes(audio)
                return self._backend.transcribe(str(path)).text
            finally:
                path.unlink(missing_ok=True)

        text = clean_transcript(await asyncio.to_thread(run))
        if is_stray(text, self._scripts):
            logger.info("Eyeline: ignored a short phrase in another alphabet")
            return ""
        return text

    def prepare(self, text: str, *, cache: bool = False) -> str | None:
        """Queue text to be spoken and return its clip ID, or `None` when there is nothing to say."""
        spoken = speakable(text)
        if not any(char.isalnum() for char in spoken):
            return None
        now = self._clock()
        self._clips = {key: clip for key, clip in self._clips.items() if clip.expires > now}
        clip_id = str(uuid.uuid4())
        self._clips[clip_id] = _Clip(spoken, now + CLIP_SECONDS, cache)
        return clip_id

    async def audio(self, clip_id: str) -> tuple[str, ByteStream] | None:
        """The clip's content type and its bytes as they are made, or `None` when it is unknown or expired."""
        clip = self._clips.get(clip_id)
        if clip is None or clip.expires <= self._clock():
            return None
        if cached := self._phrases.get(clip.text):
            return cached[0], _once(cached[1])
        if self._ffmpeg:
            stream = stream_mp3(self._backend, self._ffmpeg, clip.text)
            try:
                # Waiting for the first bytes leaves time to fall back when streaming does not work.
                first = await anext(stream, None)
            except Exception:
                logger.warning("Eyeline: could not stream speech, making a whole file instead", exc_info=True)
                first = None
            if first is not None:
                return MIME, self._pass_on(clip, first, stream)
        mime, data = await asyncio.to_thread(self._whole, clip.text)
        self._keep(clip, mime, data)
        return mime, _once(data)

    async def _pass_on(self, clip: _Clip, first: bytes, stream: ByteStream) -> ByteStream:
        sent = [first]
        async with contextlib.aclosing(stream):
            yield first
            async for data in stream:
                sent.append(data)
                yield data
        self._keep(clip, MIME, b"".join(sent))

    def _keep(self, clip: _Clip, mime: str, data: bytes) -> None:
        if clip.cache and len(self._phrases) < MAX_CACHED_PHRASES:
            self._phrases[clip.text] = mime, data

    def _whole(self, text: str) -> tuple[str, bytes]:
        paths = [Path(path) for path in self._backend.synthesize(text).paths]
        if not paths:
            raise RuntimeError("Hermes returned no audio")
        data = [path.read_bytes() for path in paths]
        for path in paths:
            path.unlink(missing_ok=True)
        mime = AUDIO_TYPES.get(paths[0].suffix.lower(), "application/octet-stream")
        if len(data) > 1 and mime not in ("audio/mpeg", "audio/aac"):
            logger.warning("Eyeline: speech came in %d parts; playing the first", len(data))
            return mime, data[0]
        return mime, b"".join(data)


async def _once(data: bytes) -> ByteStream:
    yield data
