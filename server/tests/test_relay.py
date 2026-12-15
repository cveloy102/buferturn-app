"""Relay behaviour over real loopback sockets. No system clipboards are used."""
import asyncio
import base64
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from aiohttp.test_utils import TestClient, TestServer
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from protocol.make_vectors import vectors
from server import __main__ as cli
from server.pairing import auth_digest, issue, pair_token, url64
from server.tests.devices import activate, new_pair, provision
from server.relay import make_app
from server.store import Denied, MAX_AGE_MS, MAX_BYTES, MAX_ENVELOPE, MAX_ITEMS, Store

FIXTURE = json.loads((Path(__file__).resolve().parents[2] / "protocol/vectors.json").read_text())
INDEX = "/v1/clips"
TYPE = "application/octet-stream"


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def derive(code):
    raw = base64.urlsafe_b64decode(code[4:] + "=")
    return url64(hashlib.sha256(b"clipturn/auth/v1:" + raw).digest())


class Provisioning(unittest.TestCase):
    def test_vectors_and_domain_separation(self):
        self.assertEqual(vectors(), FIXTURE)
        self.assertEqual(derive(FIXTURE["pairingCode"]), FIXTURE["token"])
        self.assertEqual(auth_digest(FIXTURE["token"]), FIXTURE["authDigestHex"])
        self.assertNotEqual(new_pair(), new_pair())
        for row in FIXTURE["items"]:
            env = base64.b64decode(row["envelopeBase64"])
            cipher = AESGCM(bytes.fromhex(FIXTURE["encryptionKeyHex"]))
            aad = b"clipturn/v1/" + row["id"].encode()
            self.assertEqual(cipher.decrypt(env[:12], env[12:], aad),
                             bytes([row["kind"]]) + base64.b64decode(row["payloadBase64"]))
            with self.assertRaises(InvalidTag):
                cipher.decrypt(env[:12], env[12:], aad + b"x")
            with self.assertRaises(InvalidTag):
                cipher.decrypt(env[:12], env[12:-1] + bytes([env[-1] ^ 1]), aad)

    def test_cli_allow_revoke_and_persistence(self):
        bundle = issue(2)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "temporary.db"

            def run(command, *args):
                with patch("server.__main__.os.umask"), patch("sys.argv", [
                        "server", command, "--db", str(path), *args]):
                    cli.main()

            run("allow", bundle.space, *bundle.invitations)
            db = Store(path)
            code, digest = activate(db, bundle.codes[0])
            item = FIXTURE["items"][0]
            db.put(digest, item["id"], base64.b64decode(item["envelopeBase64"]))
            self.assertEqual(len(Store(path).snapshot(digest)), 1)
            raw = path.read_bytes()
            for value in ("pairingCode", "token", "encryptionKeyHex"):
                self.assertNotIn(FIXTURE[value].encode(), raw)
            self.assertNotIn(base64.b64decode(item["payloadBase64"]), raw)
            self.assertNotIn(pair_token(code).encode(), raw)
            self.assertNotIn(bundle.codes[0].encode(), raw)
            self.assertNotIn(code.encode(), raw)
            run("revoke", digest)
            with self.assertRaises(Denied):
                db.snapshot(digest)
            _, peer = activate(db, bundle.codes[1])
            self.assertEqual(len(db.snapshot(peer)), 1)

    def test_do_not_modify_unrelated_database(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "not-buferturn.db"
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE unrelated (value TEXT)")
            db.close()
            before = path.read_bytes()
            with self.assertRaises(ValueError):
                Store(path)
            self.assertEqual(path.read_bytes(), before)


class Relay(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.clock = 1_800_000_000_000
        self.db = Store(Path(self.temp.name) / "data.sqlite", lambda: self.clock)
        code, self.space = provision(self.db)
        self.headers = auth(pair_token(code))
        self.client = TestClient(TestServer(make_app(self.db), host="127.0.0.1"))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.url = INDEX + "/" + FIXTURE["items"][0]["id"]
        self.body = base64.b64decode(FIXTURE["items"][0]["envelopeBase64"])

    async def request(self, method, url, status, *, headers=None, **kwargs):
        if isinstance(kwargs.get("data"), bytes) and len(kwargs["data"]) > 1024 * 1024:
            kwargs["data"] = io.BytesIO(kwargs["data"])
        response = await self.client.request(method, url, headers=headers if headers is not None
                                             else self.headers, allow_redirects=False, **kwargs)
        self.assertEqual(response.status, status)
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        await response.read()
        return response

    async def rows(self, headers=None):
        response = await self.request("GET", INDEX, 200, headers=headers)
        return (await response.json())["items"]

    async def test_roundtrip_retries_and_delete(self):
        self.assertEqual(await self.rows(), [])
        expected = []
        for row in FIXTURE["items"]:
            url = INDEX + "/" + row["id"]
            body = base64.b64decode(row["envelopeBase64"])
            await self.request("PUT", url, 201, data=body)
            expected.insert(0, {"id": row["id"], "size": len(body), "createdAt": self.clock})
            self.clock += 1000
            await self.request("PUT", url, 204, data=body)
            await self.request("PUT", url, 409, data=body[:-1] + b"!")
            result = await self.request("GET", url, 200)
            self.assertEqual(result.content_type, TYPE)
            self.assertEqual(await result.read(), body)
        self.assertEqual(await self.rows(), expected)
        await self.request("DELETE", self.url, 204)
        await self.request("DELETE", self.url, 204)
        await self.request("GET", self.url, 404)
        self.assertEqual(await self.rows(), expected[:1])

    async def test_unknown_and_revoked_space(self):
        for headers in ({}, auth("bad"), auth("A" * 43), auth(FIXTURE["pairingCode"]),
                        [("Authorization", self.headers["Authorization"])] * 2):
            await self.request("GET", INDEX, 401, headers=headers)
            await self.request("PUT", self.url, 401, headers=headers, data=self.body)
        self.assertEqual(await self.rows(), [])
        await self.request("PUT", self.url, 201, data=self.body)
        self.db.revoke(self.space)
        await self.request("GET", self.url, 401)
        await self.request("GET", INDEX, 401)
        await self.request("DELETE", self.url, 401)
        await self.request("PUT", self.url, 401, data=self.body)

    async def test_namespaces_are_isolated(self):
        code, _ = provision(self.db)
        other = auth(pair_token(code))
        await self.request("PUT", self.url, 201, data=self.body)
        self.assertEqual(await self.rows(other), [])
        await self.request("GET", self.url, 404, headers=other)
        await self.request("PUT", self.url, 201, data=self.body[::-1], headers=other)
        await self.request("DELETE", self.url, 204, headers=other)
        self.assertEqual(await self.rows(other), [])
        self.assertEqual(await (await self.request("GET", self.url, 200)).read(), self.body)

    async def test_media_bounds_and_invalid_ids(self):
        for value in ["bad", "foo..bar", str(uuid4()).upper(), "0" * 36,
                      "00112233-4455-1677-8899-aabbccddee00"]:
            await self.request("PUT", INDEX + "/" + value, 400, data=self.body)
        await self.request("GET", INDEX + "?token=bad", 400)
        await self.request("POST", INDEX, 405)
        await self.request("PUT", self.url, 415, data="abc")
        await self.request("PUT", self.url, 400, data=b"x" * 29)
        await self.request("PUT", self.url, 400, data=self.body,
                           headers={**self.headers, "Content-Encoding": "gzip"})
        await self.request("PUT", self.url, 413, data=b"x" * (MAX_ENVELOPE + 1))

        async def chunks():
            for _ in range(6):
                yield b"x" * 1_000_000

        await self.request("PUT", self.url, 413, data=chunks())
        self.assertEqual(await self.rows(), [])
        await self.request("PUT", self.url, 201, data=b"x" * 30)
        await self.request("PUT", INDEX + "/" + str(uuid4()), 201, data=b"y" * MAX_ENVELOPE)
        self.assertEqual([it["size"] for it in await self.rows()], [MAX_ENVELOPE, 30])

    async def test_expiry_with_no_new_writes(self):
        await self.request("PUT", self.url, 201, data=self.body)
        self.clock += MAX_AGE_MS - 1
        await self.request("GET", self.url, 200)
        self.clock += 1
        await self.request("GET", self.url, 404)
        self.assertEqual(await self.rows(), [])
        self.db.purge()
        conn = sqlite3.connect(self.db.path)
        self.addCleanup(conn.close)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM clips").fetchone()[0], 0)

    async def test_count_quota_and_tied_timestamps(self):
        ids = [str(uuid4()) for _ in range(MAX_ITEMS + 3)]
        for item_id in ids:
            await self.request("PUT", INDEX + "/" + item_id, 201, data=self.body)
        self.assertEqual([it["id"] for it in await self.rows()], ids[::-1][:MAX_ITEMS])
        await self.request("GET", INDEX + "/" + ids[0], 404)

    async def test_space_quota_at_exact_boundary(self):
        part = MAX_BYTES // 5
        for _ in range(5):
            await self.request("PUT", INDEX + "/" + str(uuid4()), 201, data=b"z" * part)
        self.assertEqual(sum(it["size"] for it in await self.rows()), MAX_BYTES)
        await self.request("PUT", self.url, 201, data=self.body)
        self.assertEqual(sum(it["size"] for it in await self.rows()), MAX_BYTES - part + len(self.body))

    async def test_simultaneous_identical_requests(self):
        results = await asyncio.gather(*[
            self.client.put(self.url, data=self.body, headers=self.headers) for _ in range(6)])
        self.assertEqual(sorted(r.status for r in results), [201] + [204] * 5)
        for response in results:
            response.release()
        self.assertEqual(len(await self.rows()), 1)
