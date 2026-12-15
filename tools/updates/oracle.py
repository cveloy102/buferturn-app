"""Network-free source simulator for the updater contract; not a runtime library.

Only an injected test transport implements get(). No system browser, credentials,
real sockets, installer, clipboard, or user profile is accessed here.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

from contract import (MAX_BYTES, MAX_INT, MAX_SIGNED, REPO, Record, Rejected, asset_name,
                      check, eligible, manifest_name, public_key, verify, verify_payload, version_info)

API = f"https://api.github.com/repos/{REPO}/releases"
LIST = API + "?per_page=30"
CDN = "release-assets.githubusercontent.com"
USER_AGENT = "BuferTURN-Update-Contract"
MAX_JSON = 2 * 1024 * 1024
MAX_ASSETS = 256


@dataclass(frozen=True)
class Policy:
    platform: str
    version: str
    build: int
    channel: str
    pin: str
    repo: str = REPO
    mode: str = "off"


@dataclass(frozen=True)
class Offer:
    record: Record
    installer_id: int


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes
    location: str | None = None


def api_request(send, path: str, *, binary=False, cap=MAX_JSON):
    headers = {"Accept": "application/octet-stream" if binary else "application/vnd.github+json",
               "User-Agent": USER_AGENT, "X-GitHub-Api-Version": "2026-03-10"}
    response = send(path, headers)
    if response.status == 302 and binary:
        url = response.location
        check(isinstance(url, str) and len(url) <= 8192 and all(32 < ord(c) < 127 for c in url)
              and "\\" not in url and "#" not in url, "unsafe-redirect")
        try:
            parts = urlsplit(url)
        except ValueError:
            raise Rejected("unsafe-redirect") from None
        check(parts.scheme == "https" and parts.netloc.lower() == CDN and len(parts.path) > 1
              and parts.path.startswith("/") and not parts.path.startswith("//"),
              "unsafe-redirect")
        # No auth, cookies, original host or referrer forwarded to the download origin.
        response = send(url, {"User-Agent": USER_AGENT, "Accept": "application/octet-stream"})
    check(response.status == 200 and not response.location, "unexpected-http-status")
    check(type(response.body) is bytes and 0 < len(response.body) <= cap, "unexpected-response-size")
    return response.body


def unique_object(fields):
    result = {}
    for key, value in fields:
        check(key not in result, "duplicate-json-key")
        result[key] = value
    return result


def numeric_id(metadata) -> int:
    result = metadata.get("id")
    check(type(result) is int and 0 < result <= 2**63 - 1, "bad-asset-id")
    return result


def asset(assets, name: str, maximum: int):
    matching = [a for a in assets if isinstance(a, dict) and a.get("name") == name]
    check(len(matching) == 1, "missing-or-ambiguous-asset")
    item = matching[0]
    check(item.get("state") == "uploaded" and type(item.get("size")) is int
          and 0 < item["size"] <= maximum, "invalid-asset-state-or-size")
    numeric_id(item)
    return item


def asset_request(send, ident: int, maximum: int):
    # Never read browser_download_url, a metadata-provided URL, or any release note as a command.
    check(type(ident) is int and 0 < ident <= 2**63 - 1, "bad-asset-id")
    return api_request(send, f"{API}/assets/{ident}", binary=True, cap=maximum)


def discover(policy: Policy, send) -> Offer | None:
    if policy.mode == "off":
        return None
    check(policy.mode == "github-public" and policy.repo == REPO, "untrusted-source")
    check(policy.channel == version_info(policy.version)[0], "channel-mismatch")
    check(type(policy.build) is int and 0 < policy.build <= MAX_INT, "bad-current-build")
    public_key(policy.pin)
    needle = manifest_name(policy.platform)
    try:
        releases = json.loads(api_request(send, LIST).decode("utf-8"), object_pairs_hook=unique_object)
    except (UnicodeError, RecursionError, ValueError):
        raise Rejected("broken-release-list") from None
    check(isinstance(releases, list) and len(releases) <= 30, "unexpected-release-page")
    candidates = []
    counts = {}
    for release in releases:
        if not isinstance(release, dict) or release.get("draft") is not False:
            continue
        tag = release.get("tag_name")
        if not isinstance(tag, str) or not tag.startswith("v"):
            continue
        try:
            channel, _, key = version_info(tag[1:])
        except Rejected:
            continue
        if not eligible(policy.version, tag[1:], policy.build, MAX_INT):
            continue
        counts[tag] = counts.get(tag, 0) + 1
        assets = release.get("assets")
        check(isinstance(assets, list) and len(assets) <= MAX_ASSETS, "invalid-asset-list")
        expected = (needle, asset_name(policy.platform, tag[1:]))
        # A release for a different platform has neither name. A matching binary
        # without its signed manifest is an incomplete release, not permission to
        # silently offer a superseded build from the same page.
        if not any(isinstance(a, dict) and a.get("name") in expected for a in assets):
            continue
        candidates.append((key, tag, assets, release.get("prerelease"), channel))
    if not candidates:
        return None
    candidates.sort(key=lambda c: c[0], reverse=True)
    _, tag, assets, prerelease, channel = candidates[0]
    check(counts[tag] == 1, "duplicate-tag")
    check(prerelease is (channel != "stable"), "prerelease-mismatch")
    manifest = asset(assets, needle, MAX_SIGNED)
    native = asset(assets, asset_name(policy.platform, tag[1:]), MAX_BYTES)
    check(numeric_id(manifest) != numeric_id(native), "duplicate-asset-id")
    wire = asset_request(send, numeric_id(manifest), MAX_SIGNED)
    check(len(wire) == manifest["size"], "manifest-size")
    if manifest.get("digest") is not None:
        check(manifest["digest"] == "sha256:" + hashlib.sha256(wire).hexdigest(), "manifest-digest")
    record = verify(wire, policy.pin, policy.platform, tag)
    check(record.size == native["size"], "package-size")
    if native.get("digest") is not None:
        check(native["digest"] == "sha256:" + record.digest, "package-digest")
    check(eligible(policy.version, record.version, policy.build, record.build), "not-a-newer-build")
    return Offer(record, numeric_id(native))


@contextmanager
def stage_fixture(offer: Offer, policy: Policy, send, temp_parent: Path):
    # Explicit simulated user action. A fresh check rejects retracted or changed updates.
    check(discover(policy, send) == offer, "changed-offer")
    with tempfile.TemporaryDirectory(dir=temp_parent, prefix="buferturn-update-test-") as directory:
        path = Path(directory) / "download.part"
        data = asset_request(send, offer.installer_id, offer.record.size)
        with path.open("xb") as out:
            out.write(data)
        with path.open("rb") as stream:
            verify_payload(stream, offer.record)
        final = path.with_name(offer.record.asset)
        path.rename(final)
        # Test oracle only: return a path inside the temporary scope. Never execute it.
        yield final
