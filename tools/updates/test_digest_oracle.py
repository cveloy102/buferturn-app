from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import unittest

from contract import REPO, Rejected
from digest_oracle import DigestPolicy, discover, download_fixture, verify_bytes, verify_native_version
from oracle import API, LIST, Response

FIX = Path(__file__).resolve().parents[2] / "protocol/updates/digest-v1/fixtures"

class Offline:
    def __init__(self, platform):
        self.platform = platform
        self.rows = json.loads((FIX / "releases.json").read_bytes())
        self.content = (FIX / (platform + ".txt")).read_bytes()
        self.calls = []
        self.overrides = {}
        self.policy = DigestPolicy(platform, "1.0.0-rc.2", 9902, "rc", mode="github-digest")
        self.row_index = {"android": 0, "windows": 1, "linux": 2}[platform]

    @property
    def asset(self):
        return self.rows[0]["assets"][self.row_index]

    @property
    def asset_url(self):
        return API + "/assets/" + str(self.asset["id"])

    def send(self, url, headers):
        self.calls.append((url, headers))
        if url in self.overrides:
            return self.overrides[url]
        if url == LIST:
            return Response(200, json.dumps(self.rows).encode())
        if url == self.asset_url:
            return Response(200, self.content)
        raise AssertionError("Only fixture URLs may be requested")

class DigestReference(unittest.TestCase):
    def test_three_targets_match_inert_shared_data_and_native_versions(self):
        for platform in ("android", "windows", "linux"):
            with self.subTest(platform=platform):
                src = Offline(platform)
                r = discover(src.policy, src.send)
                self.assertEqual(r.tag, "v1.0.0-rc.3")
                self.assertEqual(r.release_id, 14803)
                self.assertEqual(r.sha256, hashlib.sha256(src.content).hexdigest())
                self.assertEqual(download_fixture(r, src.policy, src.send), src.content)
                verify_native_version(r, src.policy, actual_version="1.0.0-rc.3", actual_build=9903)
                for v, n in (("1.0.0-rc.3", 9902), ("1.0.0-rc.2", 9903), ("1.0.0-rc.4", 9904)):
                    with self.assertRaises(Rejected):
                        verify_native_version(r, src.policy, actual_version=v, actual_build=n)
                self.assertEqual([url for url, _ in src.calls], [LIST, LIST, src.asset_url])

    def test_profiles_are_distinct_no_old_repo_or_network_when_disabled(self):
        src = Offline("windows")
        self.assertEqual(REPO, "cveloy102/buferturn-app")
        self.assertIsNone(discover(replace(src.policy, mode="off"), src.send))
        for change in ({"mode": "github-public"}, {"repo": "cveloy102/buferturn"}, {"repo": "x/buferturn-app"}):
            with self.assertRaisesRegex(Rejected, "digest-profile-or-source"):
                discover(replace(src.policy, **change), src.send)
        self.assertEqual(src.calls, [])

    def test_newest_marked_or_incomplete_offer_never_falls_back(self):
        for mutation in ("missing", "unready", "duplicate", "other-only", "bad-flag", "no-digest"):
            with self.subTest(mutation=mutation):
                src = Offline("linux")
                known = deepcopy(src.rows[0])
                known.update(id=14810, tag_name="v1.0.0-rc.4")
                asset = known["assets"][2]
                asset["name"] = asset["name"].replace("rc.3", "rc.4")
                if mutation in ("missing", "other-only"):
                    known["assets"] = known["assets"][:2] if mutation=="other-only" else []
                elif mutation == "unready":
                    asset["state"] = "new"
                elif mutation == "duplicate":
                    known["assets"].append(dict(asset))
                elif mutation == "bad-flag":
                    known["prerelease"] = "true"
                else:
                    asset.pop("digest")
                src.rows.append(known)
                with self.assertRaises(Rejected):
                    discover(src.policy, src.send)
                self.assertEqual([x for x, _ in src.calls], [LIST])

    def test_invalid_digest_size_id_or_duplicate_release(self):
        for field, value in (("digest", None), ("digest", "sha256:" + "A" * 64),
                             ("digest", " " + "sha256:" + "a" * 64),
                             ("digest", "sha512:" + "a" * 64), ("size", 0),
                             ("size", 536870913), ("size", True), ("id", 14902), ("id", -1)):
            with self.subTest(field=field, value=value):
                src = Offline("android")
                src.asset[field] = value
                with self.assertRaises(Rejected):
                    discover(src.policy, src.send)
        src = Offline("windows")
        src.rows.append(deepcopy(src.rows[0]))
        with self.assertRaisesRegex(Rejected, "ambiguous-newest-release"):
            discover(src.policy, src.send)
        body = b'[{"id":1,"id":2}]'
        src.overrides[LIST] = Response(200, body)
        with self.assertRaisesRegex(Rejected, "duplicate-json-key"):
            discover(src.policy, src.send)

    def test_download_rechecks_release_selection_and_bytes(self):
        src = Offline("windows")
        r = discover(src.policy, src.send)
        for change in (b"x" + src.content[1:], src.content[:-1], src.content + b"x"):
            src.overrides[src.asset_url] = Response(200, change)
            with self.assertRaises(Rejected):
                download_fixture(r, src.policy, src.send)
        with self.assertRaises(Rejected):
            verify_bytes(r, b"x" + src.content[1:])
        src.asset["digest"] = "sha256:" + "0" * 64
        with self.assertRaisesRegex(Rejected, "changed-offer"):
            download_fixture(r, src.policy, src.send)
        self.assertEqual(src.calls[-1][0], LIST)

    def test_cdn_is_same_contract_and_no_bearer_reused(self):
        src = Offline("android")
        r = discover(src.policy, src.send)
        trusted = "https://release-assets.githubusercontent.com/temporary?fixture=1"
        src.overrides[src.asset_url] = Response(302, b"", trusted)
        src.overrides[trusted] = Response(200, src.content)
        self.assertEqual(download_fixture(r, src.policy, src.send), src.content)
        self.assertEqual(src.calls[-1][0], trusted)
        self.assertNotIn("Authorization", src.calls[-1][1])
        self.assertNotIn("X-GitHub-Api-Version", src.calls[-1][1])
        src.overrides[src.asset_url] = Response(302, b"", "https://release-assets.githubusercontent.com.example.invalid/x")
        with self.assertRaisesRegex(Rejected, "unsafe-redirect"):
            download_fixture(r, src.policy, src.send)

if __name__ == "__main__":
    unittest.main()
