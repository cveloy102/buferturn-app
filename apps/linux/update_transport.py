"""Anonymous, bounded GitHub release transport. No credentials, cookies or proxies."""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import hmac
import http.client
import json
import re
import ssl
from urllib.parse import urlsplit

from update_meta import (MANIFEST_NAME, MAX_MANIFEST, MAX_PAYLOAD, SUPPORTED_REPO, Metadata, UpdateError,
                         Version, expected_asset, version)

API = "api.github.com"
CDN = "release-assets.githubusercontent.com"
MAX_INDEX = 2 * 1024 * 1024
MAX_RELEASES = 30
MAX_ASSETS = 256
# These routes are constructed from our repository pin and GitHub's numeric asset IDs.
ASSET_ID = re.compile(r"[1-9][0-9]{0,18}", re.ASCII)


def check_cancelled(cancelled):
    if cancelled():
        raise UpdateError("cancelled")


def redirect_target(value):
    if (not isinstance(value, str) or not 1 <= len(value) <= 8192
            or any(not 33 <= ord(ch) <= 126 for ch in value) or "\\" in value or "#" in value):
        raise UpdateError("unexpected-destination")
    try:
        split = urlsplit(value)
    except ValueError:
        raise UpdateError("unexpected-destination") from None
    if split.scheme != "https" or split.netloc != CDN or not split.path or split.path.startswith("//"):
        raise UpdateError("unexpected-destination")
    return split.path + ("?" + split.query if split.query else "")


def public_connection(host):
    # Use Debian's system roots, not caller-provided proxies, trust stores or keylogs.
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_verify_locations(cafile="/etc/ssl/certs/ca-certificates.crt")
    return http.client.HTTPSConnection(host, timeout=12, context=ctx)


class GitHub:
    """Network policy is enforced here even if a JSON asset tries to supply a URL."""

    def __init__(self, policy, connection_factory=None):
        if policy.repo != SUPPORTED_REPO:
            raise UpdateError("metadata")
        self.base = "/repos/" + policy.repo + "/releases"
        self.connection_factory = connection_factory or public_connection

    def asset_path(self, asset_id):
        if type(asset_id) is not int or not 1 <= asset_id <= 2**63 - 1 or not ASSET_ID.fullmatch(str(asset_id)):
            raise UpdateError("metadata")
        return f"{self.base}/assets/{asset_id}"

    @contextmanager
    def _response(self, path, *, binary=False, cancelled=lambda: False):
        check_cancelled(cancelled)
        host = API
        for hop in range(2):
            headers = {"User-Agent": "BuferTURN-Linux-Update/1",
                       "Accept": "application/octet-stream" if binary else "application/vnd.github+json",
                       "Accept-Encoding": "identity"}
            if host == API:
                headers["X-GitHub-Api-Version"] = "2026-03-10"
            try:
                connection = self.connection_factory(host)
            except OSError:
                raise UpdateError("offline") from None
            try:
                connection.request("GET", path, headers=headers)
                response = connection.getresponse()
                if response.status in (301, 302, 303, 307, 308):
                    if response.status != 302 or not binary or hop:
                        raise UpdateError("unexpected-destination")
                    links = [v for k, v in response.getheaders() if k.lower() == "location"]
                    if len(links) != 1:
                        raise UpdateError("unexpected-destination")
                    path, host = redirect_target(links[0]), CDN
                    check_cancelled(cancelled)
                    continue
                if response.status != 200:
                    raise UpdateError("offline")
                if response.getheader("Content-Encoding", "identity").lower() != "identity":
                    raise UpdateError("metadata")
                yield response
                return
            except (OSError, http.client.HTTPException):
                raise UpdateError("offline") from None
            finally:
                connection.close()
        raise UpdateError("unexpected-destination")

    @staticmethod
    def _length(response, limit, exact=None):
        raw_values = [v for k, v in response.getheaders() if k.lower() == "content-length"]
        if not raw_values:
            return
        if len(raw_values) != 1 or not re.fullmatch(r"[0-9]{1,10}", raw_values[0]):
            raise UpdateError("metadata")
        length = int(raw_values[0])
        if length > limit or exact is not None and length != exact:
            raise UpdateError("package")

    def index(self, cancelled):
        with self._response(self.base + "?per_page=30", cancelled=cancelled) as response:
            self._length(response, MAX_INDEX)
            data = response.read(MAX_INDEX + 1)
        check_cancelled(cancelled)
        if len(data) > MAX_INDEX:
            raise UpdateError("metadata")
        return data

    def manifest(self, asset_id, cancelled):
        with self._response(self.asset_path(asset_id), binary=True, cancelled=cancelled) as response:
            self._length(response, MAX_MANIFEST)
            data = response.read(MAX_MANIFEST + 1)
        check_cancelled(cancelled)
        if len(data) > MAX_MANIFEST:
            raise UpdateError("metadata")
        return data

    @contextmanager
    def payload(self, asset_id, size, cancelled):
        if type(size) is not int or not 1 <= size <= MAX_PAYLOAD:
            raise UpdateError("package")
        with self._response(self.asset_path(asset_id), binary=True, cancelled=cancelled) as response:
            self._length(response, MAX_PAYLOAD, exact=size)
            yield response


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


