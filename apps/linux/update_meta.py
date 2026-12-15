"""BuferTURN's shared, signed update format. Pure parsing: no I/O."""
import base64
from dataclasses import dataclass
import re

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

MAX_MANIFEST = 4096
MAX_PAYLOAD = 536870912
MAX_INTEGER = 2147483647
MANIFEST_NAME = "BuferTURN-update-v1-linux-all.txt"
PLATFORM = "linux"
ARCH = "all"
PACKAGE = "buferturn"
CHANNELS = frozenset(("qa", "rc", "stable"))
SUPPORTED_REPO = "cveloy102/buferturn-app"

NUM = r"(?:0|[1-9][0-9]{0,9})"
POS = r"[1-9][0-9]{0,9}"
VERSION = re.compile(rf"({NUM})\.({NUM})\.({NUM})(?:-(feed\.qa|rc)\.({POS}))?", re.ASCII)


class UpdateError(Exception):
    """Only these fixed categories reach UI, never response bodies or paths."""


def positive(text, limit):
    if not isinstance(text, str) or not re.fullmatch(POS, text) or int(text) > limit:
        raise UpdateError("metadata")
    return int(text)


@dataclass(frozen=True)
class Version:
    original: str
    major: int
    minor: int
    patch: int
    stage: str
    number: int

    @property
    def core(self):
        return self.major, self.minor, self.patch

    @property
    def precedence(self):
        return self.core + ({"qa": 0, "rc": 1, "stable": 2}[self.stage], self.number)

    @property
    def debian(self):
        return self.original.replace("-", "~", 1)


def version(value):
    match = VERSION.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise UpdateError("metadata")
    maj, minor, patch, suffix, counter = match.groups()
    core = tuple(int(x) for x in (maj, minor, patch))
    if any(n > MAX_INTEGER for n in core):
        raise UpdateError("metadata")
    return Version(value, *core, {"feed.qa": "qa", "rc": "rc", None: "stable"}[suffix],
                   positive(counter, MAX_INTEGER) if counter is not None else 0)


def channel_version(channel, v):
    return channel == v.stage or channel == "rc" and v.stage == "stable"


def stage_permitted(current_channel, offered_channel, newer):
    permitted = {current_channel, "stable"} if current_channel == "rc" else {current_channel}
    return offered_channel in permitted and channel_version(offered_channel, newer)


def expected_asset(offered):
    return f"BuferTURN-{offered.original}-linux-all.deb"


def decode64(encoded):
    try:
        raw = base64.b64decode(encoded, validate=True)
        if base64.b64encode(raw).decode("ascii") != encoded:
            raise ValueError("noncanonical base64")
        return raw
    except (ValueError, TypeError):
        raise UpdateError("signature") from None


def load_key(encoded):
    if not isinstance(encoded, str) or not 1 <= len(encoded) <= 1024:
        raise UpdateError("signature")
    try:
        raw = decode64(encoded)
        key = serialization.load_der_public_key(raw)
        if (not isinstance(key, rsa.RSAPublicKey) or key.key_size != 3072
                or key.public_numbers().e != 65537):
            raise ValueError("wrong pinned key")
        canonical = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        if canonical != raw:
            raise ValueError("not a canonical SPKI pin")
        return key
    except (ValueError, TypeError, UpdateError, UnsupportedAlgorithm):
        raise UpdateError("signature") from None


@dataclass(frozen=True)
class Metadata:
    ver: Version
    channel: str
    build: int
    asset: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Policy:
    mode: str
    repo: str
    channel: str
    current: Version
    build: int
    key: rsa.RSAPublicKey | None

    @classmethod
    def configured(cls, mode, repo, channel, current, build, pin):
        if mode == "off":
            return None
        if mode not in ("github-public", "github-digest") or repo != SUPPORTED_REPO or channel not in CHANNELS:
            raise UpdateError("metadata")
        cur = version(current)
        if channel != cur.stage or type(build) is not int or not 1 <= build <= MAX_INTEGER:
            raise UpdateError("metadata")
        if mode == "github-digest":
            if pin != "":
                raise UpdateError("metadata")
            return cls(mode, repo, channel, cur, build, None)
        return cls(mode, repo, channel, cur, build, load_key(pin))

    def may_offer(self, release_version):
        return stage_permitted(self.channel, release_version.stage, release_version) and (
            release_version.precedence > self.current.precedence)

    def verify(self, message):
        if self.mode != "github-public" or self.key is None:
            raise UpdateError("signature")
        if type(message) is not bytes or not 1 <= len(message) <= MAX_MANIFEST:
            raise UpdateError("metadata")
        try:
            lines = message.decode("ascii").split("\n")
        except UnicodeDecodeError:
            raise UpdateError("metadata") from None
        if len(lines) != 12 or lines[-1] or lines[0] != "buferturn-update-v1" or any(
                any(ord(ch) < 33 or ord(ch) > 126 for ch in line) for line in lines[:-1]):
            raise UpdateError("metadata")
        order = ("repo", "channel", "version", "platform", "arch", "build", "asset", "size",
                 "sha256", "signature")
        data = {}
        for key, line in zip(order, lines[1:]):
            if not line.startswith(key + "=") or not line[len(key) + 1:]:
                raise UpdateError("metadata")
            data[key] = line[len(key) + 1:]
        raw_signature = decode64(data["signature"])
        if len(raw_signature) != 384:
            raise UpdateError("signature")
        signed = ("\n".join(lines[:10]) + "\n").encode("ascii")
        try:
            self.key.verify(raw_signature, signed, padding.PKCS1v15(), hashes.SHA256())
        except InvalidSignature:
            raise UpdateError("signature") from None
        offered = version(data["version"])
        update = Metadata(offered, data["channel"], positive(data["build"], MAX_INTEGER), data["asset"],
                          positive(data["size"], MAX_PAYLOAD), data["sha256"])
        if (data["repo"] != self.repo or data["platform"] != PLATFORM or data["arch"] != ARCH
                or update.asset != expected_asset(offered)
                or not re.fullmatch(r"[a-f0-9]{64}", update.sha256)
                or update.channel != offered.stage
                or not stage_permitted(self.channel, update.channel, offered)):
            raise UpdateError("metadata")
        if not self.may_offer(offered) or update.build <= self.build:
            raise UpdateError("not-newer")
        return update
