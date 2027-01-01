"""Declares the channel, its hooks, tools, skill and `hermes pinchlight` commands."""

import secrets as random
import time
from collections.abc import Mapping
from urllib.parse import urlsplit

from hermes_sdk import CliContext, CliResult, HookContext, Plugin, Services, input, stream, tool
from hermes_sdk.commands import CliArgument
from hermes_sdk.hooks import HumanWaitEnded, HumanWaitStarted, StreamDelta, ToolFinished, ToolStarted
from hermes_sdk.platform import Platform, PlatformSettings, PlatformTraits

from .devices import LINK_SECONDS, Devices
from .doctor import examine, local_address
from .server import MIN_TOKEN_CHARS
from .tools import add_tools
from .transport import DEFAULT_HOST, DEFAULT_PORT, PLATFORM, WEARER, Transport, visible

HINT = (
    "You are speaking through the wearer's Meta Ray-Ban Display glasses. Your reply is read aloud and shown on a small "
    "display: answer in short, speakable prose, with no markdown, tables, lists or URLs unless asked. Reply in the "
    "language the wearer used. When the request needs sight and no photo is attached, call pinchlight_capture_photo "
    "(or pinchlight_record_clip for motion), then vision_analyze on the path it returns. Call pinchlight_get_location "
    'for "where am I" or nearby questions. Use pinchlight_confirm before doing anything irreversible.'
)


def _token(services: Services) -> str:
    return services.secrets.get("PINCHLIGHT_TOKEN") or ""


def _configured(services: Services) -> bool:
    return len(_token(services)) >= MIN_TOKEN_CHARS


def _seed(services: Services) -> dict[str, object]:
    return {
        "host": services.settings.get("host", DEFAULT_HOST),
        "port": services.settings.get("port", DEFAULT_PORT),
        # Devices sign in with a link that only the owner can create, so there is one user.
        "dm_policy": "allowlist",
        "allow_from": [WEARER],
        "group_policy": "disabled",
    }


def _day(moment: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(moment))


def _add_commands(plugin: Plugin) -> None:
    @plugin.cli_command("pinchlight", "Set up and connect Meta Ray-Ban Display glasses")
    def overview(ctx: CliContext, args: Mapping[str, object]) -> str:
        return "Use: hermes pinchlight setup | doctor | link | devices | sign-out"

    @plugin.cli_command(
        "pinchlight setup",
        "Prepare Hermes for the glasses",
        arguments=(CliArgument("--url", "Public https:// address of your tunnel or proxy"),),
    )
    def setup(ctx: CliContext, args: Mapping[str, object]) -> CliResult:
        services = ctx.services
        url = str(args.get("url") or "").strip().rstrip("/")
        if url:
            parts = urlsplit(url)
            if parts.scheme != "https" or not parts.netloc or parts.path or parts.query or parts.fragment:
                return CliResult("The address must look like https://glasses.example.com", 2)
            services.settings.set("public_url", url)
        if not _configured(services):
            services.secrets.set("PINCHLIGHT_TOKEN", random.token_urlsafe(32))
        # Needed when GATEWAY_ALLOWED_USERS is set. Scheduled jobs deliver to the home channel.
        services.secrets.set("PINCHLIGHT_ALLOWED_USERS", WEARER)
        services.secrets.set("PINCHLIGHT_HOME_CHANNEL", WEARER)
        port = services.settings.get("port", DEFAULT_PORT)
        return CliResult(
            f"Pinchlight is set up.\n\n"
            f"1. Restart the gateway: hermes gateway restart\n"
            f"2. Point your HTTPS tunnel or proxy at http://127.0.0.1:{port}\n"
            f"3. Check everything: hermes pinchlight doctor\n"
            f"4. Create a link for the glasses: hermes pinchlight link"
        )

    @plugin.cli_command("pinchlight link", "Create a link that signs in one device, once")
    def link(ctx: CliContext, args: Mapping[str, object]) -> CliResult:
        if not _configured(ctx.services):
            return CliResult("Not set up yet. Run: hermes pinchlight setup", 1)
        base = str(ctx.services.settings.get("public_url") or "").rstrip("/")
        if not base:
            return CliResult("Add your address first: hermes pinchlight setup --url https://...", 1)
        code = Devices(ctx.services.data_dir).new_link()
        return CliResult(
            f"{base}/#k={code}\n\n"
            f"It signs in one device, once, within {LINK_SECONDS // 60} minutes. "
            f"Any earlier unused link stops working.\n"
            f"Whoever uses it can use your agent as you. Keep it secret."
        )

    @plugin.cli_command("pinchlight devices", "List the signed-in devices")
    def devices(ctx: CliContext, args: Mapping[str, object]) -> str:
        known = Devices(ctx.services.data_dir).all()
        if not known:
            return "No device is signed in. Create a link: hermes pinchlight link"
        lines = [
            f"{device.id}  added {_day(device.added)}, last used {_day(device.seen)}\n   {device.browser or 'Unknown'}"
            for device in known
        ]
        return "\n".join([*lines, "", "To sign one out: hermes pinchlight sign-out NUMBER"])

    @plugin.cli_command(
        "pinchlight sign-out",
        "Sign out a lost or unwanted device",
        arguments=(
            CliArgument("device", "Its number in: hermes pinchlight devices", kind=int, optional=True),
            CliArgument("--all", "Sign out every device and cancel the unused link", flag=True),
        ),
    )
    def sign_out(ctx: CliContext, args: Mapping[str, object]) -> CliResult:
        known, device = Devices(ctx.services.data_dir), args.get("device")
        if args.get("all"):
            return CliResult(f"Signed out: {known.sign_out_all()}. The unused link, if any, no longer works.")
        if not isinstance(device, int):
            return CliResult("Say which one: hermes pinchlight sign-out NUMBER, or --all", 2)
        if not known.sign_out(device):
            return CliResult(f"There is no device {device}. See: hermes pinchlight devices", 1)
        return CliResult(f"Device {device} is signed out.")

    @plugin.cli_command(
        "pinchlight doctor",
        "Check the setup and say how to fix what is wrong",
        arguments=(CliArgument("--speech", "Also say and hear one sentence. Paid providers charge for it", flag=True),),
    )
    def doctor(ctx: CliContext, args: Mapping[str, object]) -> CliResult:
        services = ctx.services
        tested = bool(args.get("speech"))
        extra = services.settings
        problems = examine(
            services,
            token=_token(services),
            public_url=str(extra.get("public_url") or "").rstrip("/"),
            local=local_address(extra.get("host"), extra.get("port", DEFAULT_PORT)),
            speech=tested,
            show=lambda finding: ctx.echo(str(finding)),
        )
        if problems:
            count = "1 problem" if problems == 1 else f"{problems} problems"
            return CliResult(f"\n{count} to fix. Then run this again.", 1)
        more = "" if tested else "To test speech for real, add --speech. "
        return CliResult(
            f"\nEverything checked here is ready. {more}Not checked: your Wearables developer account and "
            f"Developer Mode. The camera and microphone need both."
        )