@dataclass(frozen=True)
class Offer:
    meta: Metadata
    manifest: bytes
    asset_id: int


@dataclass(frozen=True)
class DigestMetadata:
    ver: Version
    asset: str
    size: int
    sha256: str


@dataclass(frozen=True)
class DigestOffer:
    meta: DigestMetadata
    release_id: int
    asset_id: int


def _int_id(value):
    return type(value) is int and 1 <= value <= 2**63 - 1


def _asset(entry, maximum):
    if (not _int_id(entry.get("id"))
            or entry.get("state") != "uploaded" or type(entry.get("size")) is not int
            or not 1 <= entry["size"] <= maximum):
        raise UpdateError("metadata")
    digest = entry.get("digest")
    if digest is not None and (not isinstance(digest, str)
                               or not re.fullmatch(r"sha256:[a-f0-9]{64}", digest)):
        raise UpdateError("metadata")
    return entry["id"], entry["size"], digest[7:] if digest is not None else None


def _listing(transport, cancelled):
    try:
        listing = json.loads(transport.index(cancelled).decode("utf-8"), object_pairs_hook=_unique_pairs)
    except (ValueError, RecursionError):
        raise UpdateError("metadata") from None
    if not isinstance(listing, list) or len(listing) > MAX_RELEASES:
        raise UpdateError("metadata")
    return listing


def _compatible_rows(policy, listing, cancelled):
    for row in listing:
        check_cancelled(cancelled)
        if not isinstance(row, dict) or row.get("draft") is not False:
            continue
        tag = row.get("tag_name")
        if not isinstance(tag, str) or not tag.startswith("v"):
            continue
        try:
            offered = version(tag[1:])
        except UpdateError:
            continue
        if policy.may_offer(offered):
            yield row, tag, offered


def find_digest_offer(policy, transport, cancelled):
    # Pick the newest compatible release first; missing Linux files never trigger fallback.
    candidates = list(_compatible_rows(policy, _listing(transport, cancelled), cancelled))
    if not candidates:
        return None
    row, tag, offered = max(candidates, key=lambda item: item[2].precedence)
    release_id = row.get("id")
    assets = row.get("assets")
    if (not _int_id(release_id) or sum(other.get("id") == release_id for other, _, _ in candidates) != 1
            or sum(t == tag for _, t, _ in candidates) != 1
            or row.get("prerelease") is not (offered.stage != "stable")
            or not isinstance(assets, list) or len(assets) > MAX_ASSETS):
        raise UpdateError("metadata")
    name = expected_asset(offered)
    matches = [asset for asset in assets if isinstance(asset, dict) and asset.get("name") == name]
    if len(matches) != 1:
        raise UpdateError("metadata")
    asset_id, size, digest = _asset(matches[0], MAX_PAYLOAD)
    if digest is None or sum(isinstance(a, dict) and a.get("id") == asset_id for a in assets) != 1:
        raise UpdateError("metadata")
    return DigestOffer(DigestMetadata(offered, name, size, digest), release_id, asset_id)


def find_offer(policy, transport, cancelled=lambda: False):
    if policy.mode == "github-digest":
        return find_digest_offer(policy, transport, cancelled)
    if policy.mode != "github-public":
        raise UpdateError("metadata")
    candidates, tag_counts = [], {}
    for row, tag, offered in _compatible_rows(policy, _listing(transport, cancelled), cancelled):
        tag_counts[tag] = tag_counts.get(tag, 0) + 1
        assets = row.get("assets")
        if not isinstance(assets, list) or len(assets) > MAX_ASSETS:
            raise UpdateError("metadata")
        own = {MANIFEST_NAME: [], expected_asset(offered): []}
        for asset in assets:
            if isinstance(asset, dict):
                name = asset.get("name")
                if isinstance(name, str) and name in own:
                    own[name].append(asset)
        proof, package = own.values()
        if proof or package:
            candidates.append((offered, tag, row.get("prerelease"), proof, package))
    if not candidates:
        return None

    # An incomplete, ambiguous or corrupt newest Linux release never silently falls back.
    offered, tag, prerelease, proof, package = max(candidates, key=lambda item: item[0].precedence)
    if (tag_counts[tag] != 1 or prerelease is not (offered.stage != "stable")
            or len(proof) != 1 or len(package) != 1):
        raise UpdateError("metadata")
    proof_id, proof_size, proof_digest = _asset(proof[0], MAX_MANIFEST)
    package_id, package_size, package_digest = _asset(package[0], MAX_PAYLOAD)
    if proof_id == package_id:
        raise UpdateError("metadata")
    signed = transport.manifest(proof_id, cancelled)
    if len(signed) != proof_size or (proof_digest is not None and not hmac.compare_digest(
            hashlib.sha256(signed).hexdigest(), proof_digest)):
        raise UpdateError("metadata")
    verified = policy.verify(signed)
    if (verified.ver != offered or verified.size != package_size or package_digest is not None
            and not hmac.compare_digest(verified.sha256, package_digest)):
        raise UpdateError("metadata")
    return Offer(verified, signed, package_id)
