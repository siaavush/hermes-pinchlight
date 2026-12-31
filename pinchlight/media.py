"""Decodes pictures from the glasses, and keeps copies of images Hermes attaches to its replies."""

import base64
import binascii
import re
import shutil
import time
import uuid
from pathlib import Path

IMAGE_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}
MAX_IMAGE_BYTES = 15 * 1024 * 1024
_DATA_URL = re.compile(r"data:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/=]+)")
_ID = re.compile(r"[a-f0-9-]{36}")


def decode_data_url(value: str) -> tuple[str, bytes]:
    match = _DATA_URL.fullmatch(value)
    if match is None:
        raise ValueError("Expected a base64 JPEG, PNG or WebP picture")
    try:
        return match.group(1), base64.b64decode(match.group(2), validate=True)
    except binascii.Error as exc:
        raise ValueError("The picture is damaged") from exc


class ImageStore:
    """Images shown on the display. Files older than the retention time are removed."""

    def __init__(self, folder: Path, retention_days: float) -> None:
        self._folder = folder
        self._retention = retention_days * 86_400

    def add(self, source: str) -> str | None:
        """Copy an image Hermes sent and return its ID, or `None` when it cannot be shown."""
        path = Path(source)
        suffix = path.suffix.lower()
        if suffix not in IMAGE_TYPES or not path.is_file() or path.stat().st_size > MAX_IMAGE_BYTES:
            return None
        self._folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.purge()
        image_id = str(uuid.uuid4())
        target = self._folder / f"{image_id}{suffix}"
        target.touch(mode=0o600)
        shutil.copyfile(path, target)
        return image_id

    def load(self, image_id: str) -> tuple[str, bytes] | None:
        if not _ID.fullmatch(image_id):
            return None
        for suffix, mime in IMAGE_TYPES.items():
            path = self._folder / f"{image_id}{suffix}"
            if path.is_file():
                return mime, path.read_bytes()
        return None

    def purge(self) -> None:
        if not self._folder.is_dir():
            return
        oldest = time.time() - self._retention
        for path in self._folder.iterdir():
            if path.is_file() and path.stat().st_mtime < oldest:
                path.unlink(missing_ok=True)
