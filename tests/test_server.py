import asyncio

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer

from helpers import Rig
from pinchlight.devices import LINK_SECONDS, SEEN_EVERY_SECONDS, UNUSED_SECONDS, Devices
from pinchlight.media import ImageStore
from pinchlight.server import COOKIE_NAME, MAX_RECORDING_BYTES, Server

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
    devices = Devices(tmp_path / "data")
    server = Server(
        token=TOKEN,
        devices=devices,
        static=static,
        hub=rig.hub,
        conversation=rig.talk,
        speech=rig.speech,
        images=ImageStore(tmp_path / "images", 1),
        keepalive=0.2,
    )
    async with TestClient(TestServer(server.app()), cookie_jar=aiohttp.DummyCookieJar()) as client:
        client.rig, client.devices = rig, devices
        client.signed_in = {"Cookie": f"{COOKIE_NAME}={devices.sign_in(devices.new_link(), 'Glasses')}"}
        yield client
        rig.hub.close()


def test_short_token_is_refused(tmp_path):
    with pytest.raises(ValueError, match="at least 32"):
        Server(token="short", devices=None, static=tmp_path, hub=None, conversation=None, speech=None, images=None)


async def test_everything_private_needs_sign_in(site):
    for path in ("/", "/assets/a.js", "/audio/x", "/media/x", "/ws"):
        assert (await site.get(path)).status == 401, path
    for path in ("/api/stt", "/api/log"):
        assert (await site.post(path)).status == 401, path
    assert (await site.get("/", headers={"Cookie": f"{COOKIE_NAME}=nope"})).status == 401
    page = await site.get("/", headers={"Accept": "text/html"})
    assert page.status == 401 and "/login.js" in await page.text()
    for path in ("/healthz", "/login.js", "/.well-known/pinchlight.svg"):
        assert (await site.get(path)).status == 200, path


async def test_a_link_signs_in_once_with_a_safe_cookie(site):
    unused, code = site.devices.new_link(), site.devices.new_link()
    for bad in ("wrong", 5, "", unused, TOKEN):
        assert (await site.post("/api/login", json={"key": bad})).status == 401
    tries = await asyncio.gather(*(site.post("/api/login", json={"key": code}) for _ in range(5)))
    assert sorted(each.status for each in tries) == [204, 401, 401, 401, 401]
    cookie = next(each for each in tries if each.status == 204).headers["Set-Cookie"]
    assert code not in cookie and all(part in cookie for part in ("HttpOnly", "Secure", "SameSite=Lax"))
    session = cookie.partition("=")[2].partition(";")[0]
    opened = await site.get("/", headers={"Cookie": f"{COOKIE_NAME}={session}"})
    assert opened.status == 200 and session in opened.headers["Set-Cookie"]  # Lasts a year from the last use.
    assert (await site.get("/", headers={"Authorization": f"Bearer {TOKEN}"})).status == 401


async def test_signing_out_closes_an_idle_app(site):
    async with site.ws_connect("/ws", headers=site.signed_in) as socket:
        await socket.receive_json()
        assert site.devices.sign_out(site.devices.all()[0].id)
        async with asyncio.timeout(2):
            while (message := await socket.receive()).type is aiohttp.WSMsgType.TEXT:
                pass
        assert message.data == 4001
    assert (await site.get("/", headers=site.signed_in)).status == 401


async def test_a_signed_out_app_cannot_ask(site):
    async with site.ws_connect("/ws", headers=site.signed_in) as socket:
        await socket.receive_json()
        site.devices.sign_out_all()
        await socket.send_json({"type": "ask", "text": "hi"})
        assert (await socket.receive()).data == 4001
    assert not site.rig.talk.busy


def test_devices_expire_and_keep_no_secrets(tmp_path):
    now = [1_000_000.0]
    devices = Devices(tmp_path, clock=lambda: now[0])
    late = devices.new_link()
    now[0] += LINK_SECONDS
    assert devices.sign_in(late, "") is None
    code = devices.new_link()
    first = devices.sign_in(code, "Glasses")
    second = devices.sign_in(devices.new_link(), "Phone")
    stored = (tmp_path / "devices.db").read_bytes()
    assert not any(secret.encode() in stored for secret in (late, code, first, second))
    assert (tmp_path / "devices.db").stat().st_mode & 0o777 == 0o600

    now[0] += SEEN_EVERY_SECONDS
    assert devices.knows(first) and [device.seen == now[0] for device in devices.all()] == [True, False]
    now[0] += UNUSED_SECONDS - 1
    assert devices.knows(first) and not devices.knows(second) and not devices.knows("")
    assert [device.browser for device in devices.all()] == ["Glasses"]

    waiting = devices.new_link()
    assert devices.sign_out_all() == 2 and devices.sign_in(waiting, "") is None
    assert not devices.sign_out(1) and not devices.knows(first)


