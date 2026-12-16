"""Synthetic digest-only vectors and actual, uninstalled Debian control archives."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import os
import stat
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from test_updater import FakeConnection, FakeResponse, FakeTransport
from update_deb import (DEB_FILE, MANIFEST_FILE, client_directory, deb_metadata, export_digest_deb,
                        installed_digest_identity)
from update_flow import ManualHandoff, UpdateService, launch_debian_frontend, recognized_gdebi
from update_meta import MAX_PAYLOAD, Policy, SUPPORTED_REPO, UpdateError
from update_transport import GitHub, find_offer

RC2, RC3 = "1.0.0-rc.2", "1.0.0-rc.3"
INERT = b"BuferTURN digest-only inert fixture for linux; not an installable package.\n"
COORDINATOR_DIGEST = "d2f21708ec662bafa5dec0f71ff50993256e795ea93989282b348134ac432756"


def release(ver=RC3, *, release_id=14803, asset_id=14903, data=INERT,
            **changes):
    row = {"id": release_id, "tag_name": "v" + ver, "draft": False, "prerelease": "-" in ver,
           "assets": [{"id": asset_id, "name": f"BuferTURN-{ver}-linux-all.deb", "state": "uploaded",
                       "size": len(data), "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
                       "url": "https://ignored.test/asset",
                       "browser_download_url": "https://ignored.test/browser"}]}
    row.update(changes)
    return row


def make_deb(tmp, package="buferturn", ver="1.0.0~rc.3", arch="all", build="9903"):
    stage = tmp / "package"
    control = stage / "DEBIAN/control"
    control.parent.mkdir(parents=True, exist_ok=True)
    # dpkg-deb requires >= 0755 even if the caller uses umask 077.
    # This fixture is wholly contained in the private temporary directory.
    control.parent.chmod(0o755)
    control.write_text(f"Package: {package}\nVersion: {ver}\nArchitecture: {arch}\n"
                       "Maintainer: Fixture <fixture@example.invalid>\nDescription: disposable test archive\n"
                       + (f"X-Buferturn-Build: {build}\n" if build is not None else ""))
    result = tmp / "fixture.deb"
    subprocess.run(["/usr/bin/dpkg-deb", "--root-owner-group", "-b", str(stage), str(result)],
                   check=True, stdout=subprocess.DEVNULL)
    return result


class GitHubDigest(unittest.TestCase):
    def setUp(self):
        self.policy = Policy.configured("github-digest", SUPPORTED_REPO, "rc", RC2, 9902, "")
        self.transport = FakeTransport([release()], b"should not be read", INERT)

    def test_common_inert_fixture_off_default_and_no_rsa_fallback(self):
        latest = release("1.0.0-rc.4", release_id=14804, asset_id=14904, draft=True)
        old = release(RC2, release_id=14802, asset_id=14902)
        self.transport.listing = [latest, old, release()]
        selected = find_offer(self.policy, self.transport)
        self.assertEqual((selected.meta.ver.original, selected.release_id, selected.asset_id), (RC3, 14803, 14903))
        self.assertEqual((selected.meta.size, selected.meta.sha256), (75, COORDINATOR_DIGEST))
        if shared := os.getenv("BUFER_GITHUB_DIGEST_FIXTURES"):
            fixture = Path(shared)
            self.assertEqual((fixture / "linux.txt").read_bytes(), INERT)
            self.transport.listing = json.loads((fixture / "releases.json").read_bytes())
            self.assertEqual(find_offer(self.policy, self.transport), selected)
        self.assertEqual((self.transport.manifests, self.transport.downloads), ([], 0))
        self.assertIsNone(Policy.configured("off", SUPPORTED_REPO, "rc", RC2, 9902, ""))
        with self.assertRaisesRegex(UpdateError, "signature"):
            self.policy.verify(b"any manifest")
        with self.assertRaisesRegex(UpdateError, "metadata"):
            Policy.configured("github-digest", "cveloy102/buferturn", "rc", RC2, 9902, "")
        with self.assertRaisesRegex(UpdateError, "metadata"):
            Policy.configured("github-digest", SUPPORTED_REPO, "rc", RC2, 9902, "pin")

    def test_rc4_offers_stable_10000_and_stable_does_not_repeat_or_offer_rc(self):
        rc = Policy.configured("github-digest", SUPPORTED_REPO, "rc", "1.0.0-rc.4", 9904, "")
        stable = Policy.configured("github-digest", SUPPORTED_REPO, "stable", "1.0.0", 10000, "")
        with tempfile.TemporaryDirectory() as tmp:
            package = make_deb(Path(tmp), ver="1.0.0", build="10000")
            listing = [release("1.0.0-rc.4", release_id=14804, asset_id=14904),
                       release("1.0.0", release_id=15000, asset_id=16000, data=package.read_bytes())]
            transport = FakeTransport(listing, b"", package.read_bytes())
            offer = find_offer(rc, transport)
            self.assertEqual((offer.meta.ver.original, offer.meta.ver.debian,
                              offer.meta.asset, offer.asset_id),
                             ("1.0.0", "1.0.0", "BuferTURN-1.0.0-linux-all.deb", 16000))
            self.assertEqual(deb_metadata(package, offer.meta, current_build=rc.build), 10000)
            self.assertIsNone(find_offer(stable, transport))
            listing.append(release("1.0.1-rc.1", release_id=15001, asset_id=16001))
            self.assertIsNone(find_offer(stable, transport))
            listing.append(release("1.0.1", release_id=15002, asset_id=16002))
            self.assertEqual(find_offer(stable, transport).meta.ver.original, "1.0.1")

    def test_select_newest_before_assets_no_silent_fallback(self):
        newer = release("1.0.0-rc.4", release_id=14804, asset_id=14904, assets=[])
        for listings in ([release(), newer], [release(), deepcopy(release())]):
            self.transport.listing = listings
            with self.assertRaisesRegex(UpdateError, "metadata"):
                find_offer(self.policy, self.transport)
        self.transport.listing = [release(RC2), release("1.0.0-feed.qa.99"), release(draft=True)]
        self.assertIsNone(find_offer(self.policy, self.transport))
        self.transport.listing = [release("1.0.0", release_id=15000), release()]
        self.assertEqual(find_offer(self.policy, self.transport).meta.ver.original, "1.0.0")

    def test_malformed_assets_fail_closed(self):
        for changes in ({"digest": None}, {"digest": hashlib.sha256(INERT).hexdigest()},
                        {"digest": "sha256:" + "A" * 64}, {"digest": "sha512:" + "a" * 64},
                        {"size": True}, {"size": 0}, {"size": MAX_PAYLOAD + 1},
                        {"id": True}, {"id": 0}, {"id": 2**63}, {"state": "new"},
                        {"name": "BuferTURN-1.0.0-rc.3-linux-amd64.deb"}):
            with self.subTest(changes=changes), self.assertRaisesRegex(UpdateError, "metadata"):
                value = release()
                value["assets"][0].update(changes)
                self.transport.listing = [value]
                find_offer(self.policy, self.transport)
        for extra in (dict(release()["assets"][0]), {"id": 14903, "name": "unrelated.deb"}):
            value = release()
            value["assets"].append(extra)
            self.transport.listing = [value]
            with self.assertRaisesRegex(UpdateError, "metadata"):
                find_offer(self.policy, self.transport)

    def test_numeric_https_and_one_allowed_redirect_has_no_auth(self):
        trace = []
        location = "https://release-assets.githubusercontent.com/synthetic/obj?only=testing"
        replies = iter([FakeResponse(200, self.transport.index(lambda: False)),
                        FakeResponse(302, headers=[("Location", location)]),
                        FakeResponse(200, INERT, headers=[("Content-Length", str(len(INERT)))])])
        github = GitHub(self.policy, lambda host: FakeConnection(host, next(replies), trace))
        offer = find_offer(self.policy, github)
        with github.payload(offer.asset_id, offer.meta.size, lambda: False) as data:
            self.assertEqual(data.read(), INERT)
        self.assertEqual([line[:3] for line in trace], [
            ("api.github.com", "GET", "/repos/cveloy102/buferturn-app/releases?per_page=30"),
            ("api.github.com", "GET", "/repos/cveloy102/buferturn-app/releases/assets/14903"),
            ("release-assets.githubusercontent.com", "GET", "/synthetic/obj?only=testing")])
        self.assertTrue(all(not {"Authorization", "Cookie"}.intersection(headers)
                            for _, _, _, headers in trace))
        bad = GitHub(self.policy, lambda host: FakeConnection(
            host, FakeResponse(302, headers=[("Location", "https://evil.invalid/control.deb")]), []))
        with self.assertRaisesRegex(UpdateError, "unexpected-destination"):
            with bad.payload(14903, len(INERT), lambda: False):
                self.fail("Cross-domain redirect was used")

    def test_metadata_rechecked_before_download_changes_rejected(self):
        service = UpdateService(self.policy, self.transport)
        offer = service.find(lambda: False)
        for listing in ([], [release(release_id=222)], [release(asset_id=222)],
                        [release(data=b"new")], [release(data=b"x" * len(INERT))]):
            self.transport.listing = listing
            with self.assertRaisesRegex(UpdateError, "release-changed"):
                service.prepare(offer, lambda: False, lambda *_: None, Path("/not-used"))
        self.assertEqual(self.transport.downloads, 0)

    def test_real_deb_fields_and_uninstalled_data_corruption(self):
        with tempfile.TemporaryDirectory() as wd:
            folder = Path(wd)
            candidate = make_deb(folder)
            data = candidate.read_bytes()
            self.transport = FakeTransport([release(data=data)], b"", data)
            service = UpdateService(self.policy, self.transport)
            offer = service.find(lambda: False)
            prepared = folder / "prepared"
            prepared.mkdir()
            self.assertEqual(service.prepare(offer, lambda: False, lambda *_: None, prepared), 9903)
            self.assertEqual((prepared / DEB_FILE).read_bytes(), data)
            self.assertFalse((prepared / MANIFEST_FILE).exists())
            for kwargs, expected in (({"ver": "1.0.0~rc.2"}, "package"),
                                     ({"package": "unrelated"}, "package"),
                                     ({"arch": "amd64"}, "package"), ({"build": None}, "package"),
                                     ({"build": "09903"}, "package"), ({"build": "9902"}, "not-newer"),
                                     ({"build": "2147483648"}, "package")):
                with self.subTest(kwargs=kwargs), self.assertRaisesRegex(UpdateError, expected):
                    deb_metadata(make_deb(folder, **kwargs), offer.meta, current_build=9902)
            self.transport.data = b"x" + data[1:]
            (prepared / DEB_FILE).unlink()
            with self.assertRaisesRegex(UpdateError, "package"):
                service.prepare(offer, lambda: False, lambda *_: None, prepared)

    @unittest.skipIf(not os.getuid(), "exercise private per-user paths as a regular uid")
    def test_unprivileged_handoff_rehash_no_privileged_fallback(self):
        uid = os.getuid()
        with tempfile.TemporaryDirectory() as wd:
            root = Path(wd)
            (root / str(uid)).mkdir(mode=0o700)
            package = make_deb(root).read_bytes()
            self.transport = FakeTransport([release(data=package)], b"", package)
            legacy = Mock(side_effect=AssertionError("must not call pkexec"))
            frontend = Mock(return_value=False)
            installed = Mock(return_value=("1.0.0~rc.2", 9902))
            export = lambda offer, folder, build: export_digest_deb(offer, folder, build, uid, root)
            service = UpdateService(self.policy, self.transport, launcher=legacy,
                                    deb_frontend=frontend, digest_export=export, digest_installed=installed)
            offer = service.find(lambda: False)
            with client_directory(uid, root) as folder:
                service.prepare(offer, lambda: False, lambda *_: None, folder)
                # A valid metadata offer never permits modified local bytes at handoff.
                (folder / DEB_FILE).write_bytes(b"changed")
                with self.assertRaisesRegex(UpdateError, "package"):
                    service.install(offer, folder)
                frontend.assert_not_called()
                (folder / DEB_FILE).write_bytes(package)
                handoff = service.install(offer, folder)
            self.assertIsInstance(handoff, ManualHandoff)
            self.assertEqual(handoff.path.read_bytes(), package)
            self.assertEqual(handoff.path.stat().st_mode & 0o777, 0o400)
            self.assertFalse(handoff.opened)
            legacy.assert_not_called()
            frontend.assert_called_once_with(handoff.path)

    def test_gdebi_requires_exact_distro_link_and_ownership(self):
        link = "/usr/bin/gdebi-gtk"
        target = "/usr/share/gdebi/gdebi-gtk"
        modes = {link: stat.S_IFLNK | 0o777, target: stat.S_IFREG | 0o755}
        owners = {}
        def ls(path):
            return Mock(st_mode=modes.get(str(path), stat.S_IFDIR | 0o755), st_uid=owners.get(str(path), 0))
        query = Mock(return_value=Mock(stdout=b"gdebi: /usr/bin/gdebi-gtk\ngdebi: /usr/share/gdebi/gdebi-gtk\n"))
        with patch("update_flow.Path.lstat", ls), patch(
                "update_flow.os.readlink", return_value="../share/gdebi/gdebi-gtk") as readlink:
            self.assertTrue(recognized_gdebi(query))
            self.assertEqual(query.call_args.args[0], ["/usr/bin/dpkg-query", "--search", link, target])
            owners[target] = 1000
            self.assertFalse(recognized_gdebi(query))
            owners[target] = 0
            modes["/usr/share/gdebi"] = stat.S_IFDIR | 0o775
            self.assertFalse(recognized_gdebi(query))
            modes.pop("/usr/share/gdebi")
            readlink.return_value = "/tmp/other"
            self.assertFalse(recognized_gdebi(query))
            readlink.return_value = "../share/gdebi/gdebi-gtk"
            query.return_value.stdout = b"gdebi: /usr/bin/gdebi-gtk\nother: /usr/share/gdebi/gdebi-gtk\n"
            self.assertFalse(recognized_gdebi(query))
            modes[link] = stat.S_IFREG | 0o755
            query.return_value.stdout = b"gdebi: /usr/bin/gdebi-gtk\n"
            self.assertTrue(recognized_gdebi(query))

    def test_installed_build_is_exact_and_frontend_only_interactive(self):
        probe = Mock(return_value=FakeResponse(0))
        probe.return_value.stdout = b"ii \nbuferturn\n1.0.0~rc.2\nall\n9902\n"
        self.assertEqual(installed_digest_identity(probe), ("1.0.0~rc.2", 9902))
        probe.return_value.stdout = probe.return_value.stdout.replace(b"9902", b"invalid")
        with self.assertRaisesRegex(UpdateError, "not-installed"):
            installed_digest_identity(probe)
        launch = Mock(return_value=Mock(returncode=0))
        with patch("update_flow.os.geteuid", return_value=1000), patch.dict(
                os.environ, {"PYTHONPATH": "/must-be-ignored", "APT_CONFIG": "/must-be-ignored"}):
            self.assertTrue(launch_debian_frontend(Path("/verified/sample.deb"), lambda: True, launch))
        args, kwargs = launch.call_args
        self.assertEqual(args[0], ["/usr/bin/gdebi-gtk", "/verified/sample.deb"])
        self.assertNotIn("APT_CONFIG", kwargs["env"])
        self.assertNotIn("PYTHONPATH", kwargs["env"])
