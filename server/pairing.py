"""Offline provisioning. Raw room, invitation and device secrets never go to the server."""
from dataclasses import dataclass, field
import base64
import hashlib
import re
import secrets


def url64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def auth_digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def digest_arg(value: str) -> str:
    if re.fullmatch(r"[a-f0-9]{64}", value) is None:
        raise ValueError("Expected lowercase digest (64 hex characters)")
    return value


def split_code(code: str, prefix="ct2") -> tuple[bytes, bytes]:
    if not re.fullmatch(rf"{re.escape(prefix)}\.[a-zA-Z0-9_-]{{43}}\.[a-zA-Z0-9_-]{{43}}", code):
        raise ValueError("Invalid code")
    left, right = code.split(".")[1:]
    parts = [base64.urlsafe_b64decode(s + "=") for s in (left, right)]
    if not all(len(b) == 32 and url64(b) == s for b, s in zip(parts, (left, right))):
        raise ValueError("Non-canonical code")
    if parts[0] == parts[1]:
        raise ValueError("Independent secrets required")
    return parts[0], parts[1]


def invite_token(code: str) -> str:
    return url64(hashlib.sha256(b"clipturn/pair/v2:" + split_code(code)[1]).digest())


def pair_token(device: str) -> str:
    return url64(hashlib.sha256(b"clipturn/auth/v1:" + split_code(device, "dt2")[1]).digest())


def space_id(key_seed: bytes) -> str:
    if len(key_seed) != 32:
        raise ValueError("Room seed must be 32 bytes")
    return hashlib.sha256(b"clipturn/space/v2:" + key_seed).hexdigest()


@dataclass(frozen=True)
class Bundle:
    space: str
    invitations: tuple[str, ...]
    codes: tuple[str, ...] = field(repr=False)


def issue(count: int, *, previous_code=None) -> Bundle:
    """Trusted offline use only. A host admin must separately authorize the digests."""
    if not 1 <= count <= 32:
        raise ValueError("Choose 1 to 32 invitations")
    seed = split_code(previous_code)[0] if previous_code is not None else secrets.token_bytes(32)
    codes = tuple("ct2." + url64(seed) + "." + url64(secrets.token_bytes(32)) for _ in range(count))
    invitations = tuple(auth_digest(invite_token(code)) for code in codes)
    return Bundle(space_id(seed), invitations, codes)


# Known public secrets are never accepted as deployment credentials.
PUBLIC_TEST_SPACE = space_id(bytes(range(32)))
PUBLIC_TEST_DIGEST = auth_digest(url64(hashlib.sha256(b"clipturn/auth/v1:" + bytes(range(32))).digest()))
PUBLIC_TEST_INVITE = auth_digest(url64(hashlib.sha256(b"clipturn/pair/v2:" + bytes(range(32, 64))).digest()))
PUBLIC_TEST_DEVICE = auth_digest(url64(hashlib.sha256(b"clipturn/auth/v1:" + bytes(range(64, 96))).digest()))
BLOCKED = {PUBLIC_TEST_SPACE, PUBLIC_TEST_DIGEST, PUBLIC_TEST_INVITE, PUBLIC_TEST_DEVICE, "0" * 64}
