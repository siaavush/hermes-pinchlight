"""One wearer's conversation: questions in, live text and speech out. Knows nothing about Hermes itself."""

import asyncio
import contextlib
import json
import logging
import re
import time
import uuid
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol

from .hub import Hub, Message
from .labels import SILENT_LABELS, STILL_WORKING, cue_text, tool_label
from .media import decode_data_url
from .speech import MEDIA_TAG, SentenceChunker, SentenceGrouper, Speech, speakable

logger = logging.getLogger(__name__)

RESET_PATTERN = re.compile(
    r"(?:start\s+(?:a\s+)?new\s+(?:conversation|chat)|new\s+(?:conversation|chat)|reset(?:\s+(?:the\s+)?conversation)?"
    r"|forget\s+(?:this|everything)|گفتگوی\s+جدید|شروع\s+دوباره)[.!\s]*",
    re.I,
)
STOP_PATTERN = re.compile(r"(?:stop|cancel|never\s*mind|بس\s*کن|ولش\s*کن)[.!\s]*", re.I)
REPLAY_PATTERN = re.compile(
    r"(?:(?:please\s+)?(?:read|say)\s+(?:it|that|the\s+answer)\s+(?:again|out\s+loud|aloud)(?:\s+again)?"
    r"|(?:please\s+)?repeat\s+(?:it|that|the\s+answer)|دوباره\s+بخون|تکرار\s+کن)[.!\s]*",
    re.I,
)

MAX_TURNS = 50
MAX_QUESTION_CHARS = 4000
MAX_PHOTOS = 8
STOP_SECONDS = 5.0
# Hermes can report an empty turn while it is starting up, then answer the same question for real.
EMPTY_TURN_SECONDS = 5.0
# Text pieces and the final answer arrive on different threads; let the last pieces land first.
SETTLE_SECONDS = 0.3
# How long a sentence may wait for the next one, so they can be spoken together.
GROUP_SECONDS = 1.0
# How long a working turn may stay silent before it says so: three times, then less often.
REMIND_SECONDS = 20.0
REMIND_LATER_SECONDS = 60.0

Command = Literal["reset", "stop", "replay"]
Outcome = Literal["success", "failure", "cancelled"]
Photo = tuple[str, bytes]


def local_command(text: str) -> Command | None:
    """Requests handled without asking Hermes. Only a whole message counts, never part of a question."""
    trimmed = text.strip()
    if RESET_PATTERN.fullmatch(trimmed):
        return "reset"
    if STOP_PATTERN.fullmatch(trimmed):
        return "stop"
    if REPLAY_PATTERN.fullmatch(trimmed):
        return "replay"
    return None


def new_id() -> str:
    return str(uuid.uuid4())


