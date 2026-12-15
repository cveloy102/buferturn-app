"""Read-only Android transport fixture, run inside the RC.1 loopback relay."""
import base64
import json
import os
from pathlib import Path
import subprocess as sp
import sys
from urllib.parse import urlsplit

app = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(app))
from feed import Snapshot, download
from history import now_ms
from sync import Clip, Enrollment, SyncClient

url = os.environ["BUFERTEST_URL"]
if urlsplit(url).hostname not in ("127.0.0.1", "localhost", "::1"):
    raise SystemExit("Local HTTPS fixture only")
if not Path(os.environ["SSL_CERT_FILE"]).is_file():
    raise SystemExit("Missing isolated CA")
linux = SyncClient(url, os.environ["BUFERTEST_CODE"])
peer = Enrollment(url, os.environ["BUFERTEST_INVITE"])
peer.activate()
assert linux.device_digest != peer.client.device_digest
vectors = json.loads(Path("protocol/vectors.json").read_text())
expected = {Clip(v["kind"], base64.b64decode(v["payloadBase64"])) for v in vectors["items"]}
assert len(expected) == 2 and not linux.list_items()
outgoing = {linux.put(clip) for clip in expected}
env = dict(os.environ, BUFERTEST_BRIDGE="1", BUFERTEST_CODE=peer.credential)
env.pop("BUFERTEST_INVITE")
sp.run(["bash", "apps/android/tests/run.sh"], env=env, check=True, timeout=60)
snapshot = download(linux, Snapshot(), lambda: False, now_ms())
incoming = [e for e in snapshot.entries if e.item.id not in outgoing]
assert len(incoming) == 2 and {e.clip for e in incoming} == expected
assert len(snapshot.entries) == 4 and len(snapshot.rows) == 2
assert any(e.thumbnail for e in incoming)
for entry in snapshot.entries:
    linux.delete(entry.item.id)
assert not linux.list_items()
print("Linux: independent Android JVM and Linux devices exchanged identical text + PNG in both directions")
