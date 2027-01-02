"""Connects the glasses to the Hermes gateway: the wearer's words go in, Hermes's messages come out."""

import asyncio
import contextlib
import logging
import re
import shutil
import time
from collections.abc import Callable
from concurrent.futures import CancelledError as FutureCancelledError
from contextvars import ContextVar
from pathlib import Path
from typing import Literal

from hermes_sdk import Services
from hermes_sdk.platform import (
    ApprovalCard,
    Attachment,
    ChatInfo,
    ClarifyCard,
    Dispatch,
    Inbound,
    Media,
    Outbound,
    PlatformSettings,
    Receipt,
    ReportFailure,
)

from . import conversation
from .conversation import Approval, Conversation, Photo
from .devices import Devices
from .hub import GlassesError, Hub, Message
from .languages import SpokenLanguages
from .media import ImageStore
from .server import Server
from .speech import Speech

logger = logging.getLogger(__name__)

PLATFORM = "pinchlight"
# Every signed-in device belongs to one person, so the channel has exactly one user and one chat.
WEARER = "wearer"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8660
STATIC = Path(__file__).resolve().parent.parent / "static"
IDLE_CHECK_SECONDS = 30.0
CARD_SECONDS = 10.0
PURGE_SECONDS = 3600.0

# Hermes makes the fence longer than any run of backticks inside it, so a command cannot end it early.
_FENCE = re.compile(r"(`{3,})[^\n`]*\n(.*?)\n?\1(?!`)", re.S)
# Characters that are invisible or reorder text, so a command could look like a different one.
_HIDDEN = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u00ad\u061c\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]")
_REASON = re.compile(r"^Why it was flagged:\s*(.+)$", re.M)

# What Hermes wraps around the result of a scheduled job.
_JOB = re.compile(r"Cronjob Response: (.+)\n\(job_id: .*\)\n-+\n\n(.*?)(?:\n\nTo stop or manage this job, .*)?", re.S)

# The ID of the command Hermes is handling for Pinchlight, so its confirmation is not shown as an answer.
_in_command: ContextVar[str | None] = ContextVar("pinchlight_in_command", default=None)


def visible(command: str) -> str:
    return _HIDDEN.sub(lambda found: f"\\u{ord(found.group()):04x}", command)


def describe_approval(text: str) -> tuple[str, str]:
    """A short reason and the command, from Hermes's approval message."""
    fence = _FENCE.search(text)
    command = visible(fence.group(2)) if fence else ""
    if reason := _REASON.search(text):
        return reason.group(1).strip(), command
    first = next((line.strip() for line in _FENCE.sub("", text).splitlines() if line.strip()), "")
    return first or "Hermes wants to run an action.", command


def describe_message(text: str) -> tuple[str, str]:
    """A card's title and body. Scheduled jobs show their name instead of the wrapper made for chats."""
    job = _JOB.fullmatch(text.strip())
    return (job.group(1), job.group(2)) if job else ("Hermes", text)