async def test_sign_ins_are_logged_without_the_key(site, caplog):
    caplog.set_level("INFO", "pinchlight.server")
    await site.post("/api/login", json={"key": "wrong"})
    assert not caplog.messages
    await site.post("/api/login", json={"key": site.devices.new_link()}, headers={"User-Agent": "Glasses\tApp"})
    assert caplog.messages == ["Pinchlight: a device signed in: Glasses App"]


async def test_other_sites_are_refused(site):
    evil = {**site.signed_in, "Origin": "https://evil.example"}
    assert (await site.post("/api/log", json={}, headers=evil)).status == 403
    assert (await site.get("/ws", headers=evil)).status == 403
    proxied = {**site.signed_in, "Origin": "https://g.example", "X-Forwarded-Host": "g.example"}
    assert (await site.post("/api/log", json={}, headers=proxied)).status == 204


async def test_files_headers_and_traversal(site):
    page = await site.get("/", headers=site.signed_in)
    assert await page.text() == "<p>app</p>"
    assert "frame-ancestors 'none'" in page.headers["Content-Security-Policy"]
    assert page.headers["X-Content-Type-Options"] == "nosniff"
    assert "immutable" in (await site.get("/assets/a.js", headers=site.signed_in)).headers["Cache-Control"]
    for path in ("/%2e%2e/secret.txt", "/..%2fsecret.txt", "/assets/..%2f..%2fsecret.txt"):
        response = await site.get(path, headers=site.signed_in)
        assert "secret" not in await response.text()


async def test_bad_input_is_an_error_not_a_crash(site):
    assert (await site.post("/api/login", data="{")).status == 400
    assert (await site.post("/api/login", data="[]")).status == 400
    assert (await site.post("/api/login", data="x" * 5000)).status == 413
    big = await site.post("/api/stt", data=b"0" * (MAX_RECORDING_BYTES + 1), headers=site.signed_in)
    assert big.status == 413


async def test_speech(site):
    heard = await site.post("/api/stt", data=b"audio", headers={**site.signed_in, "Content-Type": "audio/webm"})
    assert await heard.json() == {"text": "hello"}
    clip = site.rig.speech.prepare("Hi there.")
    audio = await site.get(f"/audio/{clip}", headers=site.signed_in)
    assert audio.content_type == "audio/mpeg" and await audio.read() == b"Hi there."
    assert (await site.get("/audio/nope", headers=site.signed_in)).status == 404

    def broken(_):
        raise RuntimeError("no key sk-secret")

    site.rig.backend.synthesize = site.rig.backend.transcribe = broken
    clip = site.rig.speech.prepare("Other.")
    for response in (
        await site.get(f"/audio/{clip}", headers=site.signed_in),
        await site.post("/api/stt", data=b"audio", headers=site.signed_in),
    ):
        assert response.status == 502 and "sk-secret" not in await response.text()


async def test_live_connection_and_reconnect(site):
    rig = site.rig
    async with site.ws_connect("/ws", headers=site.signed_in) as socket:
        hello = await socket.receive_json()
        assert hello["type"] == "hello" and hello["turns"] == []
        await socket.send_str("not json")
        await socket.send_json({"type": "ask", "text": "hi"})
        assert (await socket.receive_json())["type"] == "question"
        assert (await socket.receive_json())["label"] == "Thinking"
        seen = rig.hub.latest
    await asyncio.sleep(0.05)
    await rig.answer("Hello.")
    async with site.ws_connect(f"/ws?epoch={rig.hub.epoch}&after={seen}", headers=site.signed_in) as socket:
        assert "turns" not in await socket.receive_json()
        kinds = [(await socket.receive_json())["type"] for _ in range(2)]
        assert kinds == ["delta", "final"]
        async with site.ws_connect("/ws", headers=site.signed_in) as newer:
            assert (await newer.receive_json())["turns"] == [{"question": "hi", "answer": "Hello."}]
            closed = await socket.receive()
            assert closed.data == 4000