def declare(plugin: Plugin) -> None:
    # The connected transport of each profile, for hooks and tools that run elsewhere in the gateway.
    live: dict[str, Transport] = {}

    def create(services: Services, settings: PlatformSettings) -> Transport:
        return Transport(services, settings, live)

    plugin.platform(
        Platform(
            name=PLATFORM,
            label="Pinchlight",
            available=lambda: True,
            configured=_configured,
            create=create,
            seed=_seed,
            cards=True,
            access_policy=True,
            allowed_users_env="PINCHLIGHT_ALLOWED_USERS",
            home_channel_env="PINCHLIGHT_HOME_CHANNEL",
            env_enable_credentials=("PINCHLIGHT_TOKEN",),
            traits=PlatformTraits(
                max_message_length=100_000,
                supports_message_editing=False,
                display_tier="minimal",
                platform_hint=HINT,
                emoji="👓",
                listen_port=("port", DEFAULT_PORT),
            ),
        )
    )

    def mine(ctx: HookContext) -> Transport | None:
        """The transport when this event belongs to a glasses conversation."""
        transport = live.get(ctx.services.profile)
        if transport is None:
            return None
        try:
            origin = ctx.session.origin
        except RuntimeError:
            return None
        return transport if origin is not None and origin.platform == PLATFORM else None

    @plugin.on(stream.delta)
    def on_delta(ctx: HookContext, event: StreamDelta) -> None:
        transport = live.get(ctx.services.profile)
        if transport is not None and event.surface == PLATFORM and event.kind == "text":
            transport.post(transport.conversation.on_delta, event.turn_id or "", event.delta)

    @plugin.on(tool.started)
    def on_tool_started(ctx: HookContext, event: ToolStarted) -> None:
        if transport := mine(ctx):
            command = event.args.get("command") if hasattr(event.args, "get") else ""
            transport.post(
                transport.conversation.on_tool_started, event.turn_id or "", event.tool_name, str(command or "")
            )

    @plugin.on(tool.finished)
    def on_tool_finished(ctx: HookContext, event: ToolFinished) -> None:
        if transport := mine(ctx):
            transport.post(transport.conversation.on_tool_finished, event.turn_id or "")

    @plugin.on(input.requested)
    def on_question(ctx: HookContext, event: HumanWaitStarted) -> None:
        transport = live.get(ctx.services.profile)
        if transport is None:
            return
        if event.kind == "approval":
            transport.post(
                transport.conversation.on_wait,
                str(event.request_id),
                str(event.session_key or ""),
                visible(event.prompt),
            )
        elif event.platform == PLATFORM and event.kind == "clarify":
            transport.post(transport.expect_question)

    @plugin.on(input.resolved)
    def on_answered(ctx: HookContext, event: HumanWaitEnded) -> None:
        transport = live.get(ctx.services.profile)
        if transport is not None and event.kind == "approval":
            transport.post(transport.conversation.on_wait_over, str(event.request_id))

    add_tools(plugin, live)
    _add_commands(plugin)
    plugin.skill("glasses", "skills/pinchlight/SKILL.md", "Answer someone who is wearing Meta Ray-Ban Display glasses")
