"""`hermes pinchlight doctor`: finds what stops the glasses from working, and says how to fix it."""

import asyncio
import secrets as random
import shutil
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import aiohttp
from hermes_sdk import Services

from .server import CHECK_PATH, MIN_TOKEN_CHARS, check_proof, same_text

TIMEOUT_SECONDS = 10.0
SPOKEN_TEST = "Pinchlight can hear and speak."
# Some proxies refuse clients that do not look like a browser. The glasses are one.
USER_AGENT = "Mozilla/5.0 (compatible; Pinchlight doctor)"
# A proxy or tunnel answers with these when it works but cannot reach the gateway. 520 to 530 are Cloudflare's.
NO_GATEWAY = frozenset({502, 503, 504, *range(520, 531)})
MARKS = {"ok": "✓", "warning": "!", "problem": "✗"}

RESTART = "hermes gateway restart"


@dataclass(frozen=True, slots=True)
class Finding:
    state: Literal["ok", "warning", "problem"]
    text: str
    fix: str = ""

    def __str__(self) -> str:
        return f"{MARKS[self.state]} {self.text}" + (f"\n    {self.fix}" if self.fix else "")


class _Refused(Exception):
    """The address answered, but not as this gateway should."""

    def __init__(self, stage: Literal["health", "live", "proof"], status: int = 0) -> None:
        super().__init__(stage, status)
        self.stage, self.status = stage, status


async def _probe(base: str, token: str) -> None:
    """Open the live connection as the glasses would. The secret is never sent: the gateway proves it knows it."""
    nonce = random.token_urlsafe(24)
    async with (
        asyncio.timeout(TIMEOUT_SECONDS),
        aiohttp.ClientSession(headers={"User-Agent": USER_AGENT}) as web,
    ):
        async with web.get(f"{base}/healthz", allow_redirects=False) as health:
            try:
                healthy = health.status == 200 and await health.json(content_type=None) == {"ok": True}
            except ValueError:
                healthy = False
            if not healthy:
                raise _Refused("health", health.status)
        try:
            async with web.ws_connect(f"{base}{CHECK_PATH}?nonce={nonce}", origin=base) as live:
                message = await live.receive()
        except aiohttp.WSServerHandshakeError as exc:
            raise _Refused("live", exc.status) from exc
        if message.type is not aiohttp.WSMsgType.TEXT:
            raise _Refused("live")
        if not same_text(message.data, check_proof(token, nonce)):
            raise _Refused("proof")


async def check_gateway(base: str, token: str) -> Finding:
    try:
        await _probe(base, token)
    except _Refused as exc:
        if exc.stage == "health":
            return Finding(
                "problem",
                f"Something other than Pinchlight answers on {base}",
                "Set another port: hermes plugins config pinchlight",
            )
        if exc.stage == "live":
            return Finding("problem", "The gateway still runs an older Pinchlight", f"Restart it: {RESTART}")
        return Finding("problem", "The gateway still uses an older private link", f"Restart it: {RESTART}")
    except (aiohttp.ClientError, OSError, TimeoutError):
        return Finding(
            "problem",
            f"Pinchlight is not answering on {base}",
            f"Start or restart the gateway: {RESTART}. If that does not help, see: hermes logs",
        )
    return Finding("ok", f"The gateway is running Pinchlight on {base}")


async def check_public(base: str, token: str, local: str) -> Finding:
    try:
        await _probe(base, token)
    except _Refused as exc:
        return _refused(base, local, exc)
    except aiohttp.ClientConnectorDNSError:
        return Finding(
            "problem", f"{base} does not exist", "Check the spelling, and that your tunnel or DNS has this name."
        )
    except aiohttp.ClientSSLError:
        return Finding(
            "problem", f"{base} has no valid HTTPS certificate", "The glasses need one. Check your tunnel or proxy."
        )
    except (aiohttp.ClientError, OSError, TimeoutError):
        return Finding(
            "problem",
            f"{base} is not answering",
            f"Check that your tunnel or proxy is running. Some home routers block their own public address: if "
            f"{base}/healthz opens on your phone over mobile data, it works.",
        )
    return Finding("ok", f"{base} reaches this gateway, with live connections")


