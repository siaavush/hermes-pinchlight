"""Who may use this gateway: one single-use link at a time, and a separate sign-in for each device.

Shared by the gateway and the `hermes pinchlight` commands, which are different processes. Codes and sign-ins are
random and only their hashes are kept, so the file cannot be used to sign in.
"""

import contextlib
import hashlib
import secrets
import sqlite3
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

LINK_SECONDS = 15 * 60
# Browsers forget a cookie after about this long too. Opening the app starts it again.
UNUSED_SECONDS = 365 * 86_400
SEEN_EVERY_SECONDS = 3600

_TABLES = """
CREATE TABLE IF NOT EXISTS link (only INTEGER PRIMARY KEY CHECK (only = 1), hash TEXT NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS device (
    id INTEGER PRIMARY KEY AUTOINCREMENT, hash TEXT NOT NULL UNIQUE, browser TEXT NOT NULL,
    added REAL NOT NULL, seen REAL NOT NULL
);
"""


@dataclass(frozen=True, slots=True)
class Device:
    id: int
    browser: str
    added: float
    seen: float


def _hash(secret: str) -> str:
    # No salt or slow hash is needed: these are 256 random bits, not passwords.
    return hashlib.sha256(secret.encode("utf-8", "replace")).hexdigest()


class Devices:
    def __init__(self, folder: Path, clock: Callable[[], float] = time.time) -> None:
        self._path = folder / "devices.db"
        self._clock = clock

    @contextlib.contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        if not self._path.exists():
            self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            self._path.touch(mode=0o600)
        with contextlib.closing(sqlite3.connect(self._path, timeout=5)) as db, db:
            db.executescript(_TABLES)
            yield db

    def new_link(self) -> str:
        """A code that signs in one device, once. Any earlier unused code stops working."""
        code = secrets.token_urlsafe(32)
        with self._open() as db:
            db.execute("REPLACE INTO link VALUES (1, ?, ?)", (_hash(code), self._clock() + LINK_SECONDS))
        return code

    def sign_in(self, code: str, browser: str) -> str | None:
        """Use up `code` and return the new device's own sign-in, or `None` when the code is not valid."""
        now = self._clock()
        with self._open() as db:
            # Deleting is what claims the code, so only one of two devices trying at once can succeed.
            if not db.execute("DELETE FROM link WHERE hash = ? AND expires > ?", (_hash(code), now)).rowcount:
                return None
            db.execute("DELETE FROM device WHERE seen <= ?", (now - UNUSED_SECONDS,))
            session = secrets.token_urlsafe(32)
            db.execute(
                "INSERT INTO device (hash, browser, added, seen) VALUES (?, ?, ?, ?)",
                (_hash(session), browser, now, now),
            )
        return session

    def knows(self, session: str) -> bool:
        if not session:
            return False
        now = self._clock()
        with self._open() as db:
            row = db.execute(
                "SELECT id, seen FROM device WHERE hash = ? AND seen > ?", (_hash(session), now - UNUSED_SECONDS)
            ).fetchone()
            if row and now - row[1] >= SEEN_EVERY_SECONDS:
                db.execute("UPDATE device SET seen = ? WHERE id = ?", (now, row[0]))
        return row is not None

    def all(self) -> list[Device]:
        with self._open() as db:
            rows = db.execute(
                "SELECT id, browser, added, seen FROM device WHERE seen > ? ORDER BY id",
                (self._clock() - UNUSED_SECONDS,),
            ).fetchall()
        return [Device(*row) for row in rows]

    def sign_out(self, device: int) -> bool:
        with self._open() as db:
            return db.execute("DELETE FROM device WHERE id = ?", (device,)).rowcount > 0

    def sign_out_all(self) -> int:
        """Sign out every device and cancel the unused link."""
        with self._open() as db:
            db.execute("DELETE FROM link")
            return db.execute("DELETE FROM device").rowcount
