"""The channel and tools without a gateway: consent, proactive messages and delivery reports."""

import asyncio
import contextlib
import re
from types import SimpleNamespace

import pytest

pytest.importorskip("hermes_sdk")

from hermes_sdk import ToolError
from hermes_sdk.platform import ApprovalCard, Media, Outbound, PlatformSettings

from helpers import PNG, FakeBackend, FakeSocket, until
from pinchlight.tools import add_tools
from pinchlight.transport import Transport, describe_approval


class Tools:
    def __init__(self, live):
        self.found = {}
        add_tools(self, live)

    def tool(self, **_):
        return lambda function: self.found.setdefault(function.__name__, function)


@pytest.fixture
async def rig(tmp_path):
    media = FakeBackend(tmp_path)
    media.save_inbound = lambda data, **_: SimpleNamespace(path="/saved.png", media_type="image/png")
    services = SimpleNamespace(
        profile="default",
        data_dir=tmp_path,
        media=media,
        settings=SimpleNamespace(get=lambda key, default=None: {"port": 0}.get(key, default)),
        secrets=SimpleNamespace(get=lambda key: "t" * 40),
    )
    live, inbound = {}, []

    async def dispatch(event):
        inbound.append(event)

    transport = Transport(services, PlatformSettings(extra={"port": 0}), live)
    assert await transport.connect(dispatch, report_failure=lambda *_: None, is_reconnect=False)
    socket = FakeSocket()

    def open_app():
        transport.hub.attach(socket, {"type": "hello"})

    def tool(name, origin, **args):
        """Run a tool on another thread, as Hermes does."""
        ctx = SimpleNamespace(services=services, interrupted=False, session=SimpleNamespace(origin=origin))
        return asyncio.create_task(asyncio.to_thread(tools[name], ctx, **args))

    async def answer(kind, result):
        await until(lambda: [m for m in socket.of("request") if m["kind"] == kind])
        request = [m for m in socket.of("request") if m["kind"] == kind][-1]
        transport.hub.resolve({"id": request["id"], "ok": True, "result": result})
        return request

    tools = Tools(live).found
    yield SimpleNamespace(
        transport=transport, socket=socket, inbound=inbound, open_app=open_app, tool=tool, answer=answer, live=live
    )
    with contextlib.suppress(Exception):
        await transport.disconnect()
    assert not live


async def test_closes_its_port_after_hermes_disposed_the_plugin(tmp_path):
    class Services(SimpleNamespace):
        disposed = False

        def __getattribute__(self, name):
            if name != "disposed" and self.disposed:
                raise RuntimeError("plugin activation has been disposed")
            return super().__getattribute__(name)

    services = Services(
        profile="default",
        data_dir=tmp_path,
        media=FakeBackend(tmp_path),
        settings=SimpleNamespace(get=lambda key, default=None: default),
        secrets=SimpleNamespace(get=lambda key: "t" * 40),
    )
    live = {}
    transport = Transport(services, PlatformSettings(extra={"port": 0}), live)
    assert await transport.connect(None, report_failure=lambda *_: None, is_reconnect=False)
    host, port = transport._server._runner.addresses[0][:2]
    services.disposed = True
    await transport.disconnect()
    assert not live
    with pytest.raises(OSError):
        await asyncio.open_connection(host, port)


def message(text="", payload=None, thread=None, **extra):
    return Outbound(chat_id="wearer", text=text, payload=payload, thread_id=thread, **extra)


def origin(platform, thread=None):
    return SimpleNamespace(platform=platform, thread_id=thread)


async def test_camera_asks_first_outside_the_wearers_turn(rig):
    rig.open_app()
    for source in (None, origin("telegram", "x"), origin("pinchlight", "an-older-conversation")):
        rig.socket.sent.clear()
        taking = rig.tool("pinchlight_capture_photo", source)
        asked = await rig.answer("confirm", {"confirmed": False})
        assert "take a photo" in asked["args"]["question"]
        assert isinstance(await taking, ToolError)
        assert not [m for m in rig.socket.of("request") if m["kind"] == "photo"]


