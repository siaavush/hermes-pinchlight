"""The one live connection to the glasses app: numbered messages, replay after a drop, and requests."""

import asyncio
import json
import logging
import time
import uuid
from collections import deque
from collections.abc import Callable, Mapping
from typing import Protocol

logger = logging.getLogger(__name__)

Message = dict[str, object]

# Proxies such as Cloudflare close a WebSocket that stays quiet for about two minutes.
KEEPALIVE_SECONDS = 25.0
REPLAY_LIMIT = 2000
REPLAY_SECONDS = 600.0


class GlassesError(Exception):
    """The glasses could not do what was asked. The text is safe to show to the model."""


class Socket(Protocol):
    """A connection that queues text without blocking."""

    def send(self, data: str) -> None: ...

    def close(self, code: int, reason: str) -> None: ...


def dump(message: Mapping[str, object]) -> str:
    return json.dumps(message, ensure_ascii=False)


class Hub:
    """Runs on the gateway's event loop. The newest connection wins."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        # Changes on every start, so an app never asks a new hub for an old hub's messages.
        self.epoch = str(uuid.uuid4())
        self._clock = clock
        self._socket: Socket | None = None
        self._pending: dict[str, asyncio.Future[object]] = {}
        self._recent: deque[tuple[int, float, str]] = deque(maxlen=REPLAY_LIMIT)
        self.latest = 0

    @property
    def connected(self) -> bool:
        return self._socket is not None

    def attach(self, socket: Socket, hello: Message, epoch: str | None = None, after: int | None = None) -> None:
        """Make `socket` the live connection and resend what a reconnecting app missed."""
        if self._socket is not None and self._socket is not socket:
            self._fail_pending("The glasses app reconnected.")
            self._socket.close(4000, "Replaced by a newer connection")
        self._socket = socket
        socket.send(dump(hello))
        if epoch != self.epoch or after is None:
            return
        if not self.can_resume(epoch, after):
            # Too much was missed, so the hello says how things are now. A ping tells the app there is no more.
            socket.send(dump({"type": "ping"}))
            return
        for data in self._since(after):
            socket.send(data)

    def can_resume(self, epoch: str | None, after: int | None) -> bool:
        """Whether everything this app missed is still here."""
        if epoch != self.epoch or after is None:
            return False
        return after >= self.latest or len(self._since(after)) == self.latest - after

    def detach(self, socket: Socket) -> None:
        if self._socket is socket:
            self._socket = None
            self._fail_pending("The glasses app disconnected.")

    def close(self) -> None:
        socket, self._socket = self._socket, None
        self._fail_pending("Pinchlight is shutting down.")
        if socket is not None:
            socket.close(1001, "Shutting down")

    def send(self, message: Message) -> None:
        """Send a message and keep it for an app that reconnects."""
        self.latest += 1
        data = dump({**message, "seq": self.latest})
        self._recent.append((self.latest, self._clock(), data))
        if self._socket is not None:
            self._socket.send(data)

    def ping(self, socket: Socket) -> None:
        if self._socket is socket:
            socket.send(dump({"type": "ping"}))

    async def request(self, kind: str, args: Message, timeout: float) -> object:
        """Ask the glasses for something and wait for the answer. Never replayed on another connection."""
        socket = self._socket
        if socket is None:
            raise GlassesError("The glasses app is not open. Ask the wearer to open Pinchlight on the glasses.")
        request_id = str(uuid.uuid4())
        answer: asyncio.Future[object] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = answer
        socket.send(dump({"type": "request", "id": request_id, "kind": kind, "args": args}))
        try:
            return await asyncio.wait_for(answer, timeout)
        except TimeoutError:
            raise GlassesError(f"The glasses did not respond to {kind} in time.") from None
        finally:
            self._pending.pop(request_id, None)
            if (answer.cancelled() or not answer.done()) and self._socket is not None:
                self._socket.send(dump({"type": "cancel", "id": request_id}))

    def resolve(self, message: Mapping[str, object]) -> None:
        """Handle a `reply` from the app."""
        answer = self._pending.get(str(message.get("id")))
        if answer is None or answer.done():
            return
        if message.get("ok"):
            answer.set_result(message.get("result"))
        else:
            answer.set_exception(GlassesError(str(message.get("error") or "The glasses could not do that.")[:300]))

    def _fail_pending(self, reason: str) -> None:
        for answer in self._pending.values():
            if not answer.done():
                answer.set_exception(GlassesError(reason))

    def _since(self, after: int) -> list[str]:
        oldest = self._clock() - REPLAY_SECONDS
        while self._recent and self._recent[0][1] < oldest:
            self._recent.popleft()
        return [data for seq, _, data in self._recent if seq > after]
