"""The web server the glasses connect to: sign-in, the app's files, speech and the live connection."""

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import WSCloseCode, WSMsgType, web

from .conversation import Conversation
from .devices import Devices
from .hub import KEEPALIVE_SECONDS, Hub
from .media import ImageStore
from .speech import Speech

logger = logging.getLogger(__name__)

COOKIE_NAME = "pinchlight_session"
MIN_TOKEN_CHARS = 32
MAX_RECORDING_BYTES = 10 * 1024 * 1024
MAX_MESSAGE_BYTES = 16 * 1024 * 1024
YEAR_SECONDS = 60 * 60 * 24 * 365
SIGNED_OUT = 4001
CHECK_PATH = "/ws/check"

# The glasses launcher reads the app's name and icon without signing in.
PUBLIC_FILES = frozenset({"/.well-known/meta-wearables-manifest.json", "/.well-known/pinchlight.svg"})
FILE_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Strict-Transport-Security": "max-age=31536000",
    "Permissions-Policy": "camera=(self), microphone=(self), geolocation=(self)",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
        "connect-src 'self' wss:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
    ),
}

# The code in a /#k=CODE link stays in the browser: it never reaches a request line or a proxy log.
# It works once, so it is sent only on a press. Otherwise a link preview or the Meta AI app could use it up.
LOGIN_PAGE = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1"><title>Pinchlight</title></head>'
    '<body style="background:#000;color:#fff;font:16px system-ui;padding:24px">'
    '<p id="m">This device is not signed in. Run "hermes pinchlight link" and open the new link here.</p>'
    '<button id="b" hidden style="background:#fff;color:#000;border:0;border-radius:24px;'
    'font:inherit;padding:12px 24px">'
    "Pinch to sign in</button>"
    '<script src="/login.js"></script></body></html>'
)
LOGIN_SCRIPT = """const key = new URLSearchParams(location.hash.slice(1)).get('k');
if (key) {
  const button = document.getElementById('b');
  const show = text => { document.getElementById('m').textContent = text; };
  show('Connect this device to your Hermes?');
  button.hidden = false;
  button.focus();
  button.onclick = async () => {
    button.hidden = true;
    show('Signing in');
    try {
      const response = await fetch('/api/login', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({key}),
      });
      if (response.ok || response.status === 401) history.replaceState(null, '', location.pathname + location.search);
      if (response.ok) return location.reload();
      if (response.status === 401) {
        return show('This link was already used or has expired. Run "hermes pinchlight link" for a new one.');
      }
    } catch {}
    show('Could not reach Pinchlight.');
    button.textContent = 'Try again';
    button.hidden = false;
    button.focus();
  };
}
"""

Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