async def test_camera_after_consent_and_in_the_wearers_turn(rig):
    rig.open_app()
    taking = rig.tool("pinchlight_capture_photo", origin("telegram", "x"))
    await rig.answer("confirm", {"confirmed": True})
    await rig.answer("photo", {"dataUrl": PNG})
    assert (await taking)["image"] == "/saved.png"

    rig.socket.sent.clear()
    await rig.transport.conversation.ask("look")
    taking = rig.tool("pinchlight_capture_photo", origin("pinchlight", rig.inbound[0].thread_id))
    await rig.answer("photo", {"dataUrl": PNG})
    assert (await taking)["image"] == "/saved.png"
    assert not [m for m in rig.socket.of("request") if m["kind"] == "confirm"]


async def test_tools_fail_clearly_without_the_app(rig):
    result = await rig.tool("pinchlight_show_card", None, title="Hi", body="There")
    assert isinstance(result, ToolError) and "not open" in str(result)


async def test_proactive_message_reports_the_truth(rig):
    failed = await rig.transport.send(message("Your bus is late"))
    assert not failed.success and failed.never_sent
    rig.open_app()
    sending = asyncio.create_task(rig.transport.send(message("Your bus is late")))
    request = await rig.answer("card", True)
    assert request["args"]["body"] == "Your bus is late"
    assert (await sending).success


async def test_scheduled_message_during_a_turn_is_not_taken_for_the_answer(rig):
    rig.open_app()
    await rig.transport.conversation.ask("hi")
    session = rig.inbound[0].thread_id
    sending = asyncio.create_task(
        rig.transport.send(message("Reminder", thread=session, metadata={"job_id": "1", "notify": True}))
    )
    await rig.answer("card", True)
    assert (await sending).success
    await rig.transport.send(message("Hello.", thread=session, metadata={"notify": True}))
    await rig.transport.processing_finished("wearer", rig.inbound[0].message_id, "success")
    assert rig.socket.of("final")[0]["text"] == "Hello."


async def test_approval_when_nobody_is_there_is_not_reported_as_sent(rig):
    card = ApprovalCard("s", "r", (("Allow Once", "once", ""), ("Deny", "deny", "")))
    receipt = await rig.transport.send(message("Allow?", card))
    assert not receipt.success and receipt.never_sent


@pytest.mark.parametrize(
    "command",
    [
        "echo " + "a" * 2900 + " && rm -rf /data",
        "echo '```' && rm -rf /data",
        "echo '````'\n\nrm -rf /data\n```",
        "a\n  b",
    ],
)
def test_the_whole_command_is_read_from_the_approval(command):
    fence = "`" * max([3, *(len(run) + 1 for run in re.findall("`+", command))])
    text = f"Hermes wants to run a command\n{fence}\n{command}\n{fence}\nWhy it was flagged: deletes files\n\nDeadline"
    assert describe_approval(text) == ("deletes files", command)


def test_hidden_characters_in_a_command_are_shown():
    text = "```\necho \u202egpj.exe\u200b\r\n```\nWhy it was flagged: x"
    assert describe_approval(text)[1] == "echo \\u202egpj.exe\\u200b\\u000d"


async def test_a_command_too_long_for_its_card_is_not_reported_as_shown(rig):
    rig.open_app()
    await rig.transport.conversation.ask("hi")
    thread = rig.inbound[0].thread_id
    whole = await rig.transport.send(message("```\nlong\n```", thread=thread, interim=True))
    assert not whole.success and whole.permanent
    assert (await rig.transport.send(message("Working on it", thread=thread, interim=True))).success


async def test_files_the_glasses_cannot_show(rig, tmp_path):
    rig.open_app()
    receipt = await rig.transport.send(message("", Media(kind="document", source=str(tmp_path / "a.pdf"))))
    assert not receipt.success and receipt.permanent
