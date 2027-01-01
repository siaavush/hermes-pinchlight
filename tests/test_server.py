import asyncio

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer

from helpers import Rig
from pinchlight.media import ImageStore
from pinchlight.server import COOKIE_NAME, MAX_RECORDING_BYTES, Server, cookie_value

TOKEN = "t" * 40


@pytest.fixture
async def site(tmp_path):
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / ".well-known").mkdir()
    (static / "index.html").write_text("<p>app</p>")
    (static / "assets" / "a.js").write_text("1")
    (static / ".well-known" / "pinchlight.svg").write_text("<svg/>")
    (tmp_path / "secret.txt").write_text("secret")
    rig = Rig(tmp_path)
    server = Server(
        token=TOKEN,
        static=static,
        hub=rig.hub,
        conversation=rig.talk,
        speech=rig.speech,
        images=ImageStore(tmp_path / "images", 1),
    )
    async with TestClient(TestServer(server.app()), cookie_jar=aiohttp.DummyCookieJar()) as client:
        client.rig = rig
        yield client
        rig.hub.close()


AUTH = {"Authorization": f"Bearer {TOKEN}"}


def test_short_token_is_refused(tmp_path):
    with pytest.raises(ValueError, match="at least 32"):
        Server(token="short", static=tmp_path, hub=None, conversation=None, speech=None, images=None)


async def test_everything_private_needs_sign_in(site):
    for path in ("/", "/assets/a.js", "/audio/x", "/media/x", "/ws"):
        assert (await site.get(path)).status == 401, path
    for path in ("/api/stt", "/api/log"):
        assert (await site.post(path)).status == 401, path
    assert (await site.get("/", headers={"Authorization": "Bearer nope"})).status == 401
    page = await site.get("/", headers={"Accept": "text/html"})
    assert page.status == 401 and "/login.js" in await page.text()
    for path in ("/healthz", "/login.js", "/.well-known/pinchlight.svg"):
        assert (await site.get(path)).status == 200, path


async def test_login_sets_a_safe_cookie(site):
    assert (await site.post("/api/login", json={"key": "wrong"})).status == 401
    assert (await site.post("/api/login", json={"key": 5})).status == 401
    ok = await site.post("/api/login", json={"key": TOKEN})
    cookie = ok.headers["Set-Cookie"]
    assert ok.status == 204 and TOKEN not in cookie
    assert all(part in cookie for part in ("HttpOnly", "Secure", "SameSite=Lax"))
    signed_in = {"Cookie": f"{COOKIE_NAME}={cookie_value(TOKEN)}"}
    assert (await site.get("/", headers=signed_in)).status == 200


async def test_sign_ins_are_logged_without_the_key(site, caplog):
    caplog.set_level("INFO", "pinchlight.server")
    await site.post("/api/login", json={"key": "wrong"})
    assert not caplog.messages
    await site.post("/api/login", json={"key": TOKEN}, headers={"User-Agent": "Glasses\tApp"})
    assert caplog.messages == ["Pinchlight: a device signed in: Glasses App"]


async def test_other_sites_are_refused(site):
    evil = {**AUTH, "Origin": "https://evil.example"}
    assert (await site.post("/api/log", json={}, headers=evil)).status == 403
    assert (await site.get("/ws", headers=evil)).status == 403
    proxied = {**AUTH, "Origin": "https://g.example", "X-Forwarded-Host": "g.example"}
    assert (await site.post("/api/log", json={}, headers=proxied)).status == 204


async def test_files_headers_and_traversal(site):
    page = await site.get("/", headers=AUTH)
    assert await page.text() == "<p>app</p>"
    assert "frame-ancestors 'none'" in page.headers["Content-Security-Policy"]
    assert page.headers["X-Content-Type-Options"] == "nosniff"
    assert "immutable" in (await site.get("/assets/a.js", headers=AUTH)).headers["Cache-Control"]
    for path in ("/%2e%2e/secret.txt", "/..%2fsecret.txt", "/assets/..%2f..%2fsecret.txt"):
        response = await site.get(path, headers=AUTH)
        assert "secret" not in await response.text()


async def test_bad_input_is_an_error_not_a_crash(site):
    assert (await site.post("/api/login", data="{")).status == 400
    assert (await site.post("/api/login", data="[]")).status == 400
    assert (await site.post("/api/login", data="x" * 5000)).status == 413
    big = await site.post("/api/stt", data=b"0" * (MAX_RECORDING_BYTES + 1), headers=AUTH)
    assert big.status == 413


async def test_speech(site):
    heard = await site.post("/api/stt", data=b"audio", headers={**AUTH, "Content-Type": "audio/webm"})
    assert await heard.json() == {"text": "hello"}
    clip = site.rig.speech.prepare("Hi there.")
    audio = await site.get(f"/audio/{clip}", headers=AUTH)
    assert audio.content_type == "audio/mpeg" and await audio.read() == b"Hi there."
    assert (await site.get("/audio/nope", headers=AUTH)).status == 404

    def broken(_):
        raise RuntimeError("no key sk-secret")

    site.rig.backend.synthesize = site.rig.backend.transcribe = broken
    clip = site.rig.speech.prepare("Other.")
    for response in (
        await site.get(f"/audio/{clip}", headers=AUTH),
        await site.post("/api/stt", data=b"audio", headers=AUTH),
    ):
        assert response.status == 502 and "sk-secret" not in await response.text()


async def test_live_connection_and_reconnect(site):
    rig = site.rig
    async with site.ws_connect("/ws", headers=AUTH) as socket:
        hello = await socket.receive_json()
        assert hello["type"] == "hello" and hello["turns"] == []
        await socket.send_str("not json")
        await socket.send_json({"type": "ask", "text": "hi"})
        assert (await socket.receive_json())["label"] == "Thinking"
        seen = rig.hub.latest
    await asyncio.sleep(0.05)
    await rig.answer("Hello.")
    async with site.ws_connect(f"/ws?epoch={rig.hub.epoch}&after={seen}", headers=AUTH) as socket:
        assert "turns" not in await socket.receive_json()
        kinds = [(await socket.receive_json())["type"] for _ in range(2)]
        assert kinds == ["delta", "final"]
        async with site.ws_connect("/ws", headers=AUTH) as newer:
            assert (await newer.receive_json())["turns"] == [{"question": "hi", "answer": "Hello."}]
            closed = await socket.receive()
            assert closed.data == 4000
