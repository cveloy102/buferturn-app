"""Read-only pairing check for a trusted terminal. Standard library only."""
import http.client
import json
import re
import ssl
from urllib.parse import urlsplit

from .pairing import pair_token


def destination(url: str):
    if not url.isascii() or any(not 33 <= ord(c) <= 126 for c in url):
        raise ValueError("Use an ASCII HTTPS address")
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or any(c in url for c in ("?", "#", "\\", "%")) or parsed.netloc.endswith(":")
            or parsed.port == 0 or ".." in parsed.hostname
            or not re.fullmatch(r"[a-zA-Z0-9._:-]+", parsed.hostname)
            or not re.fullmatch(r"(?:/[a-zA-Z0-9._~-]+)*/?", parsed.path)
            or set(parsed.path.split("/")).intersection({".", ".."})):
        raise ValueError("Invalid HTTPS address")
    return parsed.hostname, parsed.port or 443, parsed.path.rstrip("/") + "/v1/clips"


def probe(url: str, code: str | None = None, *, context=None) -> int:
    """No proxies, redirects, cookies, retries, or downloads of individual clips."""
    host, port, path = destination(url)
    headers = {"Authorization": "Bearer " + pair_token(code)} if code else {}
    conn = http.client.HTTPSConnection(host, port, timeout=10,
                                       context=context or ssl.create_default_context())
    try:
        conn.request("GET", path, headers=headers)
        reply = conn.getresponse()
        if not code and reply.status == 401 and reply.getheader("WWW-Authenticate") != "Bearer":
            raise ValueError("Missing challenge")
        if reply.status != 200:
            return reply.status
        data = reply.read(32769)
        if len(data) > 32768 or reply.getheader("Content-Encoding") is not None:
            raise ValueError("Unexpected index")
        content = json.loads(data)
        if not isinstance(content, dict) or not isinstance(content.get("items"), list):
            raise ValueError("No index")
        if len(content["items"]) > 50:
            raise ValueError("Oversized index")
        return reply.status
    finally:
        conn.close()
