"""BuferTURN update v1: offline release tooling and independent test oracle.

No network, no device credentials, no private key storage. The production signer
is intentionally external. This module is not installed with any client.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
from dataclasses import dataclass
from pathlib import Path
import re
from typing import BinaryIO

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

REPO = "cveloy102/buferturn-app"
MAX_BYTES = 536870912
MAX_SIGNED = 4096
MAX_INT = 2147483647
TARGETS = {
    "android": ("universal", "android.apk"),
    "linux": ("all", "linux-all.deb"),
    "windows": ("x64", "windows-x64-setup.exe"),
    # Reserved only. No native macOS implementation in this change.
    "macos": ("universal", "macos-universal.zip"),
}
CORE = r"(?:0|[1-9][0-9]{0,9})"
POS = r"(?:[1-9][0-9]{0,9})"
VERSION = re.compile(
    rf"({CORE})\.({CORE})\.({CORE})"
    rf"(?:-(rc\.{POS}|(?:rc\.{POS}-)?feed\.qa\.{POS}|qa\.{POS}))?"
)
FIELDS = ("repo", "channel", "version", "platform", "arch", "build", "asset", "size", "sha256", "signature")


class Rejected(ValueError):
    """Reason codes are safe to log. Never include remote text, URLs or secrets."""


def check(ok, reason: str) -> None:
    if not ok:
        raise Rejected(reason)


def number(value: str, limit: int = MAX_INT) -> int:
    check(isinstance(value, str) and re.fullmatch(POS, value), "invalid-number")
    n = int(value)
    check(n <= limit, "integer-out-of-bounds")
    return n


def version_info(version: str) -> tuple[str, str, tuple]:
    """Restricted SemVer 2; reject unsupported metadata rather than guessing."""
    match = VERSION.fullmatch(version) if isinstance(version, str) else None
    check(match is not None, "invalid-version")
    core = tuple(int(n) for n in match.groups()[:3])
    suffix = match[4]
    check(all(n <= MAX_INT for n in core), "version-overflow")
    if suffix is None:
        return "stable", "stable", (*core, 1, ())
    check(all(int(n) <= MAX_INT for n in re.findall("[0-9]+", suffix)), "version-overflow")
    family = ("rc" if "-feed" not in suffix and suffix.startswith("rc.") else
              "rc-feed.qa" if "-feed" in suffix else "feed.qa" if suffix.startswith("feed.") else "qa")
    channel = "rc" if family == "rc" else "qa"
    # Within each allowed release family SemVer precedence is numeric on the
    # final counter. The unusual rc.N-feed token is non-numeric per SemVer.
    parts = tuple((0, int(p)) if p.isdigit() else (1, p) for p in suffix.split("."))
    return channel, family, (*core, 0, parts)


def eligible(installed: str, offered: str, old_build: int, new_build: int) -> bool:
    current, old_family, old_key = version_info(installed)
    target, family, new_key = version_info(offered)
    check(all(type(n) is int and 0 < n <= MAX_INT for n in (old_build, new_build)), "invalid-build")
    compatible = (current == target and family == old_family) or (current == "rc" and target == "stable")
    # The legacy Android QA marker embeds the RC number in a text token.
    # Do not silently jump trains if that embedded marker changes.
    if current == target == "qa" and family == old_family == "rc-feed.qa":
        compatible = installed.split("-", 1)[1].split("-feed.")[0] == offered.split("-", 1)[1].split("-feed.")[0]
    return compatible and new_key > old_key and new_build > old_build


def manifest_name(platform: str) -> str:
    check(platform in TARGETS, "unsupported-platform")
    return f"BuferTURN-update-v1-{platform}-{TARGETS[platform][0]}.txt"


def asset_name(platform: str, version: str) -> str:
    version_info(version)
    check(platform in TARGETS, "unsupported-platform")
    return f"BuferTURN-{version}-{TARGETS[platform][1]}"


@dataclass(frozen=True)
class Record:
    platform: str
    version: str
    build: int
    size: int
    digest: str

    @property
    def channel(self) -> str:
        return version_info(self.version)[0]

    @property
    def tag(self) -> str:
        return "v" + self.version

    @property
    def asset(self) -> str:
        return asset_name(self.platform, self.version)

    def unsigned(self) -> bytes:
        check(self.platform in TARGETS, "unsupported-platform")
        check(type(self.build) is int and 1 <= self.build <= MAX_INT, "invalid-build")
        check(type(self.size) is int and 1 <= self.size <= MAX_BYTES, "invalid-size")
        check(isinstance(self.digest, str) and re.fullmatch(r"[a-f0-9]{64}", self.digest), "invalid-digest")
        return (f"buferturn-update-v1\nrepo={REPO}\nchannel={self.channel}\nversion={self.version}\n"
                f"platform={self.platform}\narch={TARGETS[self.platform][0]}\nbuild={self.build}\n"
                f"asset={self.asset}\nsize={self.size}\nsha256={self.digest}\n").encode("ascii")


def canonical_b64(value: str) -> bytes:
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, TypeError):
        raise Rejected("invalid-base64") from None
    check(base64.b64encode(raw).decode("ascii") == value, "noncanonical-base64")
    return raw


def spki(key: rsa.RSAPublicKey) -> str:
    wire = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(wire).decode("ascii")


def public_key(encoded: str) -> rsa.RSAPublicKey:
    check(isinstance(encoded, str) and 0 < len(encoded) <= 1024, "unconfigured-key")
    try:
        key = serialization.load_der_public_key(canonical_b64(encoded))
    except (ValueError, TypeError, UnsupportedAlgorithm):
        raise Rejected("invalid-key") from None
    check(isinstance(key, rsa.RSAPublicKey) and key.key_size == 3072 and key.public_numbers().e == 65537
          and spki(key) == encoded, "unsupported-key")
    return key


def verify(wire: bytes, trusted_spki: str, platform: str, tag: str) -> Record:
    check(type(wire) is bytes and 0 < len(wire) <= MAX_SIGNED and wire.endswith(b"\n"), "invalid-wire-size")
    check(all(32 <= c <= 126 or c == 10 for c in wire), "non-ascii-or-controls")
    header, *lines = wire[:-1].decode("ascii").split("\n")
    check(header == "buferturn-update-v1" and len(lines) == len(FIELDS), "invalid-layout")
    check(all(line.startswith(name + "=") for name, line in zip(FIELDS, lines)), "wrong-field-order")
    data = dict(line.split("=", 1) for line in lines)
    check(platform == data["platform"] and platform in TARGETS, "wrong-platform")
    record = Record(platform, data["version"], number(data["build"]), number(data["size"], MAX_BYTES), data["sha256"])
    check(record.tag == tag, "wrong-tag")
    unsigned = record.unsigned()
    check(wire == unsigned + b"signature=" + data["signature"].encode() + b"\n", "noncanonical-record")
    sig = canonical_b64(data["signature"])
    check(len(sig) == 384, "invalid-signature-length")
    try:
        public_key(trusted_spki).verify(sig, unsigned, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature:
        raise Rejected("incorrect-signature") from None
    return record


def fingerprint(stream: BinaryIO, limit: int = MAX_BYTES) -> tuple[int, str]:
    check(0 < limit <= MAX_BYTES, "bad-limit")
    digest = hashlib.sha256()
    size = 0
    while part := stream.read(min(limit + 1 - size, 65536)):
        size += len(part)
        check(size <= limit, "file-too-large")
        digest.update(part)
    check(size > 0, "empty-file")
    return size, digest.hexdigest()


def verify_payload(stream: BinaryIO, record: Record) -> None:
    size, digest = fingerprint(stream, record.size)
    check(size == record.size and hmac.compare_digest(digest, record.digest), "content-mismatch")


def seal(record: Record, signature: bytes, trusted_spki: str) -> bytes:
    check(len(signature) == 384, "invalid-signature-length")
    signed = record.unsigned() + b"signature=" + base64.b64encode(signature) + b"\n"
    check(verify(signed, trusted_spki, record.platform, record.tag) == record, "roundtrip-failed")
    return signed


def from_path(path: Path, platform: str, version: str, build: int) -> Record:
    check(path.name == asset_name(platform, version) and not path.is_symlink() and path.is_file(), "wrong-file")
    with path.open("rb") as stream:
        return Record(platform, version, build, *fingerprint(stream))
