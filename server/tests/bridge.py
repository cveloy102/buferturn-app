"""Roundtrip text and PNG between the real Linux client and another native core.

Usage from repository root (install requirements-test.txt and Pillow):
    python3 -m server.tests.bridge bash apps/android/tests/run.sh
The child must implement BUFERTEST_BRIDGE=1. It must read both existing items,
assert their content against protocol/vectors.json, and upload two new items.
"""
import asyncio
import base64
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

from .loopback import loopback

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "apps" / "linux"))
from sync import Clip, SyncClient  # noqa: E402 (the shipping Linux protocol adapter)


async def bridge(command):
    fixture = json.loads((ROOT / "protocol/vectors.json").read_text())
    payloads = {row["kind"]: base64.b64decode(row["payloadBase64"]) for row in fixture["items"]}
    async with loopback() as environment:
        environment["BUFERTEST_BRIDGE"] = "1"
        peer = environment.pop("BUFERTEST_PEER")
        with patch.dict(os.environ, environment):
            linux = SyncClient(environment["BUFERTEST_URL"], peer)
            sent = set()
            for kind, data in payloads.items():
                sent.add(await asyncio.to_thread(linux.put, Clip(kind, data)))
            process = await asyncio.create_subprocess_exec(*command)
            try:
                status = await asyncio.wait_for(process.wait(), timeout=300)
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
            if status:
                return status

            rows = await asyncio.to_thread(linux.list_items)
            if len(rows) != 4 or not sent.issubset({row.id for row in rows}):
                raise AssertionError("Expected two original plus two newly encrypted clips")
            received = {}
            for row in rows:
                if row.id not in sent:
                    item = await asyncio.to_thread(linux.get, row)
                    received[item.kind] = item.payload
                await asyncio.to_thread(linux.delete, row.id)
            if received != payloads or await asyncio.to_thread(linux.list_items):
                raise AssertionError("Cross-client data or deletion did not match")
    print("Bridge: Linux → native core → Linux, encrypted text + PNG and cleanup passed.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("Usage: python3 -m server.tests.bridge <test-program> [args ...]")
    sys.exit(asyncio.run(bridge(sys.argv[1:])))
