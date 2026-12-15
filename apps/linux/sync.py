"""Device enrollment v2, immutable ciphertext v1. No desktop or file IO."""
import base64
import hashlib
from http.client import HTTPSConnection
from io import BytesIO
import json
import ipaddress
from dataclasses import dataclass, field
import re
import secrets
from urllib.parse import urlsplit
from uuid import uuid4

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from PIL import Image

MAX_PAYLOAD = 5 * 1024 * 1024
MAX_BLOB = MAX_PAYLOAD + 29
MAX_ITEMS = 50
MAX_BYTES = 25 * 1024 * 1024
MAX_AGE_MS = 7 * 86400 * 1000
MAX_INDEX = 32 * 1024
MAX_PIXELS = 16_777_216
ID = re.compile(r"[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}")


def check_id(value: str) -> str:
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError("id")
    return value


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def segment(value: str) -> bytes:
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", value):
        raise ValueError("credential")
    raw = base64.urlsafe_b64decode(value + "=")
    if b64(raw) != value:
        raise ValueError("credential")
    return raw


def derive(prefix, key):
    return hashlib.sha256(prefix + key).digest()


def is_pairing_material(data):
    return (data.lstrip().startswith((b"ct1.", b"ct2.", b"dt2."))
            or bool(re.search(rb"(?:ct1|ct2|dt2)\.[A-Za-z0-9_-]{43}", data)))


def check_png(data: bytes) -> None:
    # Validate before exposing bytes to the OS decoder; bound decompressed pixels too.
    if (not data.startswith(b"\x89PNG\r\n\x1a\n")
            or not data.endswith(b"\0\0\0\0IEND\xaeB\x60\x82")):
        raise ValueError("png")
    with Image.open(BytesIO(data), formats=["PNG"]) as image:
        if image.width * image.height > MAX_PIXELS or max(image.size) > 16384:
            raise ValueError("pixels")
        if getattr(image, "is_animated", False) or "loop" in image.info:
            raise ValueError("animated")
        image.verify()
    with Image.open(BytesIO(data), formats=["PNG"]) as image:
        image.load()


def clean_png(data):
    """Drop EXIF, comments, text and private chunks from clipboard PNGs without transcoding."""
    if len(data) > MAX_PAYLOAD:
        raise ValueError("size")
    check_png(data)
    pos, output = 8, bytearray(data[:8])
    while pos + 12 <= len(data):
        end = pos + 12 + int.from_bytes(data[pos:pos + 4], "big")
        kind = data[pos + 4:pos + 8]
        if end > len(data):
            raise ValueError("png")
        if kind in (b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB"):
            output += data[pos:end]
        pos = end
        if kind == b"IEND":
            break
    if pos != len(data):
        raise ValueError("png")
    return bytes(output)


@dataclass(frozen=True)
class Clip:
    kind: int
    payload: bytes = field(repr=False)

    def __post_init__(self):
        if not isinstance(self.payload, bytes) or not 1 <= len(self.payload) <= MAX_PAYLOAD:
            raise ValueError("size")
        if self.kind == 1:
            if "\x00" in self.payload.decode("utf-8"):
                raise ValueError("NUL")
        elif self.kind == 2:
            try:
                check_png(self.payload)
            except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
                raise ValueError("invalid PNG") from exc
        else:
            raise ValueError("kind")

    def pack(self):
        return bytes([self.kind]) + self.payload

    @classmethod
    def unpack(cls, data):
        if not data:
            raise ValueError("empty")
        return cls(data[0], data[1:])


@dataclass(frozen=True)
class Item:
    id: str
    created_at: int
    size: int

    def __post_init__(self):
        check_id(self.id)
        if type(self.created_at) is not int or not 0 < self.created_at <= 253402300799999:
            raise ValueError("timestamp")
        if type(self.size) is not int or not 30 <= self.size <= MAX_BLOB:
            raise ValueError("size")


def parse_items(data: bytes) -> list[Item]:
    if len(data) > MAX_INDEX:
        raise ValueError("index")
    rows = json.loads(data.decode("utf-8"))["items"]
    if not isinstance(rows, list) or len(rows) > MAX_ITEMS:
        raise ValueError("items")
    items = [Item(row["id"], row["createdAt"], row["size"]) for row in rows]
    if len({it.id for it in items}) != len(items) or sum(it.size for it in items) > MAX_BYTES:
        raise ValueError("quota or repeated id")
    return items


def endpoint(base: str):
    if (len(base) > 2048 or not base.isascii() or any(ord(c) < 33 or ord(c) == 127 for c in base)
            or any(c in base for c in "?#@\\")):
        raise ValueError("URL")
    if is_pairing_material(base.encode("ascii")):
        raise ValueError("credential in URL")
    parts = urlsplit(base)
    if parts.scheme != "https" or not parts.hostname or parts.port == 0:
        raise ValueError("HTTPS")
    if parts.netloc.endswith(":") or "%" in parts.netloc:
        raise ValueError("authority")
    if "[" in parts.netloc:
        ipaddress.IPv6Address(parts.hostname)
        if not re.fullmatch(r"\[[a-fA-F0-9:.]+\](?::[0-9]+)?", parts.netloc):
            raise ValueError("IPv6")
    else:
        host = parts.hostname.removesuffix(".")
        if len(host) > 253 or not all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in host.split(".")):
            raise ValueError("hostname")
    if (not re.fullmatch(r"[a-zA-Z0-9._~/-]*", parts.path)
            or any(s in (".", "..") for s in parts.path.split("/"))):
        raise ValueError("path")
    return parts.hostname, parts.port, parts.path.rstrip("/") + "/v1/clips"