def number(value: object, default: float, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return min(max(float(value), low), high)


def spoken_languages(languages: object) -> SpokenLanguages:
    try:
        return SpokenLanguages.parse(str(languages or ""))
    except ValueError as exc:
        logger.warning("Pinchlight: the languages setting is ignored, %s", exc)
        return SpokenLanguages()


class Transport:
    """One gateway connection. Implements the SDK's `PlatformAdapter` and `ProcessingTransport`."""

    def __init__(self, services: Services, settings: PlatformSettings, live: "dict[str, Transport]") -> None:
        self._services = services
        # Kept, because Hermes refuses service calls once it is replacing the plugin, and closing must still work.
        self._profile = services.profile
        self._settings = settings
        self._live = live
        self._dispatch: Dispatch | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._server: Server | None = None
        self._ticker: asyncio.Task[None] | None = None
        self._question_expected = False
        self.hub = Hub()
        option = services.settings.get
        data = services.data_dir
        self.images = ImageStore(data / "images", number(option("image_days"), 7, 0.01, 3650))
        ffmpeg = shutil.which("ffmpeg") if option("stream_speech", True) is not False else None
        self.speech = Speech(
            services.media, data / "recordings", ffmpeg=ffmpeg, languages=spoken_languages(option("languages", ""))
        )
        self.conversation = Conversation(
            self.hub,
            self.speech,
            self,
            data,
            idle_seconds=60 * number(option("idle_reset_minutes"), 30, 0, 100_000),
            cue_seconds=number(option("cue_after_seconds"), 3, 0, 600),
        )

    # PlatformAdapter

    async def connect(self, dispatch: Dispatch, *, report_failure: ReportFailure, is_reconnect: bool) -> bool:
        host = str(self._settings.extra.get("host") or DEFAULT_HOST)
        port = int(number(self._settings.extra.get("port"), DEFAULT_PORT, 0, 65_535))
        try:
            self._server = Server(
                token=self._services.secrets.get("PINCHLIGHT_TOKEN") or "",
                devices=Devices(self._services.data_dir),
                static=STATIC,
                hub=self.hub,
                conversation=self.conversation,
                speech=self.speech,
                images=self.images,
            )
            await self._server.start(host, port)
        except (OSError, ValueError) as exc:
            logger.error("Pinchlight could not start on %s:%s: %s", host, port, exc)
            await self.disconnect()
            return False
        self._dispatch = dispatch
        self._loop = asyncio.get_running_loop()
        self._ticker = asyncio.create_task(self._tick())
        self._live[self._profile] = self
        logger.info("Pinchlight is listening on http://%s:%s", host, port)
        return True

    async def disconnect(self) -> None:
        if self._live.get(self._profile) is self:
            del self._live[self._profile]
        self._dispatch = self._loop = None
        ticker, self._ticker = self._ticker, None
        if ticker is not None:
            ticker.cancel()
        server, self._server = self._server, None
        if server is not None:
            await server.stop()

    async def get_chat_info(self, chat_id: str) -> ChatInfo:
        return ChatInfo("Pinchlight", "dm")

    async def send(self, message: Outbound) -> Receipt:
        done = Receipt(True, message_id=conversation.new_id())
        payload = message.payload
        ours = self.conversation.is_active(message.thread_id)
        if isinstance(payload, ApprovalCard):
            if not self.hub.connected and not ours:
                return Receipt(False, error="The glasses app is not open", never_sent=True)
            description, command = describe_approval(message.text)
            self.conversation.on_approval(
                Approval(
                    payload.session_key,
                    message.thread_id,
                    description,
                    command,
                    approvable=any(choice == "once" for _, choice, _ in payload.actions),
                    ours=ours,
                )
            )
            return done
        if isinstance(payload, ClarifyCard):
            if not ours:
                return Receipt(False, error="The wearer is not in this conversation", never_sent=True)
            self._question_expected = False
            options = "\n".join(f"{index}. {choice}" for index, choice in enumerate(payload.choices, 1))
            self.conversation.on_question(f"{message.text}\n{options}")
            return done
        if isinstance(payload, Media):
            return await self._send_media(message, payload, ours, done)
        command = _in_command.get()
        # Words added to a turn that just ended get a turn of their own, and its answer counts.
        if command is not None and not self.conversation.is_answering(command):
            return done
        if message.interim and message.text.startswith("```\n") and message.text.endswith("\n```"):
            # A command too long for its approval card, sent ahead of it. Saying it was not shown makes
            # Hermes offer only Deny, so nobody approves a command they could not read.
            return Receipt(False, error="The command is too long for the glasses", never_sent=True, permanent=True)
        meta = message.metadata or {}
        # Sent on purpose by a scheduled job or another chat, not part of this turn.
        proactive = "job_id" in meta or message.origin not in (None, PLATFORM)
        if ours and not proactive:
            if self._question_expected:
                self._question_expected = False
                self.conversation.on_question(message.text)
            elif meta.get("notify") and not message.interim:
                self.conversation.on_final(message.text)
            else:
                # Progress and tips. The display already shows live text and what Hermes is doing.
                logger.debug("Pinchlight: not shown: %.80s", message.text)
            return done
        if message.interim:
            return done
        return await self._show(*describe_message(message.text), done)

    async def _send_media(self, message: Outbound, media: Media, ours: bool, done: Receipt) -> Receipt:
        if media.kind == "voice" and ours:
            return done  # Pinchlight already reads answers aloud.
        if media.kind not in ("image", "image_url", "animation_url"):
            return Receipt(False, error=f"The glasses cannot show a {media.kind}", permanent=True)
        try:
            source = media.source
            if media.kind != "image":
                source = await asyncio.to_thread(self._services.media.cache, "image", source)
            image_id = await asyncio.to_thread(self.images.add, source)
        except Exception as exc:
            logger.warning("Pinchlight: could not load an image: %s", exc)
            image_id = None
        if image_id is None:
            return Receipt(False, error="The image could not be shown", permanent=True)
        if ours:
            self.conversation.on_image(image_id)
            return done
        title, body = describe_message(message.text)
        return await self._show(title, f"{body}\nMEDIA:/media/{image_id}".strip(), done)

    async def _show(self, title: str, body: str, done: Receipt) -> Receipt:
        """Show a message that is not an answer, and report success only when the app confirms it."""
        try:
            await self.hub.request("card", {"title": title, "body": body}, CARD_SECONDS)
        except GlassesError as exc:
            return Receipt(False, error=str(exc), never_sent=True)
        return done

    async def processing_started(self, chat_id: str, message_id: str | None) -> None:
        self.conversation.on_started(message_id)

    async def processing_finished(
        self, chat_id: str, message_id: str | None, outcome: Literal["success", "failure", "cancelled"]
    ) -> None:
        await self.conversation.on_finished(message_id, outcome)

    # conversation.Gateway

    async def store(self, photos: list[Photo]) -> list[Attachment]:
        def save() -> list[Attachment]:
            return [
                self._services.media.save_inbound(
                    data, filename=f"glasses.{mime.split('/')[1]}", mime_type=mime, kind="image"
                )
                for mime, data in photos
            ]

        return await asyncio.to_thread(save)

    async def ask(self, session: str, message_id: str, text: str, photos: list[object]) -> None:
        media = tuple(photo for photo in photos if isinstance(photo, Attachment))
        await self._pass_on(session, message_id, text, media)

    async def command(self, session: str | None, text: str) -> None:
        await self._send_command(session, conversation.new_id(), text)

    async def steer(self, session: str, message_id: str, text: str) -> None:
        await self._send_command(session, message_id, f"/steer {text}")

    async def _send_command(self, session: str | None, message_id: str, text: str) -> None:
        token = _in_command.set(message_id)
        try:
            await self._pass_on(session, message_id, text)
        finally:
            _in_command.reset(token)

    async def _pass_on(
        self, session: str | None, message_id: str, text: str, media: tuple[Attachment, ...] = ()
    ) -> None:
        if self._dispatch is None:
            raise RuntimeError("Pinchlight is not connected to Hermes")
        await self._dispatch(
            Inbound(
                chat_id=WEARER,
                user_id=WEARER,
                user_name="Wearer",
                chat_name="Pinchlight",
                text=text,
                message_id=message_id,
                thread_id=session,
                media=media,
                kind="photo" if media else "text",
            )
        )

    # Hooks and tools run on other threads

    def post(self, callback: Callable[..., None], *args: object) -> None:
        """Run a callback on the gateway's loop. Dropped once the connection has closed."""
        if self._loop is not None:
            with contextlib.suppress(RuntimeError):
                self._loop.call_soon_threadsafe(callback, *args)

    def expect_question(self) -> None:
        self._question_expected = True

    def request(self, kind: str, args: Message, timeout: float, interrupted: Callable[[], bool]) -> object:
        """Ask the glasses for something from a tool's thread."""
        if self._loop is None:
            raise GlassesError("Pinchlight is not running.")
        waiting = asyncio.run_coroutine_threadsafe(self.hub.request(kind, args, timeout), self._loop)
        while True:
            try:
                return waiting.result(0.25)
            except FutureCancelledError:
                raise GlassesError("Pinchlight is shutting down.") from None
            except TimeoutError:
                if interrupted():
                    waiting.cancel()
                    raise GlassesError("The wearer stopped the request.") from None

    async def _tick(self) -> None:
        """Clear the screen after a quiet period, and remove old images."""
        idle = self.conversation.idle_seconds
        pause = min(IDLE_CHECK_SECONDS, max(1.0, idle / 5)) if idle else IDLE_CHECK_SECONDS
        purged = time.monotonic()
        while True:
            await asyncio.sleep(pause)
            await self.conversation.expire_if_idle()
            if time.monotonic() - purged >= PURGE_SECONDS:
                purged = time.monotonic()
                await asyncio.to_thread(self.images.purge)
