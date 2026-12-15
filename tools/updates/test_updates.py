"""Independent, offline regression suite. No live URL, system installer, account or profile."""
from __future__ import annotations

import base64
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import contract as c
from fixtures import write_fixtures
import oracle as o
import publisher as pub

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "protocol/updates/v1/fixtures"
INDEX = json.loads((FIX / "index.json").read_bytes())
PIN = INDEX["spkiBase64"]


def fixture(platform):
    item = next(v for v in INDEX["vectors"] if v["platform"] == platform)
    folder = FIX / platform
    policy = o.Policy(platform, item["installed"], item["installedBuild"],
                      c.version_info(item["installed"])[0], PIN, mode="github-public")
    listing = json.loads((folder / "releases.json").read_bytes())
    wire = (folder / "manifest.txt").read_bytes()
    payload = (folder / "payload.txt").read_bytes()
    return policy, listing, wire, payload


class Offline:
    def __init__(self, platform="linux"):
        self.policy, self.listing, self.wire, self.payload = fixture(platform)
        manifest, binary = self.listing[0]["assets"]
        self.manifest_url = o.API + "/assets/" + str(manifest["id"])
        self.package_url = o.API + "/assets/" + str(binary["id"])
        self.requests = []
        self.overrides = {}

    def send(self, url, headers):
        self.requests.append((url, headers))
        responses = {
            o.LIST: o.Response(200, json.dumps(self.listing).encode()),
            self.manifest_url: o.Response(200, self.wire), self.package_url: o.Response(200, self.payload),
            **self.overrides,
        }
        if url not in responses:
            raise AssertionError("Unexpected network destination")
        result = responses[url]
        if isinstance(result, BaseException):
            raise result
        return result

    def discover(self):
        return o.discover(self.policy, self.send)