class Enrollment:
    """One user-provided invitation. Keep the same device identity on PUT retries."""
    def __init__(self, base_url, invite):
        parts = invite.split(".")
        if len(parts) != 3 or parts[0] != "ct2":
            raise ValueError("invite")
        secret, proof = segment(parts[1]), segment(parts[2])
        if secrets.compare_digest(secret, proof):
            raise ValueError("independent room and invitation secrets required")
        self._bearer = b64(derive(b"clipturn/pair/v2:", proof))
        device = secrets.token_bytes(32)
        if secrets.compare_digest(device, proof):
            raise ValueError("independent invitation and device secrets required")
        self.credential = "dt2." + b64(secret) + "." + b64(device)
        self.client = SyncClient(base_url, self.credential)

    def activate(self):
        self.client._request("PUT", "", (201, 204), body=self.client.device_digest.encode("ascii"),
                             enrolling=self._bearer)
        return self.client


class SyncClient:
    def __init__(self, base_url: str, code: str):
        self.host, self.port, self.path = endpoint(base_url)
        self.address = base_url.rstrip("/")
        parts = code.split(".")
        if len(parts) == 3 and parts[0] == "dt2":
            secret, device_key = segment(parts[1]), segment(parts[2])
            if secrets.compare_digest(secret, device_key):
                raise ValueError("independent room and device secrets required")
        elif len(parts) == 2 and parts[0] == "ct1":
            # Compatibility for the fixed, pre-enrollment interoperability vectors only.
            secret = device_key = segment(parts[1])
        else:
            raise ValueError("credential")
        self._token = b64(derive(b"clipturn/auth/v1:", device_key))
        self.device_digest = hashlib.sha256(self._token.encode("ascii")).hexdigest()
        self._cipher = AESGCM(derive(b"clipturn/enc/v1:", secret))

    @staticmethod
    def _aad(clip_id):
        return b"clipturn/v1/" + check_id(clip_id).encode("ascii")

    def _seal(self, clip_id, clip):
        nonce = secrets.token_bytes(12)
        return nonce + self._cipher.encrypt(nonce, clip.pack(), self._aad(clip_id))

    def _open(self, item, data):
        if len(data) != item.size:
            raise ValueError("size")
        return Clip.unpack(self._cipher.decrypt(data[:12], data[12:], self._aad(item.id)))

    def _request(self, method, suffix, allowed, limit=0, body=None, enrolling=None):
        headers = {"Authorization": "Bearer " + (enrolling or self._token)}
        path = self.path.removesuffix("/clips") + "/device" if enrolling else self.path + suffix
        if body is not None:
            headers["Content-Type"] = "application/octet-stream"
        # Standard certificate/host checks; http.client never follows redirects.
        conn = HTTPSConnection(self.host, self.port, timeout=12)
        try:
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            if response.status not in allowed:
                raise ConnectionError("relay", response.status)
            if not limit:
                return None
            expected = "application/octet-stream" if suffix else "application/json"
            if response.headers.get_content_type() != expected or response.getheader("Content-Encoding"):
                raise ValueError("type")
            data = response.read(limit + 1)
            if len(data) > limit:
                raise ValueError("size")
            return data
        finally:
            conn.close()

    def list_items(self):
        return parse_items(self._request("GET", "", (200,), MAX_INDEX))

    def get(self, item: Item) -> Clip:
        data = self._request("GET", "/" + check_id(item.id), (200,), item.size)
        return self._open(item, data)

    def prepare(self, clip: Clip):
        if clip.kind == 1 and is_pairing_material(clip.payload):
            raise ValueError("pairing material")
        clip_id = str(uuid4())
        return clip_id, self._seal(clip_id, clip)

    def send(self, prepared):
        clip_id, sealed = prepared
        self._request("PUT", "/" + check_id(clip_id), (201, 204), body=sealed)
        return clip_id

    def put(self, clip: Clip) -> str:
        return self.send(self.prepare(clip))

    def delete(self, clip_id):
        self._request("DELETE", "/" + check_id(clip_id), (204,))
