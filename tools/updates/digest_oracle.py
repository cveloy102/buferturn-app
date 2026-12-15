"""Network-free reference oracle for the explicit github-digest build profile."""
from dataclasses import dataclass
import hashlib
import hmac
import json
import re

from contract import MAX_BYTES, MAX_INT, REPO, Rejected, asset_name, check, eligible, version_info
from oracle import LIST, MAX_ASSETS, MAX_JSON, api_request, asset_request, numeric_id, unique_object

NATIVE_PLATFORMS = frozenset(("android", "windows", "linux"))
DIGEST = re.compile(r"sha256:([a-f0-9]{64})", re.ASCII)

@dataclass(frozen=True)
class DigestPolicy:
    platform: str
    version: str
    build: int
    channel: str
    repo: str = REPO
    mode: str = "off"

@dataclass(frozen=True)
class DigestOffer:
    release_id: int
    tag: str
    channel: str
    asset_id: int
    name: str
    size: int
    sha256: str

def verify_native_version(offer, policy, *, actual_version, actual_build):
    """Reference check for version/build obtained from real native metadata."""
    check(offer.tag == "v" + actual_version and
          eligible(policy.version, actual_version, policy.build, actual_build), "native-version")

def discover(policy, send):
    if policy.mode == "off":
        return None
    check(policy.mode == "github-digest" and policy.repo == REPO and policy.platform in NATIVE_PLATFORMS,
          "digest-profile-or-source")
    check(type(policy.build) is int and 0 < policy.build <= MAX_INT and
          version_info(policy.version)[0] == policy.channel, "invalid-running-identity")
    try:
        releases = json.loads(api_request(send, LIST, cap=MAX_JSON).decode("utf-8"),
                              object_pairs_hook=unique_object)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise Rejected("malformed-index") from None
    check(isinstance(releases, list) and len(releases) <= 30, "unexpected-release-page")
    candidates = []
    for r in releases:
        check(isinstance(r, dict), "malformed-release")
        tag = r.get("tag_name")
        if not isinstance(tag, str) or not tag.startswith("v") or r.get("draft") is True:
            continue
        try:
            channel, _, rank = version_info(tag[1:])
        except Rejected:
            continue
        if not eligible(policy.version, tag[1:], policy.build, MAX_INT):
            continue
        candidates.append((rank, tag, channel, r))
    if not candidates:
        return None
    greatest = max(x[0] for x in candidates)
    newest = [x for x in candidates if x[0] == greatest]
    check(len(newest) == 1, "ambiguous-newest-release")
    _, tag, channel, release = newest[0]
    check(release.get("draft") is False and release.get("prerelease") is (channel != "stable"),
          "invalid-newest-release")
    release_id = numeric_id(release)
    rows = release.get("assets")
    check(isinstance(rows, list) and len(rows) <= MAX_ASSETS and
          all(isinstance(row, dict) for row in rows), "invalid-newest-assets")
    name = asset_name(policy.platform, tag[1:])
    matches = [row for row in rows if row.get("name") == name]
    check(len(matches) == 1, "missing-or-ambiguous-newest-asset")
    row = matches[0]
    asset_id = numeric_id(row)
    digest = row.get("digest")
    size = row.get("size")
    check(sum(type(other.get("id")) is int and other["id"] == asset_id for other in rows) == 1
          and row.get("state") == "uploaded" and type(size) is int and
          0 < size <= MAX_BYTES, "invalid-newest-identity-or-size")
    matched = DIGEST.fullmatch(digest) if isinstance(digest, str) else None
    check(matched is not None, "missing-or-invalid-github-digest")
    return DigestOffer(release_id, tag, channel, asset_id, name, size, matched[1])

def verify_bytes(offer, content):
    check(type(content) is bytes and len(content) == offer.size and
          hmac.compare_digest(hashlib.sha256(content).hexdigest(), offer.sha256), "digest-content-mismatch")

def download_fixture(offer, policy, send):
    """In-memory test transport only; a native client uses protected staging and rehashes again."""
    check(offer is not None and discover(policy, send) == offer, "changed-offer")
    bits = asset_request(send, offer.asset_id, offer.size)
    verify_bytes(offer, bits)
    return bits
