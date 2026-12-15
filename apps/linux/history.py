"""Session history with optional encrypted, bounded local persistence."""
from dataclasses import dataclass
import os
from pathlib import Path
import secrets
import struct
import tempfile
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from sync import Clip, MAX_AGE_MS, MAX_BLOB, MAX_BYTES, MAX_ITEMS

HEADER = struct.Struct(">QI")  # acquisition time (ms), encrypted record length
AAD = b"buferturn/linux/history/v1:"


def now_ms():
    return time.time_ns() // 1_000_000


@dataclass(frozen=True)
class Record:
    created_at: int
    clip: Clip


class History:
    def __init__(self, path=None, key=None):
        self.path = path
        self.records: list[Record] = []
        if path is not None:
            self._aes = AESGCM(key)
            if path.exists():
                self._load()
                self.prune()

    def _load(self):
        with self.path.open("rb") as stream:
            total = 0
            while header := stream.read(HEADER.size):
                if len(header) != HEADER.size:
                    raise ValueError("truncated archive header")
                created, size = HEADER.unpack(header)
                total += size
                if not 30 <= size <= MAX_BLOB or total > MAX_BYTES or len(self.records) >= MAX_ITEMS:
                    raise ValueError("history")
                blob = stream.read(size)
                if len(blob) != size:
                    raise ValueError("history")
                plain = self._aes.decrypt(blob[:12], blob[12:], AAD + header)
                self.records.append(Record(created, Clip.unpack(plain)))

    def _replace(self, rows):
        if self.path is not None:
            self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as stream:
                tmp = Path(stream.name)
                try:
                    for record in rows:
                        nonce = secrets.token_bytes(12)
                        payload = record.clip.pack()
                        header = HEADER.pack(record.created_at, len(payload) + 28)
                        stream.write(header + nonce + self._aes.encrypt(nonce, payload, AAD + header))
                    stream.flush()
                    os.fsync(stream.fileno())
                    os.replace(tmp, self.path)
                finally:
                    tmp.unlink(missing_ok=True)
        self.records = rows

    def prune(self, now=None):
        now = now_ms() if now is None else now
        rows = [r for r in self.records if 0 <= now - r.created_at < MAX_AGE_MS]
        if len(rows) != len(self.records):
            # An unwritable disk must not leave expired entries available to copy.
            self.records = rows
            self._replace(rows)

    def merge(self, incoming, now=None):
        now = now_ms() if now is None else now
        rows, seen = [], set()
        size = 0
        # Session records and a reopened archive are combined in a single atomic write.
        for row in sorted([*incoming, *self.records], key=lambda r: r.created_at, reverse=True):
            if row.clip in seen or not 0 <= now - row.created_at < MAX_AGE_MS:
                continue
            size += len(row.clip.payload) + 29
            if len(rows) >= MAX_ITEMS or size > MAX_BYTES:
                break
            rows.append(row)
            seen.add(row.clip)
        self._replace(rows)

    def add(self, clip, now=None):
        now = now_ms() if now is None else now
        self.merge([Record(now, clip)], now)

    def remove(self, record):
        self._replace([r for r in self.records if r != record])

    def clear(self):
        self._replace([])


def data_home():
    target = Path(os.getenv("XDG_DATA_HOME") or str(Path.home() / ".local/share"))
    return target if target.is_absolute() else Path.home() / ".local/share"


def history_path():
    return data_home() / "io.buferturn.app/history.v1"


def earlier_profile_exists():
    """Existence only: never open older archives, markers or credentials."""
    home = data_home()
    for name in ("buferturn", "buferturn-feed-qa"):
        profile = home / name
        if not profile.is_symlink() and profile.is_dir():
            for filename in ("linked.v1", "history.v1"):
                candidate = profile / filename
                if not candidate.is_symlink() and candidate.is_file():
                    return True
    return False


def link_path():
    return history_path().with_name("linked.v1")


def unlink_path():
    return history_path().with_name("unlink-pending.v1")


def persistent_history(cancellable=None):
    # Import only on opt-in; no Secret Service required for the session-only mode.
    from vault import Vault

    path = history_path()
    return History(path, Vault(cancellable).history_key(path))
