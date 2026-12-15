"""HTTP endpoint intended to run behind a same-host HTTPS reverse proxy."""
import asyncio
from contextlib import suppress
import re
import logging
import sqlite3
import time

from aiohttp import web

from .pairing import auth_digest
from .store import Denied, MAX_ENVELOPE, OVERHEAD, Store

AUTH = re.compile(r"Bearer ([a-zA-Z0-9_-]{43})")
ITEM = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
SPACE = web.RequestKey("space", str)
STORE = web.AppKey("store", Store)
SLOTS = web.AppKey("slots", asyncio.Semaphore)
NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


class RequestBudget:
    """Single-process, constant memory. Never trust a client-supplied forwarding header.

    A burst accommodates all four devices refreshing full histories together.
    Use a trusted reverse proxy for peer-based connection/bandwidth controls.
    """
    def __init__(self, burst=600, rate=60, clock=time.monotonic):
        self.burst = self.available = burst
        self.rate = rate
        self.clock = clock
        self.last = clock()

    def take(self):
        now = self.clock()
        self.available = min(self.burst, self.available + (now - self.last) * self.rate)
        self.last = now
        if self.available < 1:
            return False
        self.available -= 1
        return True


BUDGET = web.AppKey("request_budget", RequestBudget)


def reject(status):
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else {}
    if status in (429, 503):
        headers["Retry-After"] = "1"
    result = web.Response(status=status, headers=headers)
    result.force_close()
    return result


@web.middleware
async def guard(request, handler):
    # No public registration, auth by URL, cookies, or content-encoded uploads.
    auth = request.headers.getall("Authorization", [])
    match = AUTH.fullmatch(auth[0]) if len(auth) == 1 else None
    if not request.app[BUDGET].take():
        reply = reject(429)
    elif not match:
        reply = reject(401)
    elif request.query_string or "Content-Encoding" in request.headers:
        reply = reject(400)
    elif request.method != "PUT" and (request.content_length or "Transfer-Encoding" in request.headers):
        reply = reject(400)
    elif request.app[SLOTS].locked():
        reply = reject(503)
    else:
        request[SPACE] = auth_digest(match[1])
        try:
            async with request.app[SLOTS]:
                reply = await handler(request)
        except Denied:
            reply = reject(401)
        except web.HTTPException as exc:
            reply = reject(exc.status)
        except TimeoutError:
            reply = reject(408)
        except sqlite3.Error:
            reply = reject(503)
    if not reply.prepared:
        reply.headers.update(NO_STORE)
    return reply


async def claim(request):
    if (request.content_type != "application/octet-stream" or
            len(request.headers.getall("Content-Type", [])) != 1):
        return reject(415)
    if request.content_length not in (None, 64):
        return reject(400)
    async with asyncio.timeout(5):
        body = await read_claim(request)
    if not re.fullmatch(rb"[0-9a-f]{64}", body):
        return reject(400)
    status = await asyncio.to_thread(request.app[STORE].claim, request[SPACE], body.decode("ascii"))
    return web.Response(status=status)


async def read_claim(request):
    # Bound chunked transfer as tightly as a fixed-length request.
    data = bytearray()
    while len(data) <= 64:
        chunk = await request.content.read(65 - len(data))
        if not chunk:
            break
        data.extend(chunk)
    return data


async def snapshot(request):
    rows = await asyncio.to_thread(request.app[STORE].snapshot, request[SPACE])
    return web.json_response({"items": rows})


async def item(request):
    db, space, item_id = request.app[STORE], request[SPACE], request.match_info["item"]
    if not ITEM.fullmatch(item_id):
        return reject(400)
    if request.method == "GET":
        envelope = await asyncio.to_thread(db.get, space, item_id)
        if envelope is None:
            return reject(404)
        # Keep the concurrency permit until the last byte drains, not just
        # until the SQLite lookup ends. A slow reader cannot pin an extra
        # 5 MiB buffer per open connection indefinitely.
        response = web.StreamResponse(headers=NO_STORE)
        response.content_type = "application/octet-stream"
        response.content_length = len(envelope)
        try:
            async with asyncio.timeout(30):
                await response.prepare(request)
                await response.write(envelope)
                await response.write_eof()
        except (ConnectionError, TimeoutError):
            if request.transport is not None:
                request.transport.abort()  # A second HTTP response would corrupt the stream.
        return response

    if request.method == "DELETE":
        await asyncio.to_thread(db.delete, space, item_id)
        return web.Response(status=204)

    await asyncio.to_thread(db.check, space)  # reject unknown spaces before reading uploads
    if request.content_type != "application/octet-stream" or len(request.headers.getall("Content-Type", [])) != 1:
        return reject(415)
    if (request.content_length or 0) > MAX_ENVELOPE:
        return reject(413)
    async with asyncio.timeout(30):
        envelope = await request.read()  # bounded for chunked bodies too
    if len(envelope) > MAX_ENVELOPE:
        return reject(413)
    if len(envelope) <= OVERHEAD:
        return reject(400)
    status = await asyncio.to_thread(db.put, space, item_id, envelope)
    return web.Response(status=status)


async def garbage_collection(app):
    async def periodic():
        while True:
            await asyncio.sleep(15 * 60)
            with suppress(sqlite3.OperationalError):  # busy DB: retry next tick
                await asyncio.to_thread(app[STORE].purge)

    task = asyncio.create_task(periodic())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


def make_app(store, *, request_budget=None):
    # aiohttp's low-level parser may log parts of a malformed request *before*
    # our middleware sees it. Never send those headers to journald.
    protocol_logger = logging.Logger("buferturn.http")
    protocol_logger.addHandler(logging.NullHandler())
    app = web.Application(middlewares=[guard], client_max_size=MAX_ENVELOPE + 1,
                          handler_args={"auto_decompress": False, "lingering_time": 0.0,
                                        "logger": protocol_logger, "access_log": None})
    app[STORE] = store
    app[BUDGET] = request_budget or RequestBudget()
    app[SLOTS] = asyncio.Semaphore(8)
    app.cleanup_ctx.append(garbage_collection)
    app.router.add_put("/v1/device", claim)
    app.router.add_get("/v1/clips", snapshot, allow_head=False)
    for method in ("GET", "DELETE", "PUT"):
        app.router.add_route(method, "/v1/clips/{item}", item)
    return app
