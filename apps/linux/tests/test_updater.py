from contextlib import contextmanager
import base64
from dataclasses import replace
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from update_deb import (MANIFEST_FILE, DEB_FILE, client_directory, copy_verified, deb_metadata,
                        file_exclusive, open_user_stage, read_user_file, stage_for_client)
from update_flow import UpdateService, CheckSchedule
from update_meta import (MANIFEST_NAME, MAX_MANIFEST, MAX_PAYLOAD, Policy, UpdateError,
                         expected_asset, version)
from update_transport import GitHub, find_offer

FIXTURE_PAYLOAD = b"synthetic bundle; testing transport, not Debian format"
REPO = "cveloy102/buferturn-app"
RUNNING = "1.0.0-feed.qa.4"
TARGET = "1.0.0-feed.qa.5"


def key_pin(key):
    der = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(der).decode("ascii")


def signed(key, content, ver=TARGET, build=5, **changes):
    stage = version(ver).stage
    fields = dict(repo=REPO, channel=stage, version=ver, platform="linux", arch="all", build=build,
                  asset=expected_asset(version(ver)), size=len(content), sha256=hashlib.sha256(content).hexdigest())
    fields.update(changes)
    unsigned = ("buferturn-update-v1\n" + "".join(f"{k}={v}\n" for k, v in fields.items())).encode("ascii")
    sig = key.sign(unsigned, padding.PKCS1v15(), hashes.SHA256())
    return unsigned + b"signature=" + base64.b64encode(sig) + b"\n"


def index(meta, signed_record, payload_id=102, manifest_id=101):
    assets = [
        {"id": manifest_id, "state": "uploaded", "name": MANIFEST_NAME, "size": len(signed_record)},
        {"id": payload_id, "state": "uploaded", "name": meta.asset, "size": meta.size,
         "browser_download_url": "https://not-an-approved-host.example/x"},
    ]
    return {"draft": False, "prerelease": meta.ver.stage != "stable",
            "tag_name": "v" + meta.ver.original, "assets": assets}


class FakeTransport:
    def __init__(self, listing, wire, payload):
        self.listing, self.wire, self.data = listing, wire, payload
        self.downloads, self.manifests = 0, []

    def index(self, cancelled):
        return json.dumps(self.listing).encode()

    def manifest(self, asset_id, cancelled):
        self.manifests.append(asset_id)
        return self.wire

    @contextmanager
    def payload(self, asset_id, size, cancelled):
        self.downloads += 1
        yield BytesIO(self.data)


class FakeConnection:
    def __init__(self, host, response, log):
        self.host, self.response, self.log = host, response, log

    def request(self, method, path, headers):
        self.log.append((self.host, method, path, dict(headers)))

    def getresponse(self):
        return self.response

    def close(self):
        pass


class FakeResponse(BytesIO):
    def __init__(self, status, data=b"", headers=()):
        super().__init__(data)
        self.status, self.headers = status, tuple(headers)

    def getheaders(self):
        return self.headers

    def getheader(self, name, default=None):
        return next((v for k, v in self.headers if k.lower() == name.lower()), default)


