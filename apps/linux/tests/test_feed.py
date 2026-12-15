from io import BytesIO
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from gi.repository import GLib
from PIL import Image, PngImagePlugin

from exchange import Exchange
from feed import Schedule, Snapshot, download
from history import now_ms, link_path
from preferences import pause_path, autostart_path
from sync import Clip, Item, MAX_AGE_MS, clean_png, endpoint
from widgets import save_png


def item(offset=0, size=32):
    return Item(str(uuid4()), now_ms() + offset, size)


def png():
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("Description", "do-not-share")
    data = BytesIO()
    Image.new("RGBA", (260, 100), (99, 44, 75, 120)).save(data, format="PNG", pnginfo=metadata)
    return data.getvalue()


def wait(done):
    until = time.monotonic() + 3
    while not done():
        if time.monotonic() > until:
            raise TimeoutError("GLib callback")
        GLib.MainContext.default().iteration(False)
        time.sleep(.002)


class GroupFeed(unittest.TestCase):
    def setUp(self):
        self.client = Mock()

    def pull(self, previous=Snapshot(), cancelled=lambda: False):
        return download(self.client, previous, cancelled, now_ms())

    def test_credentials_cannot_be_supplied_as_a_server_path(self):
        for kind in ("ct1", "ct2", "dt2"):
            with self.assertRaises(ValueError):
                endpoint("https://example.test/" + kind + "." + "a" * 43)

    def test_schedule(self):
        clock = Mock(return_value=10)
        schedule = Schedule(clock)
        self.assertEqual(schedule.delay_ms(), 1)
        schedule.started()
        schedule.request()
        self.assertEqual(schedule.delay_ms(), 1500)
        for ok, ms in [(True, 15000), (False, 30000), (False, 60000),
                       (False, 60000), (True, 15000)]:
            schedule.complete(ok)
            self.assertEqual(schedule.delay_ms(), ms)
        clock.return_value += 5
        schedule.request()
        self.assertEqual(schedule.delay_ms(), 1)

    def test_newest_first_dedup_keep_ids_and_reuse(self):
        a, b, c = item(-150), item(-90), item(-30)
        one, two = Clip(1, b"one"), Clip(1, b"two")
        self.client.list_items.return_value = [a, b, c]
        self.client.get.side_effect = lambda key: {a: one, b: two, c: one}[key]
        result = self.pull()
        self.assertEqual([e.item for e in result.rows], [c, b])
        self.assertEqual(result.matching(one), (c.id, a.id))
        self.assertEqual(self.pull(result), result)
        self.assertEqual(self.client.get.call_count, 3)
        self.client.list_items.return_value = [a, b]
        self.assertEqual([e.item for e in self.pull(result).rows], [b, a])
        self.assertEqual(self.client.get.call_count, 3)

    def test_timestamp_ties_keep_server_sequence_and_expire_in_memory(self):
        tie = now_ms()
        one, two = [Item(str(uuid4()), tie, 33) for _ in range(2)]
        self.client.list_items.return_value = [one, two, item(-MAX_AGE_MS), item(7 * 60000)]
        self.client.get.side_effect = [Clip(1, b"one"), Clip(1, b"two")]
        result = self.pull()
        self.assertEqual([e.item for e in result.rows], [one, two])
        self.assertFalse(result.fresh(tie + MAX_AGE_MS).rows)
        self.assertEqual(result.unreadable, 1)
        self.assertEqual(self.client.get.call_count, 2)

    def test_bad_rows_do_not_hide_good_items_or_pairing_secrets(self):
        self.client.list_items.return_value = [item(-n) for n in range(4)]
        self.client.get.side_effect = [InvalidTag(), ConnectionError("relay", 404),
                                       Clip(1, b"ct2.private"), Clip(1, b"valid")]
        result = self.pull()
        self.assertEqual([e.clip.payload for e in result.rows], [b"valid"])
        self.assertEqual(result.unreadable, 2)

    def test_revocation_is_not_a_bad_row(self):
        self.client.list_items.return_value = [item(), item()]
        self.client.get.side_effect = [ConnectionError("relay", 401)]
        with self.assertRaises(ConnectionError):
            self.pull()

    def test_newest_png_metadata_and_thumbnail(self):
        raw = png()
        self.assertIn(b"do-not-share", raw)
        clean = clean_png(raw)
        self.assertNotIn(b"do-not-share", clean)
        self.client.list_items.return_value = [item()]
        self.client.get.return_value = Clip(2, clean)
        entry = self.pull().rows[0]
        self.assertEqual((entry.thumbnail.width, entry.thumbnail.height), (260, 100))
        self.assertLessEqual(max(entry.thumbnail.size), 164)
        self.assertLessEqual(len(entry.thumbnail.pixels), 164 * 136 * 4)
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "snapshot.png"
            other = path.with_suffix(".txt")
            other.write_text("unchanged")
            path.symlink_to(other)
            save_png(path, entry.clip)
            self.assertEqual(other.read_text(), "unchanged")
            self.assertEqual(path.read_bytes(), clean)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with Image.open(path) as saved:
                self.assertEqual(saved.getpixel((0, 0)), (99, 44, 75, 120))
            with self.assertRaises(ValueError):
                save_png(path, Clip(1, b"not png"))

    def test_production_never_uses_older_profile_names(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(
                "os.environ", XDG_CONFIG_HOME=root, XDG_DATA_HOME=root):
            self.assertEqual(link_path().parent.name, "io.buferturn.app")
            self.assertEqual(pause_path().parent.name, "io.buferturn.app")
            self.assertEqual(autostart_path().name, "io.buferturn.app.desktop")


class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.changed, self.revoke = Mock(), Mock()
        self.group = Exchange(self.changed, self.revoke)
        self.client = Mock()
        self.client.list_items.return_value = [item()]
        self.client.get.return_value = Clip(1, b"group A")
        self.group.reset(self.client)
        self.addCleanup(self.group.hide)

    def test_no_hidden_requests_cancel_during_index_and_never_receive_stale_group(self):
        self.client.list_items.assert_not_called()
        block, requested = threading.Event(), threading.Event()

        def respond():
            requested.set()
            block.wait(1)
            return [item(), item()]

        self.client.list_items.side_effect = respond
        self.group.show()
        wait(requested.is_set)
        self.group.hide()
        block.set()
        wait(lambda: self.group.flight is None)
        self.assertIsNone(self.group.timer)
        self.assertFalse(self.group.snapshot.rows)
        self.client.get.assert_not_called()

    def test_singleflight_and_offline_cache_reset_on_revocation(self):
        self.group.show()
        self.group.show()
        wait(lambda: self.group.status == "online")
        self.client.list_items.assert_called_once()
        self.assertEqual(self.group.snapshot.rows[0].clip.payload, b"group A")
        self.client.list_items.side_effect = OSError("offline")
        self.group.schedule.earliest = 0
        self.group.show()
        wait(lambda: self.group.status == "offline")
        self.assertEqual(self.group.snapshot.rows[0].clip.payload, b"group A")
        self.assertGreater(self.group.schedule.delay_ms(), 28000)
        self.client.list_items.side_effect = ConnectionError("relay", 401)
        self.revoke.side_effect = self.group.reset
        self.group.schedule.earliest = 0
        self.group.show()
        wait(lambda: self.group.client is None)
        self.assertFalse(self.group.snapshot.rows)
        self.assertFalse(self.group.visible)
        self.assertIsNone(self.group.timer)

    def test_old_401_after_relink_must_not_erase_new_group(self):
        start = threading.Event()
        end = threading.Event()

        def pending():
            start.set()
            end.wait(1)
            raise ConnectionError("relay", 401)

        self.client.list_items.side_effect = pending
        self.group.show()
        wait(start.is_set)
        other = Mock()
        other.list_items.return_value = []
        self.group.reset(other)
        self.group.show()
        end.set()
        wait(lambda: self.group.status == "online")
        self.revoke.assert_not_called()
        self.assertIs(self.group.client, other)
        self.assertFalse(self.group.snapshot.rows)
