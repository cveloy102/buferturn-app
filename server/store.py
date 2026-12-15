"""Short-lived, bounded encrypted envelopes; never holds key or clipboard plaintext."""
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .pairing import BLOCKED, digest_arg

MAX_ITEMS = 50
MAX_BYTES = 25 * 1024 * 1024
MAX_PAYLOAD = 5 * 1024 * 1024
OVERHEAD = 12 + 1 + 16  # nonce + encrypted type + GCM tag
MAX_ENVELOPE = MAX_PAYLOAD + OVERHEAD
MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000
SCHEMA = 2
INVITE_TTL_MS = 24 * 60 * 60 * 1000
MAX_DEVICES = 32
APPLICATION_ID = int.from_bytes(b"BTRN", "big")


class Denied(Exception):
    """No such space, or access revoked in the middle of a request."""


class Store:
    def __init__(self, path: Path, now_ms=None):
        self.path = Path(path)
        self.now_ms = now_ms or (lambda: time.time_ns() // 1_000_000)
        if self.path.is_symlink():
            raise ValueError("The database must be a dedicated regular file, not a symlink")
        with self._db(initialize=True) as db:
            db.execute(f"PRAGMA application_id={APPLICATION_ID}")
            db.execute(f"PRAGMA user_version={SCHEMA}")
            db.execute("CREATE TABLE IF NOT EXISTS spaces (digest TEXT PRIMARY KEY NOT NULL)")
            db.execute("""
                CREATE TABLE IF NOT EXISTS clips (
                    seq INTEGER PRIMARY KEY,
                    space TEXT NOT NULL REFERENCES spaces(digest) ON DELETE CASCADE,
                    id TEXT NOT NULL,
                    created INTEGER NOT NULL,
                    body BLOB NOT NULL,
                    UNIQUE (space, id)
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS devices (
                    digest TEXT PRIMARY KEY NOT NULL,
                    space TEXT NOT NULL REFERENCES spaces(digest) ON DELETE CASCADE,
                    activated INTEGER NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS invites (
                    digest TEXT PRIMARY KEY NOT NULL,
                    space TEXT NOT NULL REFERENCES spaces(digest) ON DELETE CASCADE,
                    expires INTEGER NOT NULL,
                    device TEXT UNIQUE REFERENCES devices(digest) ON DELETE CASCADE
                )
            """)
            # Tombstones contain only random authorization digests, never contents or a
            # device name. An operator typo cannot silently reactivate any retired code.
            db.execute("CREATE TABLE IF NOT EXISTS retired (digest TEXT PRIMARY KEY NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS devices_by_space ON devices(space)")
            db.execute("CREATE INDEX IF NOT EXISTS invites_by_space ON invites(space)")
            db.execute("CREATE INDEX IF NOT EXISTS invites_expiry ON invites(expires)")
            db.execute("CREATE INDEX IF NOT EXISTS clips_recent ON clips(space, seq DESC)")
            db.execute("CREATE INDEX IF NOT EXISTS clips_expiry ON clips(created)")
        self.purge()

    @contextmanager
    def _db(self, *, write=False, initialize=False):
        # Never silently create a fresh database if the configured file
        # disappears at runtime. Only explicit startup can initialize one.
        mode = "rwc" if initialize else "rw"
        db = sqlite3.connect(self.path.absolute().as_uri() + "?mode=" + mode,
                             uri=True, timeout=5, isolation_level=None)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE" if write or initialize else "BEGIN")
            app_id = db.execute("PRAGMA application_id").fetchone()[0]
            if app_id != APPLICATION_ID:
                if not initialize or app_id or db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                    raise ValueError("Not a BuferTURN database")
            schema = db.execute("PRAGMA user_version").fetchone()[0]
            if schema != SCHEMA and not (initialize and not app_id and schema == 0):
                # Never turn an old shared bearer into a device, associate old
                # ciphertext with new rooms, or mutate someone else's database.
                raise ValueError("Start a separate empty BuferTURN v2 database. Legacy data unchanged.")
            yield db
            db.commit()
        finally:
            db.close()  # rolls back on any exception

    @staticmethod
    def _used(db, digest):
        return digest in BLOCKED or db.execute("""
            SELECT 1 FROM spaces WHERE digest=?
            UNION ALL SELECT 1 FROM invites WHERE digest=?
            UNION ALL SELECT 1 FROM devices WHERE digest=?
            UNION ALL SELECT 1 FROM retired WHERE digest=? LIMIT 1
        """, (digest,) * 4).fetchone() is not None

    @staticmethod
    def _expire(db, now):
        db.execute("INSERT OR IGNORE INTO retired SELECT digest FROM invites WHERE expires<=?", (now,))
        db.execute("DELETE FROM invites WHERE expires<=?", (now,))

    def _allow(self, db, space, invites, *, fresh=False):
        now = self.now_ms()
        self._expire(db, now)
        space = digest_arg(space)
        digests = tuple(map(digest_arg, invites))
        if not 1 <= len(digests) <= MAX_DEVICES or len(set(digests)) != len(digests):
            raise ValueError("Expected 1 to 32 distinct invitations")
        if db.execute("SELECT 1 FROM spaces WHERE digest=?", (space,)).fetchone():
            if fresh:
                raise ValueError("Rotation requires an entirely new space")
        elif self._used(db, space):
            raise ValueError("Retired, invalid or public test space")
        else:
            db.execute("INSERT INTO spaces VALUES(?)", (space,))
        occupied = db.execute("""
            SELECT (SELECT COUNT(*) FROM devices WHERE space=?)
                 + (SELECT COUNT(*) FROM invites WHERE space=? AND device IS NULL)
        """, (space, space)).fetchone()[0]
        if occupied + len(digests) > MAX_DEVICES:
            raise ValueError("Too many active devices and pending invitations")
        for digest in digests:
            if self._used(db, digest):
                raise ValueError("Duplicate, retired or public test invitation")
            db.execute("INSERT INTO invites(digest,space,expires) VALUES (?,?,?)",
                       (digest, space, now + INVITE_TTL_MS))

    def allow(self, space, invites):
        with self._db(write=True) as db:
            self._allow(db, space, invites)

    def claim(self, invitation, device):
        device = digest_arg(device)
        with self._db(write=True) as db:
            now = self.now_ms()
            row = db.execute("SELECT space,device FROM invites WHERE digest=? AND expires>?",
                             (invitation, now)).fetchone()
            if row is None:
                raise Denied
            space, existing = row
            if existing is not None:
                if existing != device or self._check(db, device) != space:
                    raise Denied
                return 204  # safe, byte-identical retry after a lost response
            if self._used(db, device):
                raise Denied
            db.execute("INSERT INTO devices VALUES(?,?,?)", (device, space, now))
            db.execute("UPDATE invites SET device=? WHERE digest=?", (device, invitation))
            return 201

    def devices(self, space):
        with self._db() as db:
            return db.execute("SELECT digest, activated FROM devices WHERE space=? ORDER BY activated,digest",
                              (digest_arg(space),)).fetchall()

    def revoke(self, digest):
        digest = digest_arg(digest)
        with self._db(write=True) as db:
            # Supports cancellation of an unused invite as well as a device.
            entry = db.execute("SELECT device FROM invites WHERE digest=?", (digest,)).fetchone()
            if entry is not None and entry[0] is not None:
                digest = entry[0]
            known = db.execute("SELECT 1 FROM devices WHERE digest=?", (digest,)).fetchone()
            if not (known or entry):
                return 0
            db.execute("INSERT OR IGNORE INTO retired SELECT digest FROM invites WHERE device=?", (digest,))
            db.execute("INSERT OR IGNORE INTO retired VALUES(?)", (digest,))
            db.execute("DELETE FROM devices WHERE digest=?", (digest,))
            db.execute("DELETE FROM invites WHERE digest=?", (digest,))
            return 1

    def rotate(self, old, new, invites):
        old = digest_arg(old)
        with self._db(write=True) as db:
            if not db.execute("SELECT 1 FROM spaces WHERE digest=?", (old,)).fetchone():
                raise ValueError("Original space not found")
            self._allow(db, new, invites, fresh=True)
            db.execute("INSERT INTO retired SELECT digest FROM invites WHERE space=?", (old,))
            db.execute("INSERT INTO retired SELECT digest FROM devices WHERE space=?", (old,))
            db.execute("INSERT INTO retired VALUES(?)", (old,))
            db.execute("DELETE FROM spaces WHERE digest=?", (old,))

    def purge(self):
        with self._db(write=True) as db:
            now = self.now_ms()
            self._expire(db, now)
            db.execute("DELETE FROM clips WHERE created<=?", (now - MAX_AGE_MS,))

    @staticmethod
    def _check(db, device):
        row = db.execute("SELECT space FROM devices WHERE digest=?", (device,)).fetchone()
        if row is None:
            raise Denied
        return row[0]

    def check(self, device):
        with self._db() as db:
            return self._check(db, device)

    def put(self, space, item_id, envelope):
        if not OVERHEAD < len(envelope) <= MAX_ENVELOPE:
            raise ValueError("Invalid envelope size")
        with self._db(write=True) as db:
            space = self._check(db, space)
            now = self.now_ms()
            db.execute("DELETE FROM clips WHERE space=? AND created<=?", (space, now - MAX_AGE_MS))
            prev = db.execute("SELECT body FROM clips WHERE space=? AND id=?", (space, item_id)).fetchone()
            if prev:
                return 204 if prev[0] == envelope else 409
            db.execute("INSERT INTO clips(space,id,created,body) VALUES(?,?,?,?)",
                       (space, item_id, now, envelope))
            # Newest first even if two clients publish in the same millisecond.
            db.execute("""
                DELETE FROM clips WHERE seq IN (
                    SELECT seq FROM (
                        SELECT seq,
                               ROW_NUMBER() OVER (ORDER BY seq DESC) AS position,
                               SUM(length(body)) OVER (ORDER BY seq DESC) AS used
                        FROM clips WHERE space=?
                    ) WHERE position>? OR used>?
                )
            """, (space, MAX_ITEMS, MAX_BYTES))
            return 201

    def snapshot(self, space):
        with self._db() as db:
            space = self._check(db, space)
            rows = db.execute("""
                SELECT id, created, length(body) FROM clips
                WHERE space=? AND created>? ORDER BY seq DESC LIMIT ?
            """, (space, self.now_ms() - MAX_AGE_MS, MAX_ITEMS))
            return [{"id": row[0], "createdAt": row[1], "size": row[2]} for row in rows]

    def get(self, space, item_id):
        with self._db() as db:
            space = self._check(db, space)
            row = db.execute("SELECT body FROM clips WHERE space=? AND id=? AND created>?",
                             (space, item_id, self.now_ms() - MAX_AGE_MS)).fetchone()
            return row[0] if row else None

    def delete(self, space, item_id):
        with self._db(write=True) as db:
            space = self._check(db, space)
            db.execute("DELETE FROM clips WHERE space=? AND id=?", (space, item_id))
