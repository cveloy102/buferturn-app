"""1.0 readiness: concurrency, revocation, capacity, operator mistakes and HTTPS trust."""
import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import sqlite3
import ssl
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from aiohttp.test_utils import TestClient, TestServer

from server import __main__ as cli
from server.check import destination, probe
from server.pairing import pair_token, PUBLIC_TEST_DIGEST
from server.tests.devices import new_pair, provision
from server.relay import make_app, RequestBudget, SLOTS
from server.store import Store, MAX_AGE_MS, MAX_ITEMS
from server.tests.loopback import loopback

INDEX = "/v1/clips"
BODY = os.urandom(96)  # opaque synthetic payload: the relay cannot validate AES-GCM


class Readiness(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "база #1 ?.sqlite"
        self.now = 1800000000000
        self.store = Store(self.db_path, lambda: self.now)
        self.code, self.space = provision(self.store)

    def test_no_resurrected_expired_items_after_restart(self):
        uid = str(uuid4())
        self.store.put(self.space, uid, BODY)
        self.now += MAX_AGE_MS - 1
        self.assertEqual(self.store.put(self.space, uid, BODY), 204)
        self.now += 1
        restarted = Store(self.db_path, lambda: self.now)
        self.assertIsNone(restarted.get(self.space, uid))
        self.now -= MAX_AGE_MS  # expired bytes were removed, not merely hidden
        self.assertEqual(restarted.snapshot(self.space), [])

    def test_digest_and_terminal_errors_never_echo_an_accidental_code(self):
        output = io.StringIO()
        with redirect_stderr(output), redirect_stdout(output):
            with self.assertRaises(argparse.ArgumentTypeError):
                cli.verify_digest(self.code)
            for args in (["pair"], ["allow", "--db", str(self.db_path), self.space, PUBLIC_TEST_DIGEST],
                         ["allow", "--db", str(self.db_path), self.space, self.code],
                         ["check", "http://example.invalid"]):
                with self.subTest(command=args[0]), patch("sys.argv", ["server", *args]), \
                        patch("server.__main__.os.umask"), self.assertRaises(SystemExit):
                    cli.main()
        self.assertNotIn("ct2.", output.getvalue())
        self.assertNotIn("dt2.", output.getvalue())

    def test_no_symlinks_missing_runtime_database_or_future_schema(self):
        link = self.db_path.with_name("link.sqlite")
        link.symlink_to(self.db_path)
        with self.assertRaises(ValueError):
            Store(link)
        db = sqlite3.connect(self.db_path)
        db.execute("PRAGMA user_version=999")
        db.close()
        before = self.db_path.read_bytes()
        with self.assertRaises(ValueError):
            Store(self.db_path)
        self.assertEqual(before, self.db_path.read_bytes())
        self.db_path.rename(self.db_path.with_name("archived.sqlite"))
        with self.assertRaises(sqlite3.OperationalError):
            self.store.snapshot(self.space)
        self.assertFalse(self.db_path.exists())

    def test_reject_nonempty_legacy_database_without_changing_bytes(self):
        uid = str(uuid4())
        self.store.put(self.space, uid, BODY)
        db = sqlite3.connect(self.db_path)
        db.execute("PRAGMA user_version=0")
        db.close()
        before = self.db_path.read_bytes()
        with self.assertRaises(ValueError):
            Store(self.db_path)
        self.assertEqual(before, self.db_path.read_bytes())

    def test_concurrent_writers_do_not_overrun_quota_or_cross_spaces(self):
        _, other = provision(self.store)
        item_id = str(uuid4())
        self.store.put(other, item_id, BODY)
        ids = [str(uuid4()) for _ in range(MAX_ITEMS + 14)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(lambda i: self.store.put(self.space, i, BODY), ids))
        self.assertEqual(outcomes, [201] * len(ids))
        rows = self.store.snapshot(self.space)
        self.assertEqual(len({r['id'] for r in rows}), MAX_ITEMS)
        self.assertTrue(all(r["id"] in ids for r in rows))
        self.assertEqual(self.store.get(other, item_id), BODY)
        self.assertEqual(len(self.store.snapshot(other)), 1)

    def test_untrusted_or_ambiguous_destinations_and_noncanonical_secrets(self):
        for url in ("http://example.org", "https://a@b", "https://a:0", "https://a?",
                    "https://a#", "https://a/..", "https://a/%2e", "https://a//x",
                    "https://a\\b", "https://\nexample.org", "https://a/path?a=b"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                destination(url)
        self.assertEqual(destination("https://[::1]:9443/bufer/"), ("::1", 9443, "/bufer/v1/clips"))
        for code in (self.code + "=", self.code[:-1] + "B", self.code.upper(), "", "ct1." + "a" * 42):
            with self.assertRaises(ValueError):
                pair_token(code)


class Live(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Store(Path(tmp.name) / "test.sqlite")
        code, self.space = provision(self.db)
        self.headers = {"Authorization": "Bearer " + pair_token(code)}
        self.now = 10
        self.app = make_app(self.db, request_budget=RequestBudget(8, 2, lambda: self.now))
        self.client = TestClient(TestServer(self.app, host="127.0.0.1"))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.url = INDEX + "/" + str(uuid4())

    async def test_conflicting_writers_have_one_winner_and_one_response_per_retry(self):
        values = [BODY, BODY[::-1]] * 3
        responses = await asyncio.gather(*[
            self.client.put(self.url, data=value, headers=self.headers) for value in values])
        self.assertEqual(sorted(r.status for r in responses), [201, 204, 204, 409, 409, 409])
        winner = next(i for i, response in enumerate(responses) if response.status == 201)
        for response in responses:
            response.release()
        async with self.client.get(self.url, headers=self.headers) as result:
            self.assertEqual(await result.read(), values[winner])

    async def test_revoke_after_upload_started_prevents_partial_or_late_insert(self):
        entered = asyncio.Event()
        resume = asyncio.Event()
        original = self.db.check
        loop = asyncio.get_running_loop()

        def observed(space):
            original(space)
            loop.call_soon_threadsafe(entered.set)

        async def chunks():
            yield BODY[:32]
            await resume.wait()
            yield BODY[32:]

        with patch.object(self.db, "check", observed):
            task = asyncio.ensure_future(self.client.put(self.url, headers=self.headers, data=chunks()))
            try:
                await asyncio.wait_for(entered.wait(), 3)
                self.db.revoke(self.space)
            finally:
                resume.set()
            result = await asyncio.wait_for(task, 4)
            self.assertEqual(result.status, 401)
            result.release()
        with sqlite3.connect(self.db.path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM clips").fetchone()[0], 0)
        conn.close()

    async def test_budget_includes_invalid_requests_and_recovers_without_growing_state(self):
        for _ in range(8):
            async with self.client.get(INDEX) as result:
                self.assertEqual(result.status, 401)
        async with self.client.get(INDEX, headers=self.headers) as result:
            self.assertEqual(result.status, 429)
            self.assertEqual(result.headers["Retry-After"], "1")
            self.assertEqual(result.headers["Cache-Control"], "no-store")
        self.now += 0.5
        async with self.client.get(INDEX, headers=self.headers) as result:
            self.assertEqual(result.status, 200)

    async def test_overload_and_sqlite_errors_are_redacted_and_recoverable(self):
        semaphore = self.app[SLOTS]
        held = 0
        while not semaphore.locked():
            await semaphore.acquire()
            held += 1
        async with self.client.get(INDEX, headers=self.headers) as result:
            self.assertEqual(result.status, 503)
        for _ in range(held):
            semaphore.release()
        with patch.object(self.db, "snapshot", side_effect=sqlite3.OperationalError("private-path")):
            async with self.client.get(INDEX, headers=self.headers) as result:
                self.assertEqual(result.status, 503)
                self.assertEqual(await result.read(), b"")
        async with self.client.get(INDEX, headers=self.headers) as result:
            self.assertEqual(result.status, 200)

    async def test_reject_ambiguous_upload_and_delete_body_before_mutation(self):
        duplicate = list(self.headers.items()) + [("Content-Type", "application/octet-stream")] * 2
        async with self.client.put(self.url, data=BODY, headers=duplicate) as result:
            self.assertIn(result.status, (400, 415))  # parser or application rejects duplicates
        async with self.client.put(self.url, data=BODY, headers=self.headers) as result:
            self.assertEqual(result.status, 201)
        async with self.client.delete(self.url, data=b"x", headers=self.headers) as result:
            self.assertEqual(result.status, 400)
        self.assertEqual(len(self.db.snapshot(self.space)), 1)

    async def test_https_probe_requires_trust_and_an_allowed_code(self):
        async with loopback() as environment:
            url, code = environment["BUFERTEST_URL"], environment["BUFERTEST_CODE"]
            trusted = ssl.create_default_context(cafile=environment["SSL_CERT_FILE"])
            # A rejected test CA is expected; avoid asyncio's server-side
            # debug traceback for the same intentional failed handshake.
            loop = asyncio.get_running_loop()
            debug = loop.get_debug()
            try:
                loop.set_debug(False)
                with self.assertRaises(ssl.SSLCertVerificationError):
                    await asyncio.to_thread(probe, url, code)
            finally:
                loop.set_debug(debug)
            self.assertEqual(await asyncio.to_thread(probe, url, code, context=trusted), 200)
            wrong, _ = new_pair()
            self.assertEqual(await asyncio.to_thread(probe, url, wrong, context=trusted), 401)
