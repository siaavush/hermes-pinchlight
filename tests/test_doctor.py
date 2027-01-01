import asyncio
from types import SimpleNamespace

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from helpers import Rig
from pinchlight import doctor
from pinchlight.devices import Devices
from pinchlight.doctor import check_gateway, check_public, examine, local_address
from pinchlight.media import ImageStore
from pinchlight.server import CHECK_PATH, Server, check_proof

TOKEN = "t" * 40
LOCAL = "http://127.0.0.1:8660"


@pytest.fixture
async def gateway(tmp_path):
    rig = Rig(tmp_path)
    server = Server(
        token=TOKEN,
        devices=Devices(tmp_path),
        static=tmp_path,
        hub=rig.hub,
        conversation=rig.talk,
        speech=rig.speech,
        images=ImageStore(tmp_path / "images", 1),
    )
    async with TestServer(server.app()) as running:
        running.app_socket = rig.socket
        yield running
        rig.hub.close()


def address(server):
    return str(server.make_url("")).rstrip("/")


async def serve(health, live=None):
    """An address that answers in its own way."""
    app = web.Application()
    app.router.add_get("/healthz", health)
    if live:
        app.router.add_get(CHECK_PATH, live)
    server = TestServer(app)
    await server.start_server()
    return server


async def healthy(_request):
    return web.json_response({"ok": True})


def status(code, **headers):
    async def answer(_request):
        return web.Response(status=code, headers=headers)

    return answer


async def test_a_working_setup(gateway):
    base = address(gateway)
    assert (await check_gateway(base, TOKEN)).state == "ok"
    assert (await check_public(base, TOKEN, LOCAL)).state == "ok"
    assert gateway.app_socket.closed is None  # The open app stays connected.


async def test_an_old_key_is_noticed(gateway):
    base = address(gateway)
    assert "older key" in (await check_gateway(base, "u" * 40)).text
    assert "different Pinchlight" in (await check_public(base, "u" * 40, LOCAL)).text


@pytest.mark.parametrize(
    ("health", "live", "expected"),
    [
        (status(502), None, "does not reach the gateway (error 502)"),
        (status(530), None, "does not reach the gateway (error 530)"),
        (status(302, Location="https://login.example.com"), None, "asks for a login"),
        (status(403), None, "asks for a login"),
        (status(404), None, "reaches something else"),
        (status(200), None, "reaches something else"),
        (healthy, None, "does not pass live connections"),
        (healthy, status(403), "changes the Host header"),
    ],
)
async def test_what_is_wrong_with_the_public_address(health, live, expected):
    server = await serve(health, live)
    try:
        finding = await check_public(address(server), TOKEN, LOCAL)
    finally:
        await server.close()
    assert finding.state == "problem" and expected in finding.text and finding.fix


async def test_addresses_that_do_not_answer(gateway, unused_tcp_port_factory, monkeypatch):
    nobody = f"http://127.0.0.1:{unused_tcp_port_factory()}"
    assert "is not answering" in (await check_gateway(nobody, TOKEN)).text
    assert "is not answering" in (await check_public(nobody, TOKEN, LOCAL)).text
    assert "does not exist" in (await check_public("https://nowhere.invalid", TOKEN, LOCAL)).text
    no_tls = address(gateway).replace("http:", "https:")
    assert "HTTPS certificate" in (await check_public(no_tls, TOKEN, LOCAL)).text

    async def slow(_request):
        await asyncio.sleep(5)

    monkeypatch.setattr(doctor, "TIMEOUT_SECONDS", 0.1)
    server = await serve(slow)
    assert "is not answering" in (await check_public(address(server), TOKEN, LOCAL)).text
    await server.close()


async def test_an_older_gateway_needs_a_restart():
    server = await serve(healthy)
    assert "older Pinchlight" in (await check_gateway(address(server), TOKEN)).text
    await server.close()


async def test_the_check_needs_no_sign_in_but_gives_nothing_away(gateway):
    async with aiohttp.ClientSession(address(gateway)) as client:
        nonce = "n" * 20
        async with client.ws_connect(f"{CHECK_PATH}?nonce={nonce}") as live:
            answer = await live.receive_str()
        assert answer == check_proof(TOKEN, nonce) and TOKEN not in answer
        assert (await client.get(CHECK_PATH)).status == 400
        elsewhere = {"Origin": "https://evil.example"}
        assert (await client.get(f"{CHECK_PATH}?nonce={nonce}", headers=elsewhere)).status == 403


class Media:
    def __init__(self, folder, **changes):
        self.clip = folder / "clip.mp3"
        self.used = []
        self.chosen = SimpleNamespace(
            **{
                "transcription_enabled": True,
                "transcription_provider": "groq",
                "synthesis_provider": "edge",
                "language": "en",
                **changes,
            }
        )

    def settings(self):
        return self.chosen

    def accepts_images(self):
        return False

    def synthesize(self, text):
        self.used.append(text)
        self.clip.write_text(text)
        return SimpleNamespace(paths=[str(self.clip)])

    def transcribe(self, path):
        self.used.append(path)
        raise ValueError("No API key")


def run(media, **changes):
    shown = []
    services = SimpleNamespace(media=media, settings=SimpleNamespace(get=lambda key, default=None: default))
    options = {"token": "", "public_url": "", "local": LOCAL, "speech": False, **changes}
    return examine(services, show=shown.append, **options), "\n".join(map(str, shown))


def test_nothing_is_set_up_yet(tmp_path):
    media = Media(tmp_path)
    problems, report = run(media)
    assert problems == 2 and "not set up yet" in report and "no public address" in report
    assert "Speech-to-text is set to groq, listening for en" in report and "may not see photos" in report
    assert not media.used  # Only --speech uses the paid services.


def test_speech_is_tested_only_when_asked(tmp_path):
    media = Media(tmp_path)
    problems, report = run(media, speech=True)
    assert problems == 3 and "Text-to-speech works (edge)" in report
    assert "Speech-to-text failed: No API key" in report
    assert not media.clip.exists()


def test_speech_to_text_that_is_off_or_not_ready(tmp_path):
    assert "✗ Speech-to-text is off" in run(Media(tmp_path, transcription_enabled=False))[1]
    assert "! No speech-to-text is ready yet" in run(Media(tmp_path, transcription_provider="none"))[1]


def test_public_address_waits_for_the_gateway(monkeypatch, tmp_path):
    async def down(_base, _token):
        return doctor.Finding("problem", "down")

    monkeypatch.setattr(doctor, "check_gateway", down)
    problems, report = run(Media(tmp_path), token=TOKEN, public_url="https://glasses.example.com")
    assert problems == 1 and "https://glasses.example.com was not checked" in report


def test_local_address():
    assert local_address(None, 8660) == local_address("0.0.0.0", 8660) == LOCAL  # noqa: S104
    assert local_address("::", 8660) == "http://[::1]:8660"
    assert local_address("192.168.1.5", 1) == "http://192.168.1.5:1"
