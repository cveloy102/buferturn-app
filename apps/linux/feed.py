"""Visible-only group history; pure snapshot logic shared by GTK and fixture tests."""
from dataclasses import dataclass, field
from functools import cached_property
from io import BytesIO
import math
import time
from typing import Optional

from cryptography.exceptions import InvalidTag
from PIL import Image, UnidentifiedImageError

from sync import Clip, Item, MAX_AGE_MS, is_pairing_material
from links import find_links


class Schedule:
    """Single-shot timers use a monotonic clock. Reopening won't spam the relay."""
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.failures = 0
        self.earliest = self.due = clock()

    def request(self):
        self.due = max(self.earliest, self.clock())

    def delay_ms(self):
        return max(1, math.ceil((self.due - self.clock()) * 1000))

    def started(self):
        self.earliest = self.clock() + 1.5

    def complete(self, success):
        self.failures = 0 if success else min(2, self.failures + 1)
        self.due = self.clock() + (15 << self.failures)


@dataclass(frozen=True)
class Picture:
    width: int
    height: int
    size: tuple[int, int]
    pixels: bytes = field(repr=False)


def picture(clip, bounds=(164, 136)):
    """Decode and downsample on a worker; GTK only needs the small RGBA surface."""
    with Image.open(BytesIO(clip.payload), formats=["PNG"]) as source:
        w, h = source.size
        source.thumbnail(bounds, Image.Resampling.LANCZOS)
        rgba = source.convert("RGBA")
        return Picture(w, h, rgba.size, rgba.tobytes())


@dataclass(frozen=True)
class Entry:
    item: Item
    clip: Clip
    thumbnail: Optional[Picture] = field(default=None, repr=False, compare=False)
    links: tuple[str, ...] = field(default=(), repr=False, compare=False)


@dataclass(frozen=True)
class Snapshot:
    entries: tuple[Entry, ...] = ()
    unreadable: int = 0

    @cached_property
    def rows(self):
        # A given content is displayed once even if two devices pasted it.
        unique = {}
        for entry in self.entries:
            unique.setdefault(entry.clip, entry)
        return tuple(unique.values())

    def matching(self, clip):
        return tuple(entry.item.id for entry in self.entries if entry.clip == clip)

    def fresh(self, now):
        entries = tuple(e for e in self.entries if now - e.item.created_at < MAX_AGE_MS)
        return self if len(entries) == len(self.entries) else Snapshot(entries, self.unreadable)


def download(client, previous, cancelled, now):
    """Reuse immutable IDs only within this connection. Never expose a partial snapshot."""
    if cancelled():
        return None
    items = sorted(client.list_items(), key=lambda item: item.created_at, reverse=True)
    by_item = {entry.item: entry for entry in previous.entries}
    result = []
    skipped = 0
    for item in items:
        if cancelled():
            return None
        if now - item.created_at >= MAX_AGE_MS:
            continue
        if item.created_at > now + 5 * 60_000:
            skipped += 1
            continue
        if old := by_item.get(item):
            result.append(old)
            continue
        try:
            clip = client.get(item)
            if cancelled():
                return None
            if clip.kind == 1 and is_pairing_material(clip.payload):
                skipped += 1
                continue
            thumb = picture(clip) if clip.kind == 2 else None
            links = find_links(clip.payload.decode('utf-8')) if clip.kind == 1 else ()
            result.append(Entry(item, clip, thumb, links))
        except ConnectionError as exc:
            if exc.args != ("relay", 404):
                raise
            # Another client deleted it between the index and the item request.
        except (ValueError, InvalidTag, UnidentifiedImageError, SyntaxError):
            skipped += 1  # A single broken or undecryptable row must not hide valid rows.
    return None if cancelled() else Snapshot(tuple(result), skipped)