class LinuxUpdater(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        cls.pin = key_pin(cls.key)
        cls.policy = Policy.configured("github-public", REPO, "qa", RUNNING, 4, cls.pin)
        cls.wire = signed(cls.key, FIXTURE_PAYLOAD)
        cls.meta = cls.policy.verify(cls.wire)

    def test_default_off_never_selects_network(self):
        with patch("update_flow.GitHub", side_effect=AssertionError("network interface was enabled")):
            self.assertIsNone(UpdateService.from_build())
        with self.assertRaisesRegex(UpdateError, "signature"):
            Policy.configured("github-public", REPO, "qa", RUNNING, 4, "")
        with self.assertRaisesRegex(UpdateError, "metadata"):
            Policy.configured("github-public", "some-other/repository", "qa", RUNNING, 4, self.pin)
        with self.assertRaisesRegex(UpdateError, "metadata"):
            Policy.configured("github-public", "cveloy102/buferturn", "qa", RUNNING, 4, self.pin)

    def test_protocol_and_policy(self):
        self.assertEqual(self.meta.ver.original, TARGET)
        self.assertEqual(self.meta.ver.debian, "1.0.0~feed.qa.5")
        self.assertEqual(self.meta.sha256, hashlib.sha256(FIXTURE_PAYLOAD).hexdigest())
        bad = [
            self.wire[:-1], self.wire + b"\n", self.wire.replace(b"\n", b"\r\n"),
            self.wire.replace(b"size=", b"size=0"), self.wire.replace(b"repo=", b"REPO="),
            self.wire.replace(self.meta.sha256.encode(), b"0" * 64),
            self.wire.replace(b"signature=", b"signature=!"),
            b"0" * (MAX_MANIFEST + 1),
            signed(self.key, FIXTURE_PAYLOAD, arch="amd64"),
            signed(self.key, FIXTURE_PAYLOAD, repo="someone/other"),
            signed(self.key, FIXTURE_PAYLOAD, repo="cveloy102/buferturn"),
            signed(self.key, FIXTURE_PAYLOAD, asset="../fake.deb"),
            signed(self.key, FIXTURE_PAYLOAD, platform="windows"),
            signed(self.key, FIXTURE_PAYLOAD, channel="rc"),
            signed(self.key, FIXTURE_PAYLOAD, size=MAX_PAYLOAD + 1),
            signed(self.key, FIXTURE_PAYLOAD, size=0),
            signed(self.key, FIXTURE_PAYLOAD, sha256="F" * 64),
            signed(self.key, FIXTURE_PAYLOAD, build=4),
            signed(self.key, FIXTURE_PAYLOAD, ver=RUNNING, build=6),
            signed(self.key, FIXTURE_PAYLOAD, ver="1.0.1", build=6),
        ]
        for wire in bad:
            with self.subTest(wire=wire[:35]), self.assertRaises(UpdateError):
                self.policy.verify(wire)
        with self.assertRaises(UpdateError):
            version("1.00.0-feed.qa.1")
        with self.assertRaises(UpdateError):
            version("2147483648.1.1")
        rc = Policy.configured("github-public", REPO, "rc", "1.0.0-rc.3", 3, self.pin)
        self.assertEqual(rc.verify(signed(self.key, FIXTURE_PAYLOAD, ver="1.0.0")).channel, "stable")

    def test_index_matching_and_no_implicit_download(self):
        good = index(self.meta, self.wire)
        transport = FakeTransport([dict(good, draft=True), good],
                                  self.wire, FIXTURE_PAYLOAD)
        offer = find_offer(self.policy, transport)
        self.assertEqual((offer.asset_id, offer.meta), (102, self.meta))
        self.assertEqual(0, transport.downloads, "check must not fetch a package")
        self.assertEqual(1, len(transport.manifests))
        transport.listing = [dict(good, tag_name="v1.0.0-feed.qa.3")]
        self.assertIsNone(find_offer(self.policy, transport))
        transport.listing = [dict(good, assets=good["assets"] + [good["assets"][0]])]
        with self.assertRaisesRegex(UpdateError, "metadata"):
            find_offer(self.policy, transport)
        transport.listing = [good, dict(good, assets=[])]
        with self.assertRaisesRegex(UpdateError, "metadata"):
            find_offer(self.policy, transport)
        transport.listing = [good]
        transport.wire = self.wire.replace(b"repo=cveloy", b"repo=xcveloy")
        with self.assertRaises(UpdateError):
            find_offer(self.policy, transport)
        with self.assertRaisesRegex(UpdateError, "cancelled"):
            find_offer(self.policy, transport, lambda: True)

    def test_latest_release_fails_closed_and_cannot_be_reused_after_revocation(self):
        lower = index(self.meta, self.wire)
        proof = signed(self.key, FIXTURE_PAYLOAD, ver="1.0.0-feed.qa.6", build=6)
        higher = index(self.policy.verify(proof), proof, payload_id=202, manifest_id=201)
        transport = FakeTransport([lower, dict(higher, assets=higher["assets"][:1])], self.wire, FIXTURE_PAYLOAD)
        with self.assertRaisesRegex(UpdateError, "metadata"):
            find_offer(self.policy, transport)
        self.assertFalse(transport.manifests)
        transport.listing = [lower, higher]
        with self.assertRaisesRegex(UpdateError, "metadata"):
            find_offer(self.policy, transport)
        self.assertEqual(transport.manifests, [201])
        transport.wire = proof
        higher["assets"][0]["digest"] = "sha256:" + hashlib.sha256(proof).hexdigest()
        higher["assets"][1]["digest"] = "sha256:" + "1" * 64
        with self.assertRaisesRegex(UpdateError, "metadata"):
            find_offer(self.policy, transport)
        higher["assets"][1]["digest"] = "sha256:" + self.meta.sha256
        self.assertEqual(find_offer(self.policy, transport).asset_id, 202)
        service = UpdateService(self.policy, transport)
        offer = service.find(lambda: False)
        service.revalidate_offer(offer, lambda: False)
        transport.listing = []
        with self.assertRaisesRegex(UpdateError, "release-changed"):
            service.revalidate_offer(offer, lambda: False)

    def test_redirect_is_one_hop_on_exact_cdn_and_no_credentials(self):
        trace = []
        redirect = "https://release-assets.githubusercontent.com/path?opaque=signed"
        replies = iter([FakeResponse(302, headers=[("Location", redirect)]),
                        FakeResponse(200, FIXTURE_PAYLOAD)])
        connector = lambda host: FakeConnection(host, next(replies), trace)
        github = GitHub(self.policy, connector)
        with github.payload(42, len(FIXTURE_PAYLOAD), lambda: False) as body:
            self.assertEqual(body.read(), FIXTURE_PAYLOAD)
        self.assertEqual([row[0] for row in trace], ["api.github.com", "release-assets.githubusercontent.com"])
        self.assertEqual(trace[0][2], "/repos/cveloy102/buferturn-app/releases/assets/42")
        self.assertEqual(trace[1][2], "/path?opaque=signed")
        self.assertTrue(all(not {"Authorization", "Cookie"} & set(row[3]) for row in trace))
        self.assertEqual(trace[0][3]["X-GitHub-Api-Version"], "2026-03-10")
        self.assertNotIn("X-GitHub-Api-Version", trace[1][3])
        for bad in ("http://release-assets.githubusercontent.com/a", "//evil.test/a",
                    "https://release-assets.githubusercontent.com.evil.test/a",
                    "https://release-assets.githubusercontent.com:443/a",
                    "https://x@release-assets.githubusercontent.com/a",
                    "https://release-assets.githubusercontent.com//a", "https://release-assets.githubusercontent.com/a#f"):
            with self.subTest(bad=bad), self.assertRaisesRegex(UpdateError, "unexpected-destination"):
                client = GitHub(self.policy, lambda host: FakeConnection(
                    host, FakeResponse(302, headers=[("Location", bad)]), []))
                with client.payload(42, len(FIXTURE_PAYLOAD), lambda: False):
                    self.fail("bad CDN destination accepted")
        replies = iter([FakeResponse(302, headers=[("Location", redirect)]),
                        FakeResponse(302, headers=[("Location", redirect)])])
        client = GitHub(self.policy, lambda host: FakeConnection(host, next(replies), []))
        with self.assertRaisesRegex(UpdateError, "unexpected-destination"):
            with client.payload(42, len(FIXTURE_PAYLOAD), lambda: False):
                self.fail("second redirect accepted")

    def test_download_size_digest_cancel_and_package_identity(self):
        github = FakeTransport([index(self.meta, self.wire)], self.wire, FIXTURE_PAYLOAD)
        offer = find_offer(self.policy, github)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            with patch("update_deb.deb_metadata") as verify_package:
                stage_for_client(self.policy, github, offer, lambda: False, lambda *_: None, path)
                verify_package.assert_called_once_with(path / DEB_FILE, offer.meta)
            self.assertEqual((path / DEB_FILE).read_bytes(), FIXTURE_PAYLOAD)
            self.assertEqual((path / MANIFEST_FILE).read_bytes(), self.wire)
        for payload in (FIXTURE_PAYLOAD[1:], FIXTURE_PAYLOAD + b"x", b"0" * len(FIXTURE_PAYLOAD)):
            with tempfile.TemporaryFile() as out, self.assertRaisesRegex(UpdateError, "package"):
                copy_verified(BytesIO(payload), out, self.meta)
        with tempfile.TemporaryFile() as out, self.assertRaisesRegex(UpdateError, "cancelled"):
            copy_verified(BytesIO(FIXTURE_PAYLOAD), out, self.meta, lambda: True)
        success = b"Package: buferturn\nVersion: 1.0.0~feed.qa.5\nArchitecture: all\n"
        deb_metadata("/unused", self.meta, Mock(return_value=SimpleNamespace(stdout=success)))
        for response in (success.replace(b"all", b"amd64"), success.replace(b".5", b".4"),
                         success.replace(b"buferturn", b"xserver"), success + success):
            with self.assertRaises(UpdateError):
                deb_metadata("/unused", self.meta, Mock(return_value=SimpleNamespace(stdout=response)))

    @unittest.skipIf(not os.getuid(), "tests use a non-root fake runtime uid")
    def test_runtime_files_no_symlink_or_group_read_and_pinned_fd(self):
        with tempfile.TemporaryDirectory() as wd:
            root = Path(wd)
            uid = os.getuid()
            (root / str(uid)).mkdir(mode=0o700)
            with client_directory(uid, root) as folder:
                with file_exclusive(folder / DEB_FILE) as file:
                    file.write(FIXTURE_PAYLOAD)
                with open_user_stage(uid, folder.name, root) as fd:
                    with read_user_file(fd, DEB_FILE, uid, MAX_PAYLOAD) as data:
                        (folder / DEB_FILE).unlink()
                        (folder / DEB_FILE).symlink_to("/etc/hosts")
                        self.assertEqual(data.read(), FIXTURE_PAYLOAD, "the validated fd stays pinned")
                    with self.assertRaises(OSError):
                        with read_user_file(fd, DEB_FILE, uid, MAX_PAYLOAD):
                            self.fail("symlink opened")
                    (folder / DEB_FILE).unlink()
                    with file_exclusive(folder / DEB_FILE) as file:
                        file.write(b"x")
                    (folder / DEB_FILE).chmod(0o644)
                    with self.assertRaises(UpdateError):
                        with read_user_file(fd, DEB_FILE, uid, MAX_PAYLOAD):
                            self.fail("unsafe mode accepted")
                with self.assertRaises(UpdateError):
                    with open_user_stage(uid, "../etc", root):
                        self.fail("stage traversal opened")

    def test_daily_check_with_offline_cache(self):
        with tempfile.TemporaryDirectory() as path:
            stamp = Path(path) / "updates" / "checked"
            clock = [1_000_000]
            schedule = CheckSchedule(stamp, lambda: clock[0])
            self.assertTrue(schedule.due())
            schedule.started()
            self.assertFalse(CheckSchedule(stamp, lambda: clock[0]).due())
            clock[0] += 86401
            self.assertTrue(schedule.due())
            clock[0] -= 86402
            self.assertTrue(schedule.due(), "wall clock reset does not block future checks")


class SharedLinuxWire(unittest.TestCase):
    def test_coordinator_fixture(self):
        if not (root := os.getenv("BUFER_UPDATE_FIXTURES")):
            self.skipTest("path to the coordinator's public fixture set was not supplied")
        root = Path(root)
        key = (root / "fixture-key.spki.b64").read_text().strip()
        proof = (root / "linux/manifest.txt").read_bytes()
        listing = json.loads((root / "linux/releases.json").read_bytes())
        payload = (root / "linux/payload.txt").read_bytes()
        policy = Policy.configured("github-public", REPO, "qa", RUNNING, 4, key)
        fixture = FakeTransport(listing, proof, payload)
        offer = find_offer(policy, fixture)
        self.assertEqual(hashlib.sha256(proof).hexdigest(),
                         "6a0dcbac2848579195ab925ec0a25e134d8c43172d698d1bd87749fe3c2abba7")
        self.assertEqual(offer.meta.ver.original, TARGET)
        self.assertEqual(offer.asset_id, 1012)
        with tempfile.TemporaryFile() as dest:
            copy_verified(BytesIO(payload), dest, offer.meta)
            dest.seek(0)
            self.assertEqual(dest.read(), payload)
