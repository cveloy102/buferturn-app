"""Explicit Secret Service storage; never write a code or key to a settings file."""
import json
from pathlib import Path
import secrets

from sync import SyncClient

HISTORY = "history-v1"
CONNECTION = "connection-v1"


class Vault:
    def __init__(self, cancellable=None):
        import gi
        gi.require_version("Secret", "1")
        from gi.repository import Secret

        self.secret = Secret
        self.schema = Secret.Schema.new("io.buferturn.app", Secret.SchemaFlags.NONE,
                                        {"slot": Secret.SchemaAttributeType.STRING})
        self.cancel = cancellable

    def get(self, slot):
        return self.secret.password_lookup_sync(self.schema, {"slot": slot}, self.cancel)

    def set(self, slot, label, value):
        if not self.secret.password_store_sync(self.schema, {"slot": slot},
                                               self.secret.COLLECTION_DEFAULT,
                                               label, value, self.cancel):
            raise ValueError("keyring unavailable")

    def remove(self, slot):
        cleared = self.secret.password_clear_sync(self.schema, {"slot": slot}, self.cancel)
        if not cleared and self.get(slot) is not None:
            raise ValueError("keyring unavailable")

    def history_key(self, path: Path):
        value = self.get(HISTORY)
        if value is None:
            if path.exists():
                raise ValueError("missing key for existing history")
            value = secrets.token_hex(32)
            self.set(HISTORY, "BuferTURN · ключ локальной истории", value)
        key = bytes.fromhex(value)
        if len(key) != 32:
            raise ValueError("history key")
        return key

    def save_link(self, marker: Path, address, code):
        # A non-secret marker avoids querying or unlocking the keyring on every startup.
        if not code.startswith("dt2."):
            raise ValueError("store only per-device credentials")
        SyncClient(address, code)
        marker.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        if marker.exists() or marker.with_name("unlink-pending.v1").exists():
            raise ValueError("forget the previous link first")
        self.set(CONNECTION, "BuferTURN · обмен между устройствами",
                 json.dumps([address, code]))
        try:
            marker.touch(mode=0o600, exist_ok=False)
        except OSError:
            self.remove(CONNECTION)
            raise

    def restore_link(self, marker: Path):
        if marker.is_file():
            value = self.get(CONNECTION)
            if value is None or len(value) > 4096:
                raise ValueError("missing connection")
            address, code = json.loads(value)
            if not isinstance(code, str) or not code.startswith("dt2."):
                raise ValueError("new invitation required")
            # Constructing the client validates both values. No network request.
            return SyncClient(address, code)
        return None

    def forget_link(self, marker: Path):
        # A failed keyring operation must not reconnect on the next launch.
        pending = marker.with_name("unlink-pending.v1")
        if marker.exists():
            marker.replace(pending)
        self.remove(CONNECTION)
        pending.unlink(missing_ok=True)
