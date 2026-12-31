"""Passes speech on while Hermes is still making it, as MP3."""

import asyncio
import contextlib
import subprocess
import threading
from collections.abc import AsyncGenerator, Callable
from typing import IO, Protocol

MIME = "audio/mpeg"
READ_BYTES = 16_384


class PcmSource(Protocol):
    def stream_pcm(self, text: str, receive: Callable[[bytes, int], bool]) -> bool: ...


class _Encoder:
    """One ffmpeg process. Raw audio would need several times the bandwidth on the glasses' connection."""

    def __init__(self, ffmpeg: str, rate: int, output: Callable[[bytes], None]) -> None:
        quiet = ["-hide_banner", "-loglevel", "error", "-fflags", "nobuffer", "-probesize", "32"]
        source = ["-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", "pipe:0"]
        # No Xing header: it describes the whole file, which does not exist yet.
        target = ["-b:a", "64k", "-write_xing", "0", "-flush_packets", "1", "-f", "mp3", "pipe:1"]
        self._process = subprocess.Popen(  # noqa: S603 -- fixed arguments, no shell
            [ffmpeg, *quiet, *source, *target],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        assert self._process.stdin and self._process.stdout
        self._stdin: IO[bytes] = self._process.stdin
        self._reader = threading.Thread(target=self._read, args=(self._process.stdout, output), daemon=True)
        self._reader.start()

    @staticmethod
    def _read(stdout: IO[bytes], output: Callable[[bytes], None]) -> None:
        with stdout:
            while data := stdout.read1(READ_BYTES):  # type: ignore[attr-defined]
                output(data)

    def write(self, pcm: bytes) -> bool:
        try:
            self._stdin.write(pcm)
            self._stdin.flush()
        except OSError:
            return False
        return True

    def close(self, *, kill: bool) -> None:
        if kill:
            self._process.kill()
        with contextlib.suppress(OSError):
            self._stdin.close()
        self._reader.join()
        self._process.wait()


async def stream_mp3(source: PcmSource, ffmpeg: str, text: str) -> AsyncGenerator[bytes, None]:
    """Yields nothing when the speech provider cannot stream. Raises what the provider raises."""
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[bytes | None] = asyncio.Queue()
    stopped = threading.Event()

    def put(item: bytes | None) -> None:
        with contextlib.suppress(RuntimeError):  # The gateway is shutting down.
            loop.call_soon_threadsafe(queue.put_nowait, item)

    def run() -> None:
        encoder: _Encoder | None = None

        def receive(pcm: bytes, rate: int) -> bool:
            nonlocal encoder
            if stopped.is_set():
                return False
            if encoder is None:
                encoder = _Encoder(ffmpeg, rate, put)
            return encoder.write(pcm)

        try:
            source.stream_pcm(text, receive)
        finally:
            if encoder is not None:
                encoder.close(kill=stopped.is_set())
            put(None)

    worker = asyncio.create_task(asyncio.to_thread(run))
    # Nobody waits for a worker that was told to stop, so its error is read here.
    worker.add_done_callback(lambda task: task.cancelled() or task.exception())
    try:
        while (data := await queue.get()) is not None:
            yield data
        await worker
    finally:
        stopped.set()
