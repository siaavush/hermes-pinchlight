"""What the agent can do with the glasses: camera, location, cards and yes/no questions."""

from collections.abc import Mapping
from typing import Annotated

from hermes_sdk import Plugin, ToolCall, ToolError
from pydantic import Field

from .hub import GlassesError
from .media import decode_data_url
from .transport import PLATFORM, Transport

CAMERA_SECONDS = 45.0
CONFIRM_SECONDS = 60.0
LOCATION_SECONDS = 20.0
CARD_SECONDS = 10.0
MAX_FRAMES = 8


def add_tools(plugin: Plugin, live: Mapping[str, Transport]) -> None:
    def glasses(ctx: ToolCall) -> Transport:
        transport = live.get(ctx.services.profile)
        if transport is None:
            raise GlassesError("Pinchlight is not running in this Hermes process. It works from the gateway.")
        return transport

    def request(ctx: ToolCall, kind: str, args: dict[str, object], timeout: float) -> Mapping[str, object]:
        answer = glasses(ctx).request(kind, args, timeout, lambda: ctx.interrupted)
        return answer if isinstance(answer, dict) else {}

    def confirmed(ctx: ToolCall, question: str) -> bool:
        return request(ctx, "confirm", {"question": question}, CONFIRM_SECONDS).get("confirmed") is True

    def allow_sensor(ctx: ToolCall, what: str) -> None:
        """Only the wearer's own running request uses camera and location without asking.

        Scheduled jobs and other chats must ask first.
        """
        origin = ctx.session.origin
        mine = origin is not None and origin.platform == PLATFORM
        if mine and glasses(ctx).conversation.is_active(origin.thread_id):
            return
        if not confirmed(ctx, f"Allow Hermes to {what}?"):
            raise GlassesError("The wearer did not allow it.")

    def keep(ctx: ToolCall, picture: object) -> str:
        mime, data = decode_data_url(str(picture))
        saved = ctx.services.media.save_inbound(
            data, filename=f"glasses.{mime.split('/')[1]}", mime_type=mime, kind="image"
        )
        return saved.path

    @plugin.tool(default_platforms=(PLATFORM,), summary="Take a photo with the glasses", emoji="📷")
    def pinchlight_capture_photo(
        ctx: ToolCall, reason: Annotated[str, Field(max_length=80, description="Short reason shown to the wearer")] = ""
    ) -> object:
        """Take a photo with the wearer's Meta Ray-Ban Display camera, showing what they are looking at.

        Returns a file path. Call vision_analyze with that path as image_url to see the photo. Use this for any
        question about what is in front of the wearer when no photo is attached.
        """
        try:
            allow_sensor(ctx, "take a photo")
            photo = request(ctx, "photo", {"reason": reason}, CAMERA_SECONDS)
            return {"image": keep(ctx, photo.get("dataUrl")), "next": "Call vision_analyze with this path to see it."}
        except (GlassesError, ValueError) as exc:
            return ToolError(str(exc))

    @plugin.tool(default_platforms=(PLATFORM,), summary="Record a short clip with the glasses", emoji="🎥")
    def pinchlight_record_clip(
        ctx: ToolCall, seconds: Annotated[int, Field(ge=1, le=8, description="Clip length in seconds")] = 3
    ) -> object:
        """Record a short clip with the wearer's glasses camera, for when motion or a sequence matters.

        Returns the paths of evenly spaced frames, in order. Call vision_analyze on the frames you need.
        """
        try:
            allow_sensor(ctx, "record a clip")
            clip = request(ctx, "clip", {"seconds": seconds}, CAMERA_SECONDS + seconds)
            frames = clip.get("frames")
            paths = [keep(ctx, frame) for frame in frames[:MAX_FRAMES]] if isinstance(frames, list) else []
            if not paths:
                return ToolError("The clip had no pictures.")
            return {"frames": paths, "seconds": seconds, "next": "Call vision_analyze on the frames you need."}
        except (GlassesError, ValueError) as exc:
            return ToolError(str(exc))

    @plugin.tool(default_platforms=(PLATFORM,), summary="Get the wearer's location", emoji="📍")
    def pinchlight_get_location(ctx: ToolCall) -> object:
        """Get the wearer's current GPS position, from the phone paired with the glasses."""
        try:
            allow_sensor(ctx, "see your location")
            place = request(ctx, "location", {}, LOCATION_SECONDS)
            return {key: place.get(key) for key in ("latitude", "longitude", "accuracy")}
        except GlassesError as exc:
            return ToolError(str(exc))

    @plugin.tool(default_platforms=(PLATFORM,), summary="Show a card on the glasses", emoji="🪧")
    def pinchlight_show_card(
        ctx: ToolCall,
        title: Annotated[str, Field(max_length=60)],
        body: Annotated[str, Field(max_length=600)],
    ) -> object:
        """Show a short card on the glasses display, for example directions, a list or a code."""
        try:
            request(ctx, "card", {"title": title, "body": body}, CARD_SECONDS)
            return "Shown on the glasses."
        except GlassesError as exc:
            return ToolError(str(exc))

    @plugin.tool(default_platforms=(PLATFORM,), summary="Ask the wearer yes or no", emoji="❓")
    def pinchlight_confirm(ctx: ToolCall, question: Annotated[str, Field(max_length=200)]) -> object:
        """Ask the wearer a yes/no question on the glasses and wait for the answer.

        Use it before anything irreversible. It does not replace Hermes's own approval prompts.
        """
        try:
            return "The wearer said yes." if confirmed(ctx, question) else "The wearer said no."
        except GlassesError as exc:
            return ToolError(str(exc))