def _refused(base: str, local: str, exc: _Refused) -> Finding:
    if exc.stage == "proof":
        return Finding("problem", f"{base} reaches a different Pinchlight", f"Point your tunnel or proxy at {local}")
    if exc.stage == "live":
        if exc.status == 403:
            return Finding(
                "problem",
                f"{base} changes the Host header",
                "Make your proxy keep it, or set X-Forwarded-Host to the public name.",
            )
        return Finding(
            "problem", f"{base} does not pass live connections", "Turn on WebSockets in your tunnel or proxy."
        )
    if exc.status in NO_GATEWAY:
        return Finding(
            "problem",
            f"{base} works, but does not reach the gateway (error {exc.status})",
            f"Point your tunnel or proxy at {local}",
        )
    if 300 <= exc.status < 400 or exc.status in (401, 403):
        return Finding(
            "problem",
            f"{base} asks for a login or blocks visitors (status {exc.status})",
            "Remove it for this address, for example Cloudflare Access. Pinchlight has its own sign-in.",
        )
    return Finding("problem", f"{base} reaches something else", f"Point your tunnel or proxy at {local}")


def _speech(services: Services, test: bool) -> Iterator[Finding]:
    try:
        chosen = services.media.settings()
    except Exception as exc:
        yield Finding("problem", f"Hermes's speech settings could not be read: {exc}")
        return
    hears = chosen.transcription_enabled
    if not hears:
        yield Finding(
            "problem", "Speech-to-text is off, so Hermes cannot hear you", "Set stt.enabled to true in Hermes."
        )
    if not test:
        if hears and chosen.transcription_provider in ("", "none"):
            # Hermes can install a local one the first time it is needed.
            yield Finding(
                "warning", "No speech-to-text is ready yet", "Hermes may install one on first use. Try --speech."
            )
        elif hears:
            language = f", listening for {chosen.language}" if chosen.language else ""
            yield Finding("ok", f"Speech-to-text is set to {chosen.transcription_provider}{language}")
        yield Finding("ok", f"Text-to-speech is set to {chosen.synthesis_provider}")
        return
    paths: list[str] = []
    try:
        paths = list(services.media.synthesize(SPOKEN_TEST).paths)
        yield Finding("ok", f"Text-to-speech works ({chosen.synthesis_provider})")
    except Exception as exc:
        yield Finding("problem", f"Text-to-speech failed: {exc}", "Check the tts settings and key in Hermes.")
    try:
        if hears and paths:
            transcript = services.media.transcribe(paths[0])
            if heard := transcript.text.strip():
                yield Finding("ok", f'Speech-to-text works ({transcript.provider}). It heard: "{heard}"')
            else:
                yield Finding("problem", "Speech-to-text heard nothing", "Check the stt settings in Hermes.")
        elif hears:
            yield Finding("warning", "Speech-to-text was not tested, because there was no speech to test it with")
    except Exception as exc:
        yield Finding("problem", f"Speech-to-text failed: {exc}", "Check the stt settings and key in Hermes.")
    finally:
        for path in paths:
            Path(path).unlink(missing_ok=True)


def _extras(services: Services) -> Iterator[Finding]:
    if services.settings.get("stream_speech", True) is not False:
        if shutil.which("ffmpeg"):
            yield Finding("ok", "ffmpeg is installed, so speech can start sooner")
        else:
            yield Finding("warning", "ffmpeg is not installed, so answers start later", "Optional: install ffmpeg.")
    try:
        sees = services.media.accepts_images()
    except Exception:
        sees = False
    if sees:
        yield Finding("ok", "Your model can see photos")
    else:
        yield Finding(
            "warning",
            "Your model may not see photos by itself",
            "Hermes then uses its vision model. If photos do not work, choose one: hermes model",
        )


def local_address(host: object, port: object) -> str:
    """Where this machine reaches the listener. "All addresses" is not one that can be opened."""
    name = {"0.0.0.0": "127.0.0.1", "::": "::1", "": "127.0.0.1"}.get(str(host or ""), str(host))  # noqa: S104
    return f"http://{f'[{name}]' if ':' in name else name}:{port}"


def examine(
    services: Services, *, token: str, public_url: str, local: str, speech: bool, show: Callable[[Finding], None]
) -> int:
    """Run every check, show each result as it comes, and return the number of problems."""
    problems = 0

    def add(finding: Finding) -> bool:
        nonlocal problems
        problems += finding.state == "problem"
        show(finding)
        return finding.state == "ok"

    if len(token) < MIN_TOKEN_CHARS:
        add(Finding("problem", "There is no private link yet", "Create it: hermes pinchlight setup --url https://..."))
    elif add(asyncio.run(check_gateway(local, token))) and public_url:
        add(asyncio.run(check_public(public_url, token, local)))
    elif public_url:
        add(Finding("warning", f"{public_url} was not checked", "Fix the gateway first, then run this again."))
    if not public_url:
        add(
            Finding("problem", "There is no public address yet", "Add yours: hermes pinchlight setup --url https://...")
        )
    for finding in (*_speech(services, speech), *_extras(services)):
        add(finding)
    return problems