class Vectors(unittest.TestCase):
    def test_published_vectors(self):
        self.assertEqual(PIN + "\n", (FIX / "fixture-key.spki.b64").read_text())
        self.assertEqual(INDEX["repo"], c.REPO)
        self.assertEqual({v["platform"] for v in INDEX["vectors"]}, {"android", "linux", "windows"})
        self.assertEqual(len(INDEX["vectors"]), 3)
        for vector in INDEX["vectors"]:
            platform = vector["platform"]
            with self.subTest(platform=platform):
                policy, listing, wire, payload = fixture(platform)
                self.assertEqual(hashlib.sha256(wire).hexdigest(), vector["manifestSha256"])
                result = c.verify(wire, PIN, platform, listing[0]["tag_name"])
                self.assertEqual(result.asset, vector["asset"])
                self.assertEqual(result.build, vector["build"])
                self.assertEqual(result.digest, vector["sha256"])
                self.assertEqual(result, Offline(platform).discover().record)
                c.verify_payload(io.BytesIO(payload), result)
                self.assertTrue(c.eligible(policy.version, result.version, policy.build, result.build))

    def test_independent_openssl(self):
        exe = shutil.which("openssl")
        self.assertIsNotNone(exe, "OpenSSL is required to cross-check signatures independently")
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            key, sig = base / "pub.der", base / "signature.bin"
            key.write_bytes(c.canonical_b64(PIN))
            for platform in (v['platform'] for v in INDEX['vectors']):
                wire = fixture(platform)[2]
                unsigned, encoded = wire.rsplit(b"signature=", 1)
                sig.write_bytes(base64.b64decode(encoded.rstrip(b"\n"), validate=True))
                result = subprocess.run([exe, "dgst", "-sha256", "-keyform", "DER", "-verify", key,
                                         "-signature", sig], input=unsigned, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 0)
                self.assertIn(b"Verified OK", result.stdout)

    def test_new_vectors_use_a_new_key_and_do_not_write_private_bits(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d) / "generated"
            write_fixtures(base)
            self.assertNotEqual((base / "fixture-key.spki.b64").read_text().strip(), PIN)
            self.assertFalse(any(b"PRIVATE KEY" in p.read_bytes() for p in base.rglob("*") if p.is_file()))
            with self.assertRaises(FileExistsError):
                write_fixtures(base)

    def test_every_signed_field_is_bound_to_the_signature(self):
        p, listing, wire, _ = fixture("linux")
        tag = listing[0]["tag_name"]
        for pos in range(len(wire)):
            changed = wire[:pos] + bytes([wire[pos] ^ 1]) + wire[pos + 1:]
            with self.assertRaises(c.Rejected):
                c.verify(changed, PIN, p.platform, tag)

    def test_ambiguous_record_encodings(self):
        p, listing, wire, _ = fixture("android")
        for changed in [wire.rstrip(), wire + b"\n", wire.replace(b"\n", b"\r\n"), b"\xef\xbb\xbf" + wire,
                        wire.replace(b"\nrepo=", b"\nrepo=x\nrepo="), b"a" * 4097, wire + b"\0",
                        wire.replace(b"size=", b"size=0"), wire.replace(b"signature=", b"signature= "),
                        wire.replace(b"version=", b"version=../"), wire.replace(b"repo=", b"REPO=")]:
            with self.assertRaises(c.Rejected):
                c.verify(changed, PIN, p.platform, listing[0]["tag_name"])

    def test_wrong_signer_and_noncanonical_key(self):
        p, listing, wire, _ = fixture("android")
        for key in ["", PIN + "\n", c.spki(rsa.generate_private_key(65537, 3072).public_key()),
                    c.spki(rsa.generate_private_key(65537, 2048).public_key()), "not a key"]:
            with self.assertRaises(c.Rejected):
                c.verify(wire, key, p.platform, listing[0]["tag_name"])

    def test_retired_private_repo_is_not_a_trusted_feed_even_with_valid_signature(self):
        old_repo = "cveloy102/buferturn"
        new_repo = "cveloy102/buferturn-app"
        self.assertEqual(c.REPO, new_repo)
        source = Offline("linux")
        with self.assertRaisesRegex(c.Rejected, "untrusted-source"):
            o.discover(replace(source.policy, repo=old_repo), source.send)
        self.assertEqual(source.requests, [])
        key = rsa.generate_private_key(65537, 3072)
        pin = c.spki(key.public_key())
        for item in INDEX["vectors"]:
            with self.subTest(platform=item["platform"]):
                body = fixture(item["platform"])[2].split(b"signature=")[0]
                def sign(data):
                    sig = key.sign(data, padding.PKCS1v15(), hashes.SHA256())
                    return data + b"signature=" + base64.b64encode(sig) + b"\n"
                self.assertEqual(c.verify(sign(body), pin, item["platform"], item["tag"]).build, item["build"])
                wrong = body.replace(f"repo={new_repo}\n".encode(), f"repo={old_repo}\n".encode())
                self.assertNotEqual(body, wrong)
                with self.assertRaisesRegex(c.Rejected, "noncanonical-record"):
                    c.verify(sign(wrong), pin, item["platform"], item["tag"])

    def test_signatures_do_not_authorize_foreign_targets_or_noncanonical_metadata(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        pin = c.spki(key.public_key())
        record = c.Record("linux", "1.0.0-feed.qa.5", 5, 100, "a" * 64)
        data = record.unsigned()
        self.assertEqual(record, c.verify(c.seal(record,
            key.sign(data, padding.PKCS1v15(), hashes.SHA256()), pin), pin, "linux", record.tag))
        replacements = ((b"arch=all", b"arch=x64"), (b"platform=linux", b"platform=android"),
                        (b"repo=cveloy102", b"repo=other"), (b"channel=qa", b"channel=stable"),
                        (b"build=5", b"build=05"), (b"build=5", b"build=2147483648"),
                        (b"size=100", b"size=0"), (b"size=100", b"size=536870913"),
                        (b"asset=BuferTURN", b"asset=../BuferTURN"), (b"sha256=a", b"sha256=A"))
        for original, changed in replacements:
            with self.subTest(field=changed):
                altered = data.replace(original, changed)
                self.assertNotEqual(data, altered)
                signature = key.sign(altered, padding.PKCS1v15(), hashes.SHA256())
                wire = altered + b"signature=" + base64.b64encode(signature) + b"\n"
                self.assertEqual(len(wire.splitlines()), 11)
                with self.assertRaises(c.Rejected):
                    c.verify(wire, pin, "linux", record.tag)

    def test_manifest_target_binding(self):
        _, releases, wire, _ = fixture("linux")
        with self.assertRaises(c.Rejected):
            c.verify(wire, PIN, "windows", releases[0]["tag_name"])
        with self.assertRaises(c.Rejected):
            c.verify(wire, PIN, "linux", "v99.0.0")

    def test_payload_corrupt_truncated_or_oversized(self):
        x = Offline()
        offer = x.discover()
        for data in [b"", x.payload[:-1], x.payload + b"x", b"!" + x.payload[1:]]:
            with self.assertRaises(c.Rejected):
                c.verify_payload(io.BytesIO(data), offer.record)


class Versions(unittest.TestCase):
    def test_release_order_and_channel_isolation(self):
        cases = [
            ("1.0.0-rc.2", "1.0.0-rc.10", True), ("1.0.0-rc.10", "1.0.0-rc.2", False),
            ("1.0.0-rc.1", "1.0.0", True), ("1.0.0", "1.0.1-rc.1", False),
            ("1.0.0", "1.0.0", False), ("1.0.0", "1.0.1", True),
            ("2.0.0", "1.99.99", False), ("1.9.9", "1.10.0", True),
            ("1.0.0-feed.qa.9", "1.0.0-feed.qa.10", True), ("1.0.0-feed.qa.2", "1.0.0", False),
            ("1.0.0-rc.1-feed.qa.1", "1.0.0-rc.1-feed.qa.2", True),
            ("1.0.0-rc.1-feed.qa.1", "1.0.0-rc.2-feed.qa.2", False),
            ("1.0.0-qa.2", "1.0.0-feed.qa.3", False),
            ("1.0.0-rc.1", "1.0.1-qa.2", False), ("1.0.0-qa.1", "1.0.0-qa.2", True),
        ]
        for old, new, result in cases:
            with self.subTest(old=old, new=new):
                self.assertEqual(c.eligible(old, new, 7, 8), result)
                self.assertFalse(c.eligible(old, new, 8, 8))
                self.assertFalse(c.eligible(old, new, 9, 8))

    def test_reject_ambiguous_versions_and_overflow(self):
        for version in ("1", "1.2", "v1.0.0", "+1.0.1", "01.0.0", "1.02.0", "1.0.0-rc.01",
                        "1.0.0-preview", "1.0.0+build", "1.0.0-qa.0", "2147483648.0.0",
                        "1.0.0-rc.2147483648", "1.0.0\n", "١.٠.٠", "1.0.0/../../"):
            with self.assertRaises(c.Rejected):
                c.version_info(version)
        for build in (-1, 0, True, 2147483648):
            with self.assertRaises(c.Rejected):
                c.eligible("1.0.0", "1.1.0", 1, build)


class Discovery(unittest.TestCase):
    def test_disabled_never_connects(self):
        x = Offline()
        self.assertIsNone(o.discover(replace(x.policy, mode="off", pin=""), x.send))
        for changed in ({"mode": "fixture"}, {"pin": ""}, {"repo": "untrusted/same-name"}, {"channel": "stable"}):
            with self.assertRaises(c.Rejected):
                o.discover(replace(x.policy, **changed), x.send)
        self.assertEqual(x.requests, [])

    def test_only_discovery_assets_no_auth_or_metadata_url(self):
        x = Offline()
        x.listing[0]["body"] = "untrusted text"
        for item in x.listing[0]["assets"]:
            item["browser_download_url"] = "https://example.invalid/ignore"
            item["url"] = "file:///ignore"
        self.assertIsNotNone(x.discover())
        self.assertEqual([url for url, _ in x.requests], [o.LIST, x.manifest_url])
        self.assertTrue(all(set(h) <= {"User-Agent", "Accept", "X-GitHub-Api-Version"} for _, h in x.requests))

    def test_no_banner_for_incompatible_release(self):
        for changed in ({"draft": True}, {"tag_name": "v1.0.0-feed.qa.4"},
                        {"tag_name": "v1.1.0-rc.9"}, {"tag_name": "v1.0.0-preview"}, {"assets": []}):
            x = Offline()
            x.listing[0].update(changed)
            self.assertIsNone(x.discover())
            self.assertEqual(len(x.requests), 1)

    def test_other_platform_does_not_suppress_the_latest_compatible_pair(self):
        x = Offline()
        x.listing.insert(0, {**x.listing[0], "tag_name": "v1.0.0-feed.qa.6",
                             "assets": [{"name": c.manifest_name("windows")},
                                        {"name": c.asset_name("windows", "1.0.0-feed.qa.6")}]})
        self.assertEqual(x.discover().record.version, "1.0.0-feed.qa.5")

    def test_no_fallback_past_unsigned_or_inconsistent_newest_release(self):
        for platform in ("android", "windows", "linux"):
            for omission in ("proof", "installer", "wrong-bool-type", "wrong-stage", "too-many-assets"):
                with self.subTest(platform=platform, omission=omission):
                    x = Offline(platform)
                    release = x.listing[0]
                    next_version = release["tag_name"][1:].rsplit(".", 1)[0] + ".20"
                    proof, installer = release["assets"]
                    installer = {**installer, "name": c.asset_name(platform, next_version)}
                    newer = {**release, "tag_name": "v" + next_version, "assets": [proof, installer]}
                    if omission == "proof":
                        newer["assets"] = [installer]
                    elif omission == "installer":
                        newer["assets"] = [proof]
                    elif omission == "too-many-assets":
                        newer["assets"] += [{"name": "foreign"}] * (o.MAX_ASSETS - 1)
                    else:
                        newer["prerelease"] = "true" if omission == "wrong-bool-type" else False
                    x.listing.append(newer)
                    with self.assertRaises(c.Rejected):
                        x.discover()
                    self.assertEqual(len(x.requests), 1)

    def test_no_fallback_to_older_manifest_when_newest_is_broken(self):
        x = Offline()
        x.listing.append({**x.listing[0], "tag_name": "v1.0.0-feed.qa.6"})
        with self.assertRaises(c.Rejected):
            x.discover()

    def test_deny_ambiguous_or_malformed_metadata(self):
        for changed in ({"state": "starter"}, {"name": "../x"}, {"id": True}, {"id": -1},
                        {"id": 2**64}, {"size": True}, {"digest": "sha256:" + "f" * 64}, {"size": 0}):
            x = Offline()
            x.listing[0]["assets"][1].update(changed)
            with self.assertRaises(c.Rejected):
                x.discover()
        x = Offline()
        x.listing *= 2
        with self.assertRaises(c.Rejected):
            x.discover()
        x = Offline()
        x.listing[0]["assets"].append(x.listing[0]["assets"][0])
        with self.assertRaises(c.Rejected):
            x.discover()
        x = Offline()
        x.listing[0]["assets"][1]["id"] = x.listing[0]["assets"][0]["id"]
        with self.assertRaises(c.Rejected):
            x.discover()

    def test_malformed_and_oversized_pages(self):
        x = Offline()
        for data in (b"", b"{}", b"[", b'[{"draft":true,"draft":false}]',
                     b"x" * (o.MAX_JSON + 1), json.dumps([{}] * 31).encode()):
            x.overrides[o.LIST] = o.Response(200, data)
            with self.assertRaises(c.Rejected):
                x.discover()

    def test_reject_network_and_http_errors(self):
        for status in (301, 302, 307, 400, 401, 403, 404, 429, 500, 503):
            x = Offline()
            x.overrides[o.LIST] = o.Response(status, b"")
            with self.assertRaises(c.Rejected):
                x.discover()
        x = Offline()
        x.overrides[o.LIST] = TimeoutError()
        with self.assertRaises(TimeoutError):
            x.discover()

    def test_single_known_cdn_redirect_without_credentials(self):
        x = Offline()
        location = "https://release-assets.githubusercontent.com/asset?temporary=synthetic"
        x.overrides[x.manifest_url] = o.Response(302, b"", location)
        x.overrides[location] = o.Response(200, x.wire)
        self.assertIsNotNone(x.discover())
        self.assertEqual(set(x.requests[-1][1]), {"Accept", "User-Agent"})
        x.overrides[location] = o.Response(302, b"", location)
        with self.assertRaises(c.Rejected):
            x.discover()

    def test_redirect_host_confusion(self):
        for dest in ("http://release-assets.githubusercontent.com/file", "file:///tmp/x", "https://evil.invalid/x",
                     "https://release-assets.githubusercontent.com.evil.invalid/x",
                     "https://release-assets.githubusercontent.com:8443/x",
                     "https://release-assets.githubusercontent.com@evil.invalid/x",
                     "https://evil.invalid@release-assets.githubusercontent.com/x",
                     "https://release-assets.githubusercontent.com/#unsafe",
                     "https://release-assets.githubusercontent.com\\@evil.invalid/x",
                     "https://[::1]/x", "https://127.0.0.1/x", "//release-assets.githubusercontent.com/x"):
            x = Offline()
            x.overrides[x.manifest_url] = o.Response(302, b"", dest)
            with self.assertRaises(c.Rejected):
                x.discover()
            self.assertEqual(len(x.requests), 2)

    def test_private_stage_and_cleanup(self):
        x = Offline()
        offer = x.discover()
        with tempfile.TemporaryDirectory() as root:
            with o.stage_fixture(offer, x.policy, x.send, Path(root)) as path:
                self.assertEqual(path.read_bytes(), x.payload)
                self.assertEqual(path.name, offer.record.asset)
                self.assertFalse(path.parent.stat().st_mode & 0o077)
            self.assertFalse(any(Path(root).iterdir()))

    def test_cancel_changed_offer_and_interruption_leave_no_payload(self):
        with tempfile.TemporaryDirectory() as root:
            for replacement in (ConnectionResetError(), o.Response(200, b""), o.Response(200, b"bad")):
                x = Offline()
                offer = x.discover()
                x.overrides[x.package_url] = replacement
                with self.assertRaises((ConnectionResetError, c.Rejected)):
                    with o.stage_fixture(offer, x.policy, x.send, Path(root)):
                        self.fail("interrupted payload escaped")
                self.assertFalse(any(Path(root).iterdir()))
            x = Offline()
            offer = x.discover()
            x.listing[0]["draft"] = True
            with self.assertRaises(c.Rejected):
                with o.stage_fixture(offer, x.policy, x.send, Path(root)):
                    self.fail("withdrawn offer escaped")
            self.assertNotIn(x.package_url, [url for url, _ in x.requests])


class Operator(unittest.TestCase):
    def test_ignored_fixture_key_and_wrong_filename(self):
        with self.assertRaises(c.Rejected):
            pub.distribution_key(FIX / "fixture-key.spki.b64")
        with self.assertRaises(c.Rejected):
            c.from_path(FIX / "linux/payload.txt", "linux", "1.0.0", 1)

    def test_operator_entrypoint_prepare_offline_signature_seal_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact = root / c.asset_name("android", "1.0.0-rc.2")
            with zipfile.ZipFile(artifact, "w") as data:
                data.writestr("AndroidManifest.xml", b"fixture only")
                data.writestr("classes.dex", b"synthetic inert test")
            pin = root / "trusted.b64"
            signature = root / "signed.bin"
            key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
            pin.write_text(c.spki(key.public_key()))
            manifest = root / c.manifest_name("android")
            unsigned = root / (manifest.name + ".unsigned")

            def command(mode, extra, ok=True):
                result = subprocess.run([sys.executable, "-B", pub.__file__, mode, "--platform", "android",
                                         "--artifact", artifact, "--version", "1.0.0-rc.2", "--build", "9902",
                                         "--current-version", "1.0.0-rc.1", "--current-build", "9901",
                                         *extra], capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 0 if ok else 2, result.stderr)

            command("prepare", ["--out", root])
            command("prepare", ["--out", root], False)
            args = ["--out", root, "--pin", pin, "--unsigned", unsigned, "--signature", signature]
            correct = key.sign(unsigned.read_bytes(), padding.PKCS1v15(), hashes.SHA256())
            signature.write_bytes(bytes(384))
            command("seal", args, False)
            self.assertFalse(manifest.exists())
            signature.write_bytes(correct)
            command("seal", args)
            command("verify", ["--pin", pin, "--manifest", manifest])
            with zipfile.ZipFile(artifact, "a") as data:
                data.writestr("changed.txt", b"modified")
            command("verify", ["--pin", pin, "--manifest", manifest], False)
            command("seal", args, False)

    def test_windows_operator_checks_machine_and_not_only_pe_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / c.asset_name("windows", "1.1.0")
            for machine in (0x14c, 0xaa64, 0x8664):
                wire = b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\0\0" + machine.to_bytes(2, "little")
                target.write_bytes(wire)
                record = c.from_path(target, "windows", "1.1.0", 10)
                if machine == 0x8664:
                    pub.package_header(target, record)
                else:
                    with self.assertRaises(c.Rejected):
                        pub.package_header(target, record)

    def test_deny_symlink_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "target"
            target.mkdir()
            other = root / "alias"
            other.symlink_to(target, target_is_directory=True)
            with self.assertRaises(c.Rejected):
                pub.create_exclusive(other / "overwrite", b"x")
            self.assertEqual(list(target.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
