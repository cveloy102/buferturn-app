"""Pairing is a one-use capability, not a second shared clipboard bearer."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from aiohttp.test_utils import TestClient, TestServer
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from protocol.make_pairing import vectors
from server.pairing import (auth_digest, invite_token, issue, pair_token, space_id, split_code, url64)
from server.relay import make_app
from server.store import Denied, INVITE_TTL_MS, MAX_DEVICES, Store
from server.tests.devices import activate, new_pair

PUBLIC = json.loads((Path(__file__).resolve().parents[2] / "protocol/pairing-v2.json").read_text())
INDEX = "/v1/clips"
DEVICE = "/v1/device"


def bearer(token):
    return {"Authorization": "Bearer " + token}


def aes(code):
    return AESGCM(hashlib.sha256(b"clipturn/enc/v1:" + split_code(code, "dt2")[0]).digest())


class Pairing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = 1800000000000
        self.store = Store(Path(tmp.name) / "test.sqlite", lambda: self.now)
        self.room = issue(3)
        self.store.allow(self.room.space, self.room.invitations)

    def test_public_interop_vector_matches_derivation_but_cannot_be_authorized(self):
        self.assertEqual(vectors(), PUBLIC)
        self.assertEqual(invite_token(PUBLIC["invitationCode"]), PUBLIC["invitationBearer"])
        self.assertEqual(pair_token(PUBLIC["deviceCode"]), PUBLIC["deviceBearer"])
        self.assertEqual(auth_digest(PUBLIC["deviceBearer"]), PUBLIC["deviceDigestHex"])
        self.assertEqual(space_id(split_code(PUBLIC["invitationCode"])[0]), PUBLIC["spaceIdHex"])
        with self.assertRaises(ValueError):
            self.store.allow(PUBLIC["spaceIdHex"], [PUBLIC["invitationDigestHex"]])
        with self.assertRaises(ValueError):
            self.store.allow(self.room.space, [PUBLIC["invitationDigestHex"]])
        with self.assertRaises(Denied):
            self.store.claim(self.room.invitations[0], PUBLIC["deviceDigestHex"])
        for bad in ("ct1." + url64(bytes(range(32))), PUBLIC["invitationCode"] + "=",
                    PUBLIC["invitationCode"][:-1] + "B", PUBLIC["deviceCode"]):
            with self.assertRaises(ValueError):
                invite_token(bad)

    def test_only_one_device_wins_a_simultaneous_claim(self):
        creds = [new_pair(self.room.codes[0]) for _ in range(8)]

        def claim(cred):
            try:
                return self.store.claim(self.room.invitations[0], cred[1])
            except Denied:
                return 401

        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(claim, creds))
        self.assertEqual(sorted(outcomes), [201] + [401] * 7)
        winner = creds[outcomes.index(201)]
        self.assertEqual(claim(winner), 204)
        self.assertEqual(self.store.devices(self.room.space), [(winner[1], self.now)])
        self.assertEqual(self.store.revoke(winner[1]), 1)
        self.assertEqual(claim(winner), 401)
        self.assertEqual(self.store.devices(self.room.space), [])
        with self.assertRaises(Denied):
            self.store.claim(self.room.invitations[1], winner[1])
        with self.assertRaises(ValueError):
            self.store.allow(self.room.space, [self.room.invitations[0]])

    def test_expiry_pending_revocation_and_operator_only_additional_invites(self):
        _, active = activate(self.store, self.room.codes[0])
        self.assertEqual(self.store.revoke(self.room.invitations[1]), 1)
        with self.assertRaises(Denied):
            activate(self.store, self.room.codes[1])
        self.now += INVITE_TTL_MS
        with self.assertRaises(Denied):
            activate(self.store, self.room.codes[2])
        self.store.purge()
        self.assertEqual(self.store.snapshot(active), [])
        with self.assertRaises(ValueError):
            self.store.allow(self.room.space, [self.room.invitations[2]])
        additional = issue(1, previous_code=self.room.codes[0])
        self.assertEqual(additional.space, self.room.space)
        with self.assertRaises(Denied):
            activate(self.store, additional.codes[0])
        self.store.allow(additional.space, additional.invitations)
        _, other = activate(self.store, additional.codes[0])
        self.assertNotEqual(active, other)

    def test_rotation_and_failed_operations_are_atomic(self):
        old_code, old = activate(self.store, self.room.codes[0])
        _, peer = activate(self.store, self.room.codes[1])
        item = str(uuid4())
        sealed = bytes(12) + aes(old_code).encrypt(bytes(12), b"\x01synthetic",
                                                  ("clipturn/v1/" + item).encode())
        self.store.put(old, item, sealed)
        fresh = issue(2)
        with self.assertRaises(ValueError):
            self.store.rotate(self.room.space, self.room.space, fresh.invitations)
        with self.assertRaises(ValueError):
            self.store.rotate(self.room.space, fresh.space, [fresh.invitations[0], self.room.invitations[2]])
        self.assertEqual(self.store.get(peer, item), sealed)
        self.store.rotate(self.room.space, fresh.space, fresh.invitations)
        for inactive in (old, peer):
            with self.assertRaises(Denied):
                self.store.snapshot(inactive)
            with self.assertRaises(Denied):
                self.store.put(inactive, item, sealed)
        for code in self.room.codes:
            with self.assertRaises(Denied):
                activate(self.store, code)
        with self.assertRaises(ValueError):
            self.store.allow(self.room.space, issue(1).invitations)
        new_code, new = activate(self.store, fresh.codes[0])
        self.assertEqual(self.store.snapshot(new), [])
        self.assertIsNone(self.store.get(new, item))
        self.assertNotEqual(split_code(new_code, "dt2")[0], split_code(old_code, "dt2")[0])
        with self.assertRaises(InvalidTag):
            aes(new_code).decrypt(sealed[:12], sealed[12:], ("clipturn/v1/" + item).encode())

    def test_pending_budget_counts_active_devices_once_and_no_reuse_across_rooms(self):
        full = issue(MAX_DEVICES)
        self.store.allow(full.space, full.invitations)
        _, device = activate(self.store, full.codes[0])
        one = issue(1)
        with self.assertRaises(ValueError):
            self.store.allow(full.space, one.invitations)
        with self.assertRaises(Denied):
            self.store.claim(self.room.invitations[0], device)
        self.store.revoke(device)
        self.store.allow(full.space, one.invitations)


class WirePairing(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "test.sqlite")
        self.room = issue(3)
        self.store.allow(self.room.space, self.room.invitations)
        self.client = TestClient(TestServer(make_app(self.store), host="127.0.0.1"))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def request(self, method, path, status, token, body=None):
        async with self.client.request(method, path, data=body, headers=bearer(token),
                                       allow_redirects=False) as response:
            self.assertEqual(response.status, status)
            self.assertEqual(response.headers.get("Cache-Control"), "no-store")
            return await response.read()

    async def test_old_code_cannot_authorize_claim_revoke_or_replay(self):
        first, second = self.room.codes[:2]
        a, a_digest = new_pair(first)
        b, b_digest = new_pair(second)
        old = url64(hashlib.sha256(b"clipturn/auth/v1:" + split_code(first)[0]).digest())
        claim = invite_token(first)
        auth_a = pair_token(a)
        auth_b = pair_token(b)
        for denied in (old, claim, auth_a, auth_b):
            await self.request("GET", INDEX, 401, denied)
        for denied in (old, auth_a):
            await self.request("PUT", DEVICE, 401, denied, a_digest.encode())
        await self.request("PUT", DEVICE, 201, claim, a_digest.encode())
        await self.request("PUT", DEVICE, 204, claim, a_digest.encode())
        await self.request("PUT", DEVICE, 401, claim, b_digest.encode())
        await self.request("PUT", DEVICE, 201, invite_token(second), b_digest.encode())
        self.assertNotEqual(auth_a, auth_b)
        await self.request("DELETE", DEVICE, 405, auth_a)
        await self.request("PUT", DEVICE, 401, auth_a, b_digest.encode())
        item = str(uuid4())
        path = INDEX + "/" + item
        payload = b"\x01synthetic \xf0\x9f\x94\x90"
        aad = ("clipturn/v1/" + item).encode()
        nonce = bytes(range(12))
        sealed = nonce + aes(a).encrypt(nonce, payload, aad)
        await self.request("PUT", path, 201, auth_a, sealed)
        received = await self.request("GET", path, 200, auth_b)
        self.assertEqual(aes(b).decrypt(received[:12], received[12:], aad), payload)
        self.store.revoke(a_digest)
        for denied in (old, claim, auth_a):
            await self.request("GET", path, 401, denied)
            await self.request("DELETE", path, 401, denied)
            await self.request("PUT", path, 401, denied, sealed)
        await self.request("PUT", DEVICE, 401, claim, a_digest.encode())
        await self.request("PUT", DEVICE, 401, claim, new_pair(first)[1].encode())
        self.assertEqual(await self.request("GET", path, 200, auth_b), sealed)
        fresh = issue(1)
        self.store.rotate(self.room.space, fresh.space, fresh.invitations)
        await self.request("GET", path, 401, auth_b)
        await self.request("PUT", DEVICE, 401, invite_token(second), b_digest.encode())
        new_code, new_digest = new_pair(fresh.codes[0])
        await self.request("PUT", DEVICE, 201, invite_token(fresh.codes[0]), new_digest.encode())
        await self.request("GET", path, 404, pair_token(new_code))

    async def test_malformed_claim_does_not_consume_invite(self):
        token = invite_token(self.room.codes[0])
        for bad in (b"0" * 63, b"0" * 65, b"A" * 64, b"\x00" * 64):
            await self.request("PUT", DEVICE, 400, token, bad)
        await self.request("PUT", DEVICE, 415, token, "not binary")
        async def chunks():
            yield b"3" * 64
            yield b"4"
        await self.request("PUT", DEVICE, 400, token, chunks())
        await self.request("PUT", DEVICE, 201, token, new_pair(self.room.codes[0])[1].encode())
