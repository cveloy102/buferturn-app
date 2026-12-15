"""Make disposable, inert interoperability vectors. Never accept this key as a distribution pin."""
import argparse
import hashlib
import io
import json
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from contract import REPO, Record, fingerprint, manifest_name, seal, spki, verify, verify_payload

CASES = (
    ("android", "1.0.0-rc.1-feed.qa.1", 9901, "1.0.0-rc.1-feed.qa.2", 9902),
    ("linux", "1.0.0-feed.qa.4", 4, "1.0.0-feed.qa.5", 5),
    ("windows", "1.0.0-feed.qa.4", 4, "1.0.0-feed.qa.5", 5),
)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def asset(ident, name, data):
    return {"id": ident, "state": "uploaded", "name": name, "size": len(data), "digest": "sha256:" + sha(data)}


def write_fixtures(directory: Path):
    # The only key is ephemeral, generated in RAM. Its private part never leaves this process.
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    pin = spki(key.public_key())
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "fixture-key.spki.b64").write_bytes(pin.encode("ascii") + b"\n")
    index = {"schema": "buferturn-update-v1", "fixtureOnly": True, "repo": REPO, "spkiBase64": pin, "vectors": []}
    for i, (platform, old, old_build, new, build) in enumerate(CASES):
        folder = directory / platform
        folder.mkdir()
        payload = f"BuferTURN fixture only: {platform} {new}. Inert text, NOT an installable package.\n".encode()
        record = Record(platform, new, build, *fingerprint(io.BytesIO(payload)))
        signature = key.sign(record.unsigned(), padding.PKCS1v15(), hashes.SHA256())
        encoded = seal(record, signature, pin)
        verify_payload(io.BytesIO(payload), verify(encoded, pin, platform, record.tag))
        ids = 1000 + i * 10
        listing = [{"id": ids, "tag_name": record.tag, "draft": False, "prerelease": record.channel != "stable",
                    "assets": [asset(ids + 1, manifest_name(platform), encoded), asset(ids + 2, record.asset, payload)]}]
        (folder / "manifest.txt").write_bytes(encoded)
        (folder / "payload.txt").write_bytes(payload)
        (folder / "releases.json").write_bytes((json.dumps(listing, indent=2) + "\n").encode())
        index["vectors"].append({"platform": platform, "installed": old, "installedBuild": old_build,
                                 "version": new, "build": build, "channel": record.channel,
                                 "manifestAsset": manifest_name(platform), "tag": record.tag, "asset": record.asset,
                                 "manifestSha256": sha(encoded), "sha256": sha(payload)})
    (directory / "index.json").write_bytes((json.dumps(index, indent=2) + "\n").encode())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    write_fixtures(parser.parse_args().destination)
