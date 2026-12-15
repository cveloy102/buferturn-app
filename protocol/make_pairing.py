"""Public pairing-v2 vectors. They must never be accepted as provisioned credentials."""
import hashlib
import json
from pathlib import Path
from base64 import urlsafe_b64encode


def vectors():
    e = bytes(range(32))
    i = bytes(range(32, 64))
    d = bytes(range(64, 96))

    def url(data):
        return urlsafe_b64encode(data).rstrip(b"=").decode()

    def sha(data):
        return hashlib.sha256(data).digest()

    invite = url(sha(b"clipturn/pair/v2:" + i))
    device = url(sha(b"clipturn/auth/v1:" + d))
    return {
        "spaceSeedHex": e.hex(),
        "invitationSeedHex": i.hex(),
        "deviceSeedHex": d.hex(),
        "invitationCode": "ct2." + url(e) + "." + url(i),
        "invitationBearer": invite,
        "invitationDigestHex": sha(invite.encode()).hex(),
        "spaceIdHex": sha(b"clipturn/space/v2:" + e).hex(),
        "deviceCode": "dt2." + url(e) + "." + url(d),
        "deviceBearer": device,
        "deviceDigestHex": sha(device.encode()).hex(),
        "encryptionKeyHex": sha(b"clipturn/enc/v1:" + e).hex(),
    }


if __name__ == "__main__":
    Path(__file__).with_name("pairing-v2.json").write_text(
        json.dumps(vectors(), indent=2) + "\n", encoding="utf-8")
