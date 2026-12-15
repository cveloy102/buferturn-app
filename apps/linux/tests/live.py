"""Run only from the isolated server.tests.loopback harness."""
import base64
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

app = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(app))
from sync import Clip, Enrollment, SyncClient

url = os.environ["BUFERTEST_URL"]
if urlsplit(url).hostname not in ("127.0.0.1", "localhost", "::1"):
    raise SystemExit("Loopback fixture only")
if not Path(os.environ["SSL_CERT_FILE"]).is_file():
    raise SystemExit("Missing test CA")

sender = SyncClient(url, os.environ["BUFERTEST_CODE"])
if invite := os.getenv("BUFERTEST_INVITE"):
    enrollment = Enrollment(url, invite)
    receiver = enrollment.activate()
    assert receiver.device_digest != sender.device_digest
    assert enrollment.activate().device_digest == receiver.device_digest
    try:
        Enrollment(url, invite).activate()
    except ConnectionError as exc:
        assert exc.args == ("relay", 401)
    else:
        raise RuntimeError("The invitation was accepted twice with different devices")
    print("Linux: one-time enrollment, same-device retry and second-device denial passed")
else:
    receiver = SyncClient(url, os.environ["BUFERTEST_CODE"])
fixture = json.loads((app.parents[1] / "protocol/vectors.json").read_text())
for row in fixture["items"]:
    clip = Clip(row["kind"], base64.b64decode(row["payloadBase64"]))
    clip_id = sender.put(clip)
    try:
        item = next(it for it in receiver.list_items() if it.id == clip_id)
        if receiver.get(item) != clip:
            raise SystemExit("Payload mismatch")
    finally:
        receiver.delete(clip_id)
    if any(it.id == clip_id for it in sender.list_items()):
        raise SystemExit("Delete failed")
print("Linux: text + PNG over loopback TLS (PUT, list, GET, DELETE) passed")
