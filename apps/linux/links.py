"""Recognize conservative browser links locally; never perform I/O while parsing."""
from ipaddress import IPv4Address, IPv6Address
import re
from urllib.parse import urlsplit

MAX_URL = 2048
MAX_LINKS = 8
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.ASCII | re.I)
AUTHORITY = re.compile(r"(?:[a-z0-9.-]+|\[[0-9a-f:.]+\])(?::[0-9]{1,5})?", re.ASCII | re.I)
CANDIDATE = re.compile(r"""(?<![A-Z0-9._%+:/\\-])https?://[^ \r\n<>"'\x60]+""", re.ASCII | re.I)
RAW_CONTROL = re.compile(r"[\x00-\x09\x0b\x0c\x0e-\x1f\x7f-\x9f]|\r(?!\n)")
URI_CHARS = re.compile(r"[A-Za-z0-9:/?#\[\]@!$&()*+,;=%._~\-]+")
INVALID_ESCAPE = re.compile(r"%(?![0-9a-f]{2})|%(?:[01][0-9a-f]|7f|5c)", re.ASCII | re.I)
PAIRS = {")": "(", "]": "[", "}": "{"}


def web_url(value):
    """Validate an exact URI and preserve its path, query and fragment byte-for-byte."""
    if (not isinstance(value, str) or not 1 <= len(value) <= MAX_URL
            or not URI_CHARS.fullmatch(value) or INVALID_ESCAPE.search(value)):
        return None
    try:
        split = urlsplit(value)
        if split.scheme not in ("http", "https") or not AUTHORITY.fullmatch(split.netloc):
            return None
        if split.port == 0 or "[" in split.path or "]" in split.path:
            return None
        if split.netloc.startswith("["):
            IPv6Address(split.hostname)
        else:
            host = split.hostname.rstrip(".")
            if split.hostname.endswith("..") or len(host) > 253 or not all(
                    LABEL.fullmatch(label) for label in host.split(".")):
                return None
            # Browsers may reinterpret short, octal, hexadecimal, or integer
            # forms as a different IPv4 host. Accept canonical dotted decimal only.
            if all(re.fullmatch(r"[0-9]+|0x[0-9a-f]*", part) for part in host.split(".")):
                IPv4Address(host)
        return split.scheme + value[value.index(":"):]
    except (ValueError, TypeError):
        return None


def _trim_end(value):
    """Drop prose punctuation and wrapping brackets, not balanced URI delimiters."""
    excess = {close: value.count(close) - value.count(opener) for close, opener in PAIRS.items()}
    end = len(value)
    while end:
        char = value[end - 1]
        if char in ".,;!":
            end -= 1
        elif excess.get(char, 0) > 0:
            end -= 1
            excess[char] -= 1
        else:
            break
    return value[:end]


def find_links(text):
    if RAW_CONTROL.search(text):
        return ()
    result = {}
    for match in CANDIDATE.finditer(text):
        # Do not silently open a truncated URL. At most a few wrapping characters
        # can accompany a maximum-length address.
        if match.end() - match.start() > MAX_URL + 16:
            continue
        if url := web_url(_trim_end(match.group())):
            result[url] = None
            if len(result) == MAX_LINKS:
                break
    return tuple(result)


def open_link(uri, opener):
    """Call the platform opener once after validation. Hide errors and addresses."""
    if url := web_url(uri):
        try:
            return bool(opener(url))
        except Exception:
            pass
    return False
