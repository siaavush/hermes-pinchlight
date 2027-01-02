"""Short, friendly progress text for tool calls. Raw tool names never reach the display."""

import re

TOOL_LABELS = {
    "pinchlight_capture_photo": "Looking",
    "pinchlight_record_clip": "Watching",
    "pinchlight_get_location": "Checking location",
    "pinchlight_show_card": "Preparing card",
    "pinchlight_confirm": "Waiting for you",
    "clarify": "Waiting for you",
    "vision_analyze": "Looking",
    "web_search": "Searching the web",
    "web_extract": "Reading the web",
    "read_file": "Checking files",
    "search_files": "Checking files",
    "session_search": "Remembering",
    "cronjob_manage": "Setting a reminder",
    "skill_view": "Thinking",
    "skill_manage": "Thinking",
    "tool_search": "Thinking",
    "tool_describe": "Thinking",
}

COMMAND_LABELS = (
    (re.compile(r"\b(?:notmuch|himalaya|mail|gmail)\b", re.I), "Checking email"),
    (re.compile(r"\bcalendar\b|\bgcal\b", re.I), "Checking calendar"),
    (re.compile(r"^\s*date\b", re.I), "Checking the time"),
    (re.compile(r"\bmaps?\b|\bdirections\b", re.I), "Checking maps"),
    (re.compile(r"research", re.I), "Researching"),
)

# Too vague to say out loud.
SILENT_LABELS = frozenset({"Thinking", "Working"})

_MCP = re.compile(r"^mcp__(.+?)__")
_HOME_ACTION = re.compile(r"call_service|turn_|_set|toggle|activate")


def tool_label(tool: str, command: str = "") -> str:
    found = _MCP.match(tool)
    server = found.group(1) if found else ""
    name = _MCP.sub("", tool)
    if name in TOOL_LABELS:
        return TOOL_LABELS[name]
    if name.startswith("browser_"):
        return "Browsing"
    if server.startswith("ha") or name.startswith("ha_"):
        return "Controlling your home" if _HOME_ACTION.search(name) else "Checking your home"
    if name in ("terminal", "execute_code"):
        return next((label for pattern, label in COMMAND_LABELS if pattern.search(command)), "Working")
    return "Working"


STILL_WORKING = "Still working on it."


def cue_text(label: str) -> str:
    """The one line said while a slow answer is still being worked on."""
    return f"One moment, {label[:1].lower()}{label[1:]}."