def same_text(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8", "replace"), right.encode("utf-8", "replace"))


def check_proof(token: str, nonce: str) -> str:
    """Shows that this gateway has the secret, without revealing it."""
    return hmac.new(token.encode(), f"pinchlight-check:{nonce}".encode(), hashlib.sha256).hexdigest()


def same_origin(request: web.Request) -> bool:
    """Browsers name the page that sent a request; it must be ours.

    Proxies that rewrite Host pass the original in X-Forwarded-Host, which another site's page cannot set.
    """
    origin = request.headers.get("Origin")
    if origin is None:
        return True
    try:
        host = urlsplit(origin).netloc
    except ValueError:
        return False
    forwarded = request.headers.get("X-Forwarded-Host", "").split(",")[0].strip()
    return bool(host) and host in (request.headers.get("Host"), forwarded)


def printable(value: object, limit: int) -> str:
    """Safe to put in a log or on a terminal."""
    return re.sub(r"[^\x20-\x7e]", " ", str(value or ""))[:limit]


def error(status: int, text: str) -> web.Response:
    return web.json_response({"error": text}, status=status, headers={"Cache-Control": "no-store"})


class _Outbox:
    """Lets the hub send without waiting. A connection that cannot keep up is closed."""

    LIMIT = 4000

    def __init__(self, socket: web.WebSocketResponse) -> None:
        self._socket = socket
        self._queue: asyncio.Queue[str | tuple[int, str]] = asyncio.Queue(self.LIMIT)

    def send(self, data: str) -> None:
        try:
            self._queue.put_nowait(data)
        except asyncio.QueueFull:
            # Dropping one message would leave a gap. The app reconnects and gets them all again.
            self.close(1013, "Too slow")

    def close(self, code: int, reason: str) -> None:
        while not self._queue.empty():
            self._queue.get_nowait()
        self._queue.put_nowait((code, reason))

    async def run(self) -> None:
        with contextlib.suppress(ConnectionError, RuntimeError):
            while True:
                item = await self._queue.get()
                if isinstance(item, str):
                    await self._socket.send_str(item)
                else:
                    await self._socket.close(code=item[0], message=item[1].encode())
                    return


class Server:
    def __init__(
        self,
        *,
        token: str,
        devices: Devices,
        static: Path,
        hub: Hub,
        conversation: Conversation,
        speech: Speech,
        images: ImageStore,
        keepalive: float = KEEPALIVE_SECONDS,
    ) -> None:
        if len(token) < MIN_TOKEN_CHARS:
            raise ValueError(f"PINCHLIGHT_TOKEN must be at least {MIN_TOKEN_CHARS} characters")
        self._token = token
        self._devices = devices
        self._static = static.resolve()
        self._hub = hub
        self._conversation = conversation
        self._speech = speech
        self._images = images
        self._keepalive = keepalive
        self._runner: web.AppRunner | None = None
        self._tasks: set[asyncio.Task[None]] = set()

    def app(self) -> web.Application:
        app = web.Application(middlewares=[self._guard], client_max_size=MAX_RECORDING_BYTES)
        app.router.add_get("/healthz", self._health)
        app.router.add_get("/login.js", self._login_script)
        app.router.add_post("/api/login", self._login)
        app.router.add_post("/api/log", self._log)
        app.router.add_post("/api/stt", self._transcribe)
        app.router.add_get("/audio/{id}", self._audio)
        app.router.add_get("/media/{id}", self._media)
        app.router.add_get("/ws", self._live)
        app.router.add_get(CHECK_PATH, self._check)
        app.router.add_get("/{path:.*}", self._file)
        return app

    async def start(self, host: str, port: int) -> int:
        """Listen, and return the port in use."""
        self._runner = web.AppRunner(self.app(), access_log=None, shutdown_timeout=2.0)
        await self._runner.setup()
        await web.TCPSite(self._runner, host, port).start()
        return int(self._runner.addresses[0][1])

    async def stop(self) -> None:
        self._hub.close()
        for task in tuple(self._tasks):
            task.cancel()
        runner, self._runner = self._runner, None
        if runner is not None:
            await runner.cleanup()

    # Access

    def _signed_in(self, request: web.Request) -> bool:
        return self._devices.knows(request.cookies.get(COOKIE_NAME, ""))

    @staticmethod
    def _keep_signed_in(response: web.StreamResponse, session: str) -> None:
        response.set_cookie(
            COOKIE_NAME, session, max_age=YEAR_SECONDS, path="/", httponly=True, secure=True, samesite="Lax"
        )

    @web.middleware
    async def _guard(self, request: web.Request, handler: Handler) -> web.StreamResponse:
        try:
            response = await self._admit(request, handler)
        except web.HTTPException as exc:
            response = error(exc.status, exc.reason)
        except Exception:
            logger.exception("Pinchlight: request failed: %s", request.path)
            response = error(500, "Something went wrong.")
        if not response.prepared:
            response.headers.update(SECURITY_HEADERS)
        return response

    async def _admit(self, request: web.Request, handler: Handler) -> web.StreamResponse:
        path = request.path
        if (request.method not in ("GET", "HEAD") or path in ("/ws", CHECK_PATH)) and not same_origin(request):
            return error(403, "Cross-origin request")
        open_paths = ("/healthz", "/login.js", "/api/login", CHECK_PATH)
        if path in open_paths or path in PUBLIC_FILES or self._signed_in(request):
            return await handler(request)
        if request.method == "GET" and "text/html" in request.headers.get("Accept", ""):
            return web.Response(
                status=401, text=LOGIN_PAGE, content_type="text/html", headers={"Cache-Control": "no-store"}
            )
        return error(401, "Unauthorized")

    async def _health(self, _request: web.Request) -> web.Response:
        return web.json_response({"ok": True})

    async def _check(self, request: web.Request) -> web.StreamResponse:
        """For `hermes pinchlight doctor`. Apart from the hub, so it never disturbs the app on the glasses."""
        nonce = request.query.get("nonce", "")
        if not re.fullmatch(r"[\w-]{16,64}", nonce, re.ASCII):
            return error(400, "Bad request")
        socket = web.WebSocketResponse(timeout=2.0)
        await socket.prepare(request)
        with contextlib.suppress(ConnectionError):
            await socket.send_str(check_proof(self._token, nonce))
            await socket.close()
        return socket

    async def _login_script(self, _request: web.Request) -> web.Response:
        return web.Response(text=LOGIN_SCRIPT, content_type="text/javascript", headers={"Cache-Control": "no-cache"})

    async def _login(self, request: web.Request) -> web.Response:
        key = (await self._json(request)).get("key")
        browser = printable(request.headers.get("User-Agent"), 200)
        session = self._devices.sign_in(key, browser) if isinstance(key, str) else None
        if session is None:
            return error(401, "Invalid key")
        # Shows how often the glasses lose their sign-in.
        logger.info("Pinchlight: a device signed in: %s", browser)
        response = web.Response(status=204)
        self._keep_signed_in(response, session)
        return response

    @staticmethod
    async def _json(request: web.Request) -> dict[str, object]:
        if (request.content_length or 0) > 4096:
            raise web.HTTPRequestEntityTooLarge(4096, request.content_length or 0)
        try:
            body = json.loads(await request.text() or "{}")
        except ValueError as exc:
            raise web.HTTPBadRequest(reason="Bad request") from exc
        if not isinstance(body, dict):
            raise web.HTTPBadRequest(reason="Bad request")
        return body

    # App

    async def _log(self, request: web.Request) -> web.Response:
        body = await self._json(request)
        logger.info("Pinchlight app: %s %s", printable(body.get("event"), 40), printable(body.get("detail"), 300))
        return web.Response(status=204)

    async def _transcribe(self, request: web.Request) -> web.Response:
        audio = await request.read()
        try:
            text = await self._speech.transcribe(audio, request.headers.get("Content-Type", ""))
        except Exception:
            logger.exception("Pinchlight: speech recognition failed")
            return error(502, "Speech recognition failed. Check Hermes's stt settings.")
        return web.json_response({"text": text}, headers={"Cache-Control": "no-store"})

    async def _audio(self, request: web.Request) -> web.StreamResponse:
        try:
            clip = await self._speech.audio(request.match_info["id"])
        except Exception:
            logger.exception("Pinchlight: speech synthesis failed")
            return error(502, "Speech synthesis failed. Check Hermes's tts settings.")
        if clip is None:
            return error(404, "Not found")
        mime, chunks = clip
        response = web.StreamResponse(
            headers={"Content-Type": mime, "Cache-Control": "no-store", "Accept-Ranges": "none"}
        )
        async with contextlib.aclosing(chunks):
            try:
                await response.prepare(request)
                async for data in chunks:
                    await response.write(data)
                await response.write_eof()
            except ConnectionResetError:
                pass  # The wearer moved on. Closing the stream also stops the speech provider.
            except Exception:
                # Too late for an error status; the app plays what it got and goes on.
                logger.exception("Pinchlight: speech stopped partway")
        return response

    async def _media(self, request: web.Request) -> web.Response:
        image = await asyncio.to_thread(self._images.load, request.match_info["id"])
        if image is None:
            return error(404, "Not found")
        return web.Response(body=image[1], content_type=image[0], headers={"Cache-Control": "private, max-age=86400"})

    async def _file(self, request: web.Request) -> web.StreamResponse:
        relative = request.match_info["path"]
        target = (self._static / relative).resolve() if "\0" not in relative else self._static
        if target != self._static and self._static not in target.parents:
            return error(400, "Bad path")
        if not target.is_file():
            target = self._static / "index.html"
        if not target.is_file():
            return error(404, "The web app is missing from this install")
        fixed = target.parent.name == "assets"
        response = web.FileResponse(
            target,
            headers={
                "Content-Type": FILE_TYPES.get(target.suffix, "application/octet-stream"),
                "Cache-Control": "public, max-age=31536000, immutable" if fixed else "no-cache",
            },
        )
        if target.name == "index.html" and (session := request.cookies.get(COOKIE_NAME)):
            # Each time the app opens, its sign-in lasts a year again.
            self._keep_signed_in(response, session)
        return response

    # Live connection

    async def _live(self, request: web.Request) -> web.StreamResponse:
        socket = web.WebSocketResponse(heartbeat=self._keepalive, max_msg_size=MAX_MESSAGE_BYTES)
        await socket.prepare(request)
        outbox = _Outbox(socket)
        writer = asyncio.create_task(outbox.run())
        pinger = asyncio.create_task(self._ping(outbox, request))
        epoch = request.query.get("epoch")
        number = request.query.get("after", "")
        after = int(number) if re.fullmatch(r"\d{1,15}", number) else None
        # An app that was away briefly gets what it missed; any other gets this session's turns.
        fresh = not self._hub.can_resume(epoch, after)
        self._hub.attach(outbox, self._conversation.hello(history=fresh), epoch, after)
        if fresh:
            self._conversation.opened()
        self._spawn(self._conversation.expire_if_idle())
        try:
            async for item in socket:
                if item.type is not WSMsgType.TEXT:
                    continue
                if not self._signed_in(request):
                    outbox.close(SIGNED_OUT, "Signed out")
                    continue
                try:
                    message = json.loads(item.data)
                except ValueError:
                    continue
                if isinstance(message, dict):
                    # Not awaited: a stop must get through while a question is being handled.
                    self._spawn(self._conversation.handle(message))
        finally:
            self._hub.detach(outbox)
            pinger.cancel()
            writer.cancel()
            if not socket.closed:
                await socket.close(code=WSCloseCode.GOING_AWAY)
        return socket

    async def _ping(self, outbox: _Outbox, request: web.Request) -> None:
        while True:
            await asyncio.sleep(self._keepalive)
            if not self._signed_in(request):
                outbox.close(SIGNED_OUT, "Signed out")
                return
            self._hub.ping(outbox)

    def _spawn(self, work: Awaitable[None]) -> None:
        async def run() -> None:
            try:
                await work
            except Exception:
                logger.exception("Pinchlight: could not handle a message from the glasses")
                self._hub.send({"type": "error", "message": "Something went wrong. Try again."})

        task = asyncio.create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
