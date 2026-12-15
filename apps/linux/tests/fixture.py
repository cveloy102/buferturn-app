"""In-memory fixture for disposable desktop sessions. Has no network methods."""
from io import BytesIO
from threading import Lock
from uuid import uuid4

from PIL import Image, ImageDraw

from history import now_ms
from sync import Clip, Item


def example_png():
    image = Image.new("RGB", (400, 270), "#141c29")
    d = ImageDraw.Draw(image)
    for x in range(10, 400, 36):
        for y in range(10, 270, 36):
            d.ellipse((x, y, x + 2, y + 2), fill="#263544")
    d.ellipse((120, 55, 280, 215), fill="#f0443e")
    d.rounded_rectangle((166, 100, 234, 170), 10, outline="#fff0d9", width=4)
    d.rectangle((181, 115, 219, 155), fill="#ffda91")
    result = BytesIO()
    image.save(result, format="PNG")
    return Clip(2, result.getvalue())


class Group:
    address = "https://example.invalid/demo"
    device_digest = "000000000000"

    def __init__(self):
        self.items = {}
        self.lock = Lock()
        self.requests = 0

    def put(self, clip):
        record = Item(str(uuid4()), now_ms(), len(clip.payload) + 29)
        with self.lock:
            self.items[record] = clip
        return record.id

    def list_items(self):
        with self.lock:
            self.requests += 1
            return list(reversed(self.items))

    def get(self, item):
        with self.lock:
            return self.items[item]

    def delete(self, item_id):
        with self.lock:
            del self.items[next(item for item in self.items if item.id == item_id)]


def connect(ui):
    group = Group()
    ui.client = group
    ui.exchange.reset(group)
    ui.show_page("feed")
    return group
