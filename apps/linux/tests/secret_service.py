"""Round-trip only against the throwaway session started by smoke.sh."""
import os
from pathlib import Path
import sys

home = Path.home()
if (str(home) != os.getenv("XDG_RUNTIME_DIR") or home / "data" != Path(os.environ["XDG_DATA_HOME"])
        or "xvfb-run." not in os.getenv("XAUTHORITY", "") or not os.getenv("DBUS_SESSION_BUS_ADDRESS")):
    raise SystemExit("Run via smoke.sh only")

sys.path.insert(0, str(Path(os.environ["BUFER_TEST_LAUNCHER"]).resolve().parent))
from history import persistent_history
from sync import Clip

history = persistent_history()
clip = Clip(1, b"synthetic clipboard for desktop integration")
history.add(clip)
assert history.path.is_relative_to(home)
assert clip.payload not in history.path.read_bytes()
assert history.path.stat().st_mode & 0o777 == 0o600
assert persistent_history().records == history.records
history.clear()
assert not persistent_history().records
print("Linux: private Secret Service archive save, unlock and clear passed")
from history import link_path
from vault import Vault, HISTORY
from sync import b64, SyncClient
from secrets import token_bytes

vault = Vault()
code = "dt2." + b64(token_bytes(32)) + "." + b64(token_bytes(32))
address = "https://example.test/no-requests"
vault.save_link(link_path(), address, code)
assert link_path().read_bytes() == b""
assert Vault().restore_link(link_path())._token == SyncClient(address, code)._token
vault.forget_link(link_path())
assert not link_path().exists()
history.path.unlink()
vault.remove(HISTORY)
assert vault.get(HISTORY) is None
print("Linux: private Secret Service opt-in connection restore and forget passed")