def utf16(text: str) -> int:
    """Length as the browser counts it, for highlighting the sentence being spoken."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def sentence_starts(text: str) -> list[int]:
    """Where each sentence begins, so the app can highlight them one by one."""
    chunker, starts, offset = SentenceChunker(), [], 0
    for part in [*chunker.push(text), chunker.flush()]:
        if body := part.strip():
            starts.append(offset + utf16(part[: part.index(body)]))
        offset += utf16(part)
    return starts


@dataclass(slots=True, eq=False)
class Approval:
    """A request Hermes waits on, as shown on the display."""

    session_key: str
    thread: str | None
    description: str
    command: str
    # False when Hermes offers only Deny, because the whole command could not be shown.
    approvable: bool
    ours: bool
    id: str = field(default_factory=new_id)
    wait: str | None = None


Attachment = object
"""What `Gateway.store` returns; only the gateway looks inside."""


class Gateway(Protocol):
    """How a conversation reaches Hermes."""

    async def store(self, photos: list[Photo]) -> list[Attachment]:
        """Save photos where Hermes can read them."""
        ...

    async def ask(self, session: str, message_id: str, text: str, photos: list[Attachment]) -> None:
        """Start a turn, or answer the question a running turn asked."""
        ...

    async def command(self, session: str | None, text: str) -> None:
        """Send a Hermes command such as `/stop`."""
        ...

    async def steer(self, session: str, message_id: str, text: str) -> None:
        """Add words to the running turn. Hermes reads them after its next tool call.

        If the turn just ended, they become a turn of their own, which can run before this returns.
        """
        ...


@dataclass(slots=True)
class _Speech:
    said: str = ""
    offset: int = 0


@dataclass(slots=True, eq=False)
class _Run:
    question: str
    session: str
    message_id: str = field(default_factory=new_id)
    started: float = field(default_factory=time.monotonic)
    finished: asyncio.Event = field(default_factory=asyncio.Event)
    speech: _Speech = field(default_factory=_Speech)
    chunker: SentenceChunker = field(default_factory=SentenceChunker)
    grouper: SentenceGrouper = field(default_factory=SentenceGrouper)
    group_timer: asyncio.TimerHandle | None = None
    turn_id: str | None = None
    answer: str = ""
    # Text since the last tool call; Hermes's final answer can leave out what came before it.
    segment: str = ""
    final: str | None = None
    images: list[str] = field(default_factory=list)
    submitted: bool = False
    spoke: bool = False
    recorded: bool = False
    cued: bool = False
    cue_label: str = ""
    cue_timer: asyncio.TimerHandle | None = None
    # When the wearer last heard or read something of this turn.
    heard: float = field(default_factory=time.monotonic)
    reminders: int = 0
    remind_timer: asyncio.TimerHandle | None = None
    empty_timer: asyncio.TimerHandle | None = None
    # Hermes asked the wearer something and is waiting for the answer.
    waiting: bool = False
    # Words added while Hermes works, kept until it can take them.
    held: list[str] = field(default_factory=list)
    steered: bool = False


@dataclass(slots=True, eq=False)
class _Steer:
    """Words on their way into a running turn."""

    text: str
    id: str = field(default_factory=new_id)
    sending: bool = True
    # Hermes made them a turn of their own.
    started: bool = False


class Conversation:
    """Every method runs on the gateway's event loop."""

    def __init__(
        self,
        hub: Hub,
        speech: Speech,
        gateway: Gateway,
        data_dir: Path,
        *,
        idle_seconds: float = 1800.0,
        cue_seconds: float = 3.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._hub = hub
        self._speech = speech
        self._gateway = gateway
        self._state_path = data_dir / "session.json"
        self.idle_seconds = idle_seconds
        self._cue_seconds = cue_seconds
        self._clock = clock
        self._run: _Run | None = None
        self._stopping: _Run | None = None
        self._steer: _Steer | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        # What the display says Hermes is doing, for an app that opens in the middle.
        self._label = ""
        # Shown one at a time, oldest first.
        self._approvals: list[Approval] = []
        # Every approval Hermes is waiting for: its session and what it asks.
        self._waits: dict[str, tuple[str, str]] = {}
        # Counts requests, so one that waited for a stop gives way to a newer one.
        self._latest_request = 0
        self._closed_turns: list[str] = []
        self._last_answer = ""
        self._turns: list[dict[str, str]] = []
        self._last_activity = 0.0
        self.session = ""
        self._load()

    # State

    def _load(self) -> None:
        try:
            saved = json.loads(self._state_path.read_text("utf-8"))
            self.session = str(saved["sessionKey"])
            self._last_activity = float(saved.get("lastActivity") or 0)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self._new_session()

    def _save(self) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state_path.touch(mode=0o600)
        self._state_path.write_text(
            json.dumps({"sessionKey": self.session, "lastActivity": self._last_activity}), "utf-8"
        )

    def _new_session(self) -> None:
        self.session = f"pinchlight-{uuid.uuid4()}"
        self._last_activity = 0.0
        self._last_answer = ""
        self._turns = []
        self._save()

    def _touch(self) -> None:
        self._last_activity = self._clock()
        self._save()

    @property
    def busy(self) -> bool:
        return self._run is not None and not self._run.waiting

    @property
    def idle(self) -> bool:
        """Whether the conversation has been quiet long enough to start fresh."""
        return (
            self.idle_seconds > 0
            and self._last_activity > 0
            and self._run is None
            and self._clock() - self._last_activity >= self.idle_seconds
        )

    def is_active(self, session: str | None) -> bool:
        """Whether a request the wearer started is running in this session."""
        return self._run is not None and session == self._run.session

    def is_answering(self, message_id: str) -> bool:
        """Whether the running turn answers this message."""
        return self._run is not None and self._run.message_id == message_id

    def hello(self, *, history: bool) -> Message:
        message: Message = {
            "type": "hello",
            "session": self.session,
            "busy": self.busy,
            "epoch": self._hub.epoch,
            "latest": self._hub.latest,
        }
        if history:
            message["turns"] = [] if self.idle else list(self._turns)
            if (run := self._run) is not None and not run.waiting:
                message["current"] = {
                    "question": self._shown_question(run),
                    "answer": run.answer,
                    "label": self._label,
                    "writing": bool(run.segment.strip()),
                    "seconds": round(time.monotonic() - run.started),
                }
        return message

    def opened(self) -> None:
        """A freshly opened app has its hello. Show it the request Hermes waits on, if any."""
        self._show_approval()

    # From the app

    async def handle(self, message: Mapping[str, object]) -> None:
        match message.get("type"):
            case "reply":
                self._hub.resolve(message)
            case "ask":
                images = message.get("images")
                await self.ask(
                    str(message.get("text") or ""),
                    images if isinstance(images, list) else [],
                    add=message.get("add") is True,
                )
            case "approval":
                await self._approve(str(message.get("id")), str(message.get("choice")))
            case "stop":
                self._latest_request += 1
                request = self._latest_request
                # Talking over a question Hermes asked is how the wearer answers it.
                if self._run is None or not self._run.waiting:
                    await self.stop()
                if request == self._latest_request:
                    self._status("idle")
            case "reset":
                await self.reset()
            case "replay":
                text, replay_id = message.get("text"), message.get("id")
                if isinstance(text, str) and isinstance(replay_id, int):
                    # Reading an older turn must not finish or replace the live answer.
                    self._hub.send({"type": "replay", "id": replay_id, "clips": self._clips(text[:MAX_QUESTION_CHARS])})

    async def ask(self, raw_text: str, images: list[object] | None = None, *, add: bool = False) -> None:
        """Ask something new, which stops a running turn. With `add`, give the words to the running turn instead."""
        text = raw_text.strip()[:MAX_QUESTION_CHARS]
        images = images or []
        if not text and not images:
            return
        match None if images else local_command(text):
            case "reset":
                await self.reset()
                return
            case "stop":
                self._latest_request += 1
                await self.stop()
                self._status("idle")
                return
            case "replay" if self._last_answer and not (add and self.busy):
                await self.stop()
                self._finish_answer(self._last_answer, "repeat")
                return
        try:
            photos = [decode_data_url(str(image)) for image in images[:MAX_PHOTOS]]
        except ValueError as exc:
            self._error(str(exc))
            return

        waiting = self._run
        if waiting is not None and waiting.waiting and not photos:
            await self._answer(waiting, text)
            return
        if add and waiting is not None and not photos and await self._add(waiting, text):
            return

        self._latest_request += 1
        request = self._latest_request
        await self.stop()
        if request != self._latest_request:
            return
        if self.idle:
            # The screen already shows the new question, so switch sessions without clearing it.
            self._new_session()
            self._hub.send({"type": "session", "session": self.session})
        self._touch()
        run = self._run = _Run(text, self.session)
        self._begin(run)
        await self._submit(run, run.message_id, text or "What is in this photo?", photos)

    def _begin(self, run: _Run) -> None:
        self._start_cue(run)
        self._hub.send({"type": "question", "text": run.question, "new": True})
        self._status("thinking", "Thinking")

    async def _add(self, run: _Run, text: str) -> bool:
        """Add words to a working turn. `False` when it is already writing its answer, so they need a new one."""
        if run.final is None and run.segment.strip():
            return False
        run.heard, run.reminders = time.monotonic(), 0
        run.held.append(text)
        self._show_question(run)
        # Before its first sign of life the turn cannot take words, and after its answer it no longer can.
        if run.turn_id is not None and run.final is None:
            await self._pass_held(run)
        return True

    async def _pass_held(self, run: _Run) -> None:
        text = "\n".join(run.held)
        run.question, run.held, run.steered = self._shown_question(run), [], True
        steer = self._steer = _Steer(text)
        try:
            await self._gateway.steer(run.session, steer.id, text)
        except Exception:
            logger.exception("Pinchlight: could not add to the question")
            self._error("Hermes did not get your last words.")
        finally:
            steer.sending = False
        if not steer.started and self.is_answering(steer.id):
            # Their own turn ran while they were being passed on, and Hermes does not report its end.
            await self.on_finished(steer.id, "success")

    def _continue_steer(self) -> bool:
        """Follow the turn Hermes made of words that came too late for the one they were meant for."""
        steer = self._steer
        if self._run is not None or steer is None or not (steer.sending or steer.started):
            return False
        self._steer = None
        self._run = _Run(steer.text, self.session, message_id=steer.id, submitted=True)
        self._begin(self._run)
        return True

    @staticmethod
    def _shown_question(run: _Run) -> str:
        return "\n".join([run.question, *run.held])

    def _show_question(self, run: _Run) -> None:
        self._hub.send({"type": "question", "text": self._shown_question(run), "new": False})

    async def _submit(self, run: _Run, message_id: str, text: str, photos: list[Photo]) -> None:
        try:
            stored = await self._gateway.store(photos) if photos else []
            if self._run is not run:
                return
            run.submitted = True
            await self._gateway.ask(run.session, message_id, text, stored)
        except Exception:
            logger.exception("Pinchlight: could not pass the question to Hermes")
            if self._run is run:
                self._close(run)
                self._error("Hermes is unavailable.")

    async def _answer(self, run: _Run, text: str) -> None:
        """Pass on the answer to a question Hermes asked. The turn goes on under a new question on screen."""
        run.waiting = False
        run.heard, run.reminders = time.monotonic(), 0
        run.question, run.recorded = text, False
        run.answer = run.segment = ""
        run.speech, run.chunker, run.grouper, run.spoke = _Speech(), SentenceChunker(), SentenceGrouper(), False
        self._status("thinking", "Thinking")
        # The turn keeps its own message ID; a repeated one would look like a duplicate.
        await self._submit(run, new_id(), text, [])

    async def _approve(self, approval_id: str, choice: str) -> None:
        if not self._approvals or self._approvals[0].id != approval_id:
            return
        approval = self._approvals[0]
        if choice == "once" and self._why_not(approval) is None:
            command, label = "/approve", "Approved"
        elif choice == "deny":
            command, label = "/deny all", "Declined"
            self._approvals = [each for each in self._approvals if each.session_key != approval.session_key]
        else:
            # Something changed just before the tap. Show how things are now.
            self._show_approval()
            return
        self._approvals = [each for each in self._approvals if each is not approval]
        if self._run is not None:
            self._status("thinking", label)
        else:
            self._status("idle")
        await self._gateway.command(approval.thread, command)
        self._show_approval()

    def _why_not(self, approval: Approval) -> str | None:
        """Why this request cannot be approved here, or `None` when it can.

        `/approve` answers whichever request has waited longest. So it is sent only when the one on the display
        is the only one waiting.
        """
        if not approval.approvable:
            return "It is too long to show here. Deny it, then ask again from another Hermes app."
        waiting = [wait for wait, (session_key, _) in self._waits.items() if session_key == approval.session_key]
        if len(waiting) > 1:
            return f"{len(waiting)} requests are waiting. Deny refuses them all. Then ask for one at a time."
        if waiting != [approval.wait]:
            return "It is no longer clear what this would approve. Deny it, then ask again."
        return None

    def _show_approval(self) -> None:
        if self._approvals:
            first = self._approvals[0]
            self._hub.send(
                {
                    "type": "approval",
                    "id": first.id,
                    "description": first.description,
                    "command": first.command,
                    "blocked": self._why_not(first),
                }
            )

    async def stop(self) -> None:
        """Stop the running turn and wait briefly until Hermes confirms it."""
        run = self._run
        self._steer = None
        if run is None:
            if self._stopping is not None:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stopping.finished.wait(), STOP_SECONDS)
            return
        self._record(run, run.answer)
        self._close(run)
        if not run.submitted or run.finished.is_set():
            return
        self._stopping = run
        try:
            await self._gateway.command(run.session, "/stop")
            await asyncio.wait_for(run.finished.wait(), STOP_SECONDS)
        except TimeoutError:
            logger.warning("Pinchlight: Hermes did not confirm the stop in time")
        finally:
            if self._stopping is run:
                self._stopping = None

    async def reset(self, reason: str = "") -> None:
        self._latest_request += 1
        await self.stop()
        self._new_session()
        self._hub.send({"type": "reset", "session": self.session, **({"reason": reason} if reason else {})})

    async def expire_if_idle(self) -> None:
        if self.idle:
            await self.reset("idle")

    # From Hermes

    def on_delta(self, turn_id: str, text: str) -> None:
        run = self._run
        if run is None or not text or not self._owns(run, turn_id):
            return
        run.waiting = False
        run.answer += text
        run.segment += text
        run.cued = True
        run.heard = time.monotonic()
        self._hub.send({"type": "delta", "text": text})
        for sentence in run.chunker.push(text):
            for group in run.grouper.add(sentence):
                self._speak(run, group)
        if run.grouper.waiting and run.group_timer is None:
            run.group_timer = asyncio.get_running_loop().call_later(GROUP_SECONDS, self._speak_waiting, run)

    def on_tool_started(self, turn_id: str, tool: str, command: str) -> None:
        run = self._run
        if run is None or not self._owns(run, turn_id):
            return
        self._speak_rest(run, run.chunker.flush())
        run.segment = ""
        label = tool_label(tool, command)
        self._status("tool", label)
        if label not in SILENT_LABELS:
            run.cue_label = label
            if self._cue_seconds > 0 and time.monotonic() - run.started >= self._cue_seconds:
                self._cue(run)

    def on_tool_finished(self, turn_id: str) -> None:
        run = self._run
        if run is not None and self._owns(run, turn_id):
            self._status("thinking", "Thinking")

    def on_approval(self, approval: Approval) -> None:
        taken = {each.wait for each in self._approvals}
        free = {
            wait: asked
            for wait, (session_key, asked) in self._waits.items()
            if session_key == approval.session_key and wait not in taken
        }
        same = [wait for wait, asked in free.items() if asked.strip() == approval.command.strip()] or list(free)
        approval.wait = same[0] if len(same) == 1 else None
        self._approvals.append(approval)
        self._show_approval()

    def on_wait(self, wait: str, session_key: str, asked: str) -> None:
        """Hermes starts waiting for an approval. Its card follows."""
        self._waits[wait] = (session_key, asked)
        self._show_approval()

    def on_wait_over(self, wait: str) -> None:
        """Answered, expired or withdrawn, here or elsewhere."""
        if self._waits.pop(wait, None) is None:
            return
        shown = self._approvals[0] if self._approvals else None
        self._approvals = [each for each in self._approvals if each.wait != wait]
        if shown is not None and shown not in self._approvals:
            self._hub.send({"type": "approval_over", "id": shown.id})
        self._show_approval()

    def on_question(self, text: str) -> None:
        """Hermes asks the wearer something and waits. Their next words are the answer."""
        run = self._run
        if run is None:
            return
        self._speak_rest(run, run.chunker.flush())
        run.waiting = True
        shown = f"{run.answer.strip()}\n\n{text}".strip()
        self._record(run, shown)
        run.answer = run.segment = ""
        clip = self._clip(_Speech(offset=utf16(shown) - utf16(text)), text)
        self._hub.send({"type": "final", "text": shown, "repeat": False, **(clip or {"audio": None})})

    def on_final(self, text: str) -> None:
        if self._run is not None:
            # Hermes can deliver one answer in several messages.
            self._run.final = text if self._run.final is None else f"{self._run.final}\n\n{text}"

    def on_image(self, image_id: str) -> None:
        if self._run is not None:
            self._run.images.append(image_id)

    def on_started(self, message_id: str | None) -> None:
        if self._steer is not None and self._steer.id == message_id:
            self._steer.started = True
            self._continue_steer()
        run = self._run
        if run is not None and run.message_id == message_id and run.empty_timer is not None:
            run.empty_timer.cancel()
            run.empty_timer = None

    async def on_finished(self, message_id: str | None, outcome: Outcome) -> None:
        if self._stopping is not None and self._stopping.message_id == message_id:
            self._stopping.finished.set()
        run = self._run
        if run is None or run.message_id != message_id:
            return
        held, run.held = run.held, []
        if held:
            # The turn ended before it could take these words. They become the next question.
            self._show_question(run)
            self._spawn(self._ask_next(run, "\n".join(held)))
        if run.waiting and run.final is None:
            # The question timed out and the turn ended with nothing more to say.
            run.finished.set()
            self._close(run)
            self._status("idle")
            return
        if run.final is None and not run.answer and outcome == "success":
            run.empty_timer = asyncio.get_running_loop().call_later(EMPTY_TURN_SECONDS, self._finish_empty, run)
            return
        run.finished.set()
        if run.final is not None:
            await self._settle(run, run.final)
            if self._run is not run:
                return
        text = run.final if run.final is not None else run.answer
        for image_id in run.images:
            text = f"{text.rstrip()}\nMEDIA:/media/{image_id}\n"
        if text.strip():
            streamed = run.spoke and bool(run.segment.strip())
            if streamed:
                self._speak_rest(run, self._unspoken(run))
            self._last_answer = text
            self._record(run, text)
            self._close(run)
            self._finish_answer(text, "streamed" if streamed else "complete")
        else:
            self._close(run)
            if outcome == "failure":
                self._error("Hermes could not finish.")
            else:
                self._status("idle")
        self._touch()
        self._continue_steer()

    # Helpers

    def _spawn(self, work: Coroutine[object, object, None]) -> None:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _ask_next(self, run: _Run, text: str) -> None:
        request = self._latest_request
        # An empty turn can still come back with an answer, see `EMPTY_TURN_SECONDS`.
        while self._run is run:
            await asyncio.sleep(0.02)
        if self._run is None and request == self._latest_request:
            await self.ask(text)

    def _owns(self, run: _Run, turn_id: str) -> bool:
        if run.turn_id == turn_id:
            return True
        if turn_id in self._closed_turns:
            return False
        if run.turn_id is None:
            run.turn_id = turn_id
            if run.held:
                self._spawn(self._pass_held(run))
            return True
        if not run.steered or run.final is None:
            return False
        # The added words came after the last tool call, so Hermes answers them in one more turn.
        self._closed_turns = [*self._closed_turns[-20:], run.turn_id]
        run.turn_id = turn_id
        self._speak_rest(run, run.chunker.flush())
        run.segment = ""
        if run.answer.strip():
            gap = "\n\n"
            run.answer += gap
            run.speech.offset += len(gap)
            self._hub.send({"type": "delta", "text": gap})
        return True

    async def _settle(self, run: _Run, final: str) -> None:
        deadline = time.monotonic() + SETTLE_SECONDS
        while run.segment and not run.segment.rstrip().endswith(final.rstrip()) and time.monotonic() < deadline:
            await asyncio.sleep(0.02)

    def _unspoken(self, run: _Run) -> str:
        """What is left to say: the unfinished sentence, plus any part of the answer that never streamed."""
        streamed, final = run.segment.strip(), (run.final or "").strip()
        tail = run.chunker.flush()
        return tail + final[len(streamed) :] if final.startswith(streamed) else tail

    def _finish_empty(self, run: _Run) -> None:
        if self._run is run:
            self._close(run)
            self._status("idle")

    def _close(self, run: _Run) -> None:
        for timer in (run.cue_timer, run.remind_timer, run.empty_timer, run.group_timer):
            if timer is not None:
                timer.cancel()
        if run.turn_id is not None:
            self._closed_turns = [*self._closed_turns[-20:], run.turn_id]
        if self._run is run:
            self._run = None
        if self._approvals:
            # The turn is over, so nothing waits for its requests. Another chat's request shows again.
            self._approvals = [each for each in self._approvals if not each.ours]
            asyncio.get_running_loop().call_soon(self._show_approval)

    def _record(self, run: _Run, answer: str) -> None:
        if run.recorded or not answer.strip():
            return
        run.recorded = True
        self._turns = [*self._turns, {"question": run.question, "answer": answer}][-MAX_TURNS:]

    def _status(self, phase: str, label: str = "") -> None:
        self._label = label
        self._hub.send({"type": "status", "phase": phase, **({"label": label} if label else {})})

    def _error(self, text: str) -> None:
        self._hub.send({"type": "error", "message": text})

    def _start_cue(self, run: _Run) -> None:
        if self._cue_seconds > 0:
            run.cue_timer = asyncio.get_running_loop().call_later(self._cue_seconds, self._cue, run)
            self._remind_in(run, REMIND_SECONDS)

    def _cue(self, run: _Run) -> None:
        """Say once per turn what Hermes is busy with, so a long wait is not silent."""
        if self._run is not run or run.cued or run.spoke or run.waiting or not run.cue_label:
            return
        run.cued = True
        self._say_cue(run, cue_text(run.cue_label))

    def _say_cue(self, run: _Run, text: str) -> None:
        run.heard = time.monotonic()
        if audio := self._speech.prepare(text, cache=True):
            # Marked, so the app drops it when it could not be said right away.
            self._hub.send({"type": "speak", "audio": audio, "cue": True})

    def _remind_in(self, run: _Run, seconds: float) -> None:
        run.remind_timer = asyncio.get_running_loop().call_later(seconds, self._remind, run)

    def _remind(self, run: _Run) -> None:
        """Say that a long turn is still going, unless the wearer heard something lately or must act first."""
        if self._run is not run:
            return
        if run.waiting or self._approvals:
            run.heard = time.monotonic()
        pause = REMIND_SECONDS if run.reminders < 3 else REMIND_LATER_SECONDS
        left = run.heard + pause - time.monotonic()
        if left <= 0:
            run.reminders += 1
            self._say_cue(run, STILL_WORKING)
            left = REMIND_SECONDS if run.reminders < 3 else REMIND_LATER_SECONDS
        self._remind_in(run, left)

    def _speak_waiting(self, run: _Run) -> None:
        run.group_timer = None
        if self._run is run:
            self._speak(run, run.grouper.flush())

    def _speak_rest(self, run: _Run, text: str) -> None:
        """Say everything that is left before Hermes goes on to something else."""
        for group in [*run.grouper.add(text), run.grouper.flush()]:
            self._speak(run, group)
        run.grouper.restart()

    def _speak(self, run: _Run, text: str) -> None:
        if run.group_timer is not None:
            run.group_timer.cancel()
            run.group_timer = None
        if clip := self._clip(run.speech, text):
            run.spoke = True
            run.heard = time.monotonic()
            self._hub.send({"type": "speak", **clip})

    def _clip(self, speech: _Speech, text: str, full: str | None = None) -> Message | None:
        plain = MEDIA_TAG.sub("", text)
        sentence = plain.strip()
        start = speech.offset + utf16(plain[: len(plain) - len(plain.lstrip())])
        speech.offset += utf16(plain)
        if not sentence or sentence.startswith("```"):
            return None
        # Charge a separator against the whole-answer limit only if the filtered text has one.
        gap = " " if speech.said and (full is None or full[len(speech.said) : len(speech.said) + 1] == " ") else ""
        spoken = speakable(sentence)
        if full is not None:
            spoken = spoken[: max(0, len(full) - len(speech.said) - len(gap))].rstrip()
        audio = self._speech.prepare(spoken, speech.said) if spoken else None
        if audio is None:
            return None
        speech.said += gap + spoken
        clip: Message = {"audio": audio, "sentence": sentence, "start": start}
        parts = sentence_starts(sentence)
        return {**clip, "parts": parts} if len(parts) > 1 else clip

    def _clips(self, text: str) -> list[Message]:
        full = speakable(MEDIA_TAG.sub("", text))
        speech, chunker, grouper = _Speech(), SentenceChunker(), SentenceGrouper()
        clips: list[Message] = []
        sentences = [*chunker.push(text), chunker.flush()]
        for part in [*(group for sentence in sentences for group in grouper.add(sentence)), grouper.flush()]:
            if len(speech.said) >= len(full):
                break
            if clip := self._clip(speech, part, full):
                clips.append(clip)
        return clips

    def _finish_answer(self, text: str, mode: Literal["streamed", "complete", "repeat"]) -> None:
        clips = [] if mode == "streamed" else self._clips(text)
        first: Message = clips[0] if clips else {"audio": None}
        self._hub.send({"type": "final", "text": text, "repeat": mode == "repeat", **first})
        for clip in clips[1:]:
            self._hub.send({"type": "speak", **clip})
