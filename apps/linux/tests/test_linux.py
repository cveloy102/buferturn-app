import base64
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

from cryptography.exceptions import InvalidTag
from gi.repository import GLib, Gio

from desktop import read_clipboard, pixbuf, TOO_LARGE, PROTECTED, UNAVAILABLE
from history import History, now_ms, Record, link_path, unlink_path, history_path
from panel import Gtk, Panel, text_preview, failure_text
from sync import Clip, Item, SyncClient, MAX_PAYLOAD, MAX_AGE_MS, parse_items, Enrollment, b64
import tray
from vault import Vault, HISTORY, CONNECTION
from preferences import AUTOSTART, PAUSED, autostart_path, pause_path, set_flag, managed


VECTORS = json.loads((Path(__file__).resolve().parents[3] / "protocol/vectors.json").read_text())
CODE = VECTORS["pairingCode"]
INVITE = "ct2." + b64(bytes(range(32))) + "." + b64(bytes(range(32, 64)))
DEVICE = "dt2." + b64(bytes(range(32))) + "." + b64(bytes(range(64, 96)))
PNG = base64.b64decode(VECTORS["items"][1]["payloadBase64"])
CLIP_ID = VECTORS["items"][0]["id"]


class Protocol(unittest.TestCase):
    def setUp(self):
        self.client = SyncClient("https://example.test/clip/", CODE)

    def test_exact_common_vectors(self):
        self.assertEqual(self.client._token, VECTORS["token"])
        for row in VECTORS["items"]:
            clip = Clip(row["kind"], base64.b64decode(row["payloadBase64"]))
            item = Item(row["id"], 123, row["size"])
            envelope = base64.b64decode(row["envelopeBase64"])
            with patch("sync.secrets.token_bytes", return_value=bytes.fromhex(row["nonceHex"])):
                self.assertEqual(self.client._seal(item.id, clip), envelope)
            self.assertEqual(self.client._open(item, envelope), clip)
            with self.assertRaises(InvalidTag):
                self.client._open(item, envelope[:-1] + bytes([envelope[-1] ^ 1]))
            with self.assertRaises(InvalidTag):
                self.client._open(Item(item.id[:-1] + "9", 123, item.size), envelope)

    def test_new_nonce_each_time(self):
        clip = Clip(1, b"example")
        self.assertNotEqual(self.client._seal(CLIP_ID, clip), self.client._seal(CLIP_ID, clip))

    def test_untrusted_input(self):
        for url in ["http://host", "https:///empty", "https://x?y", "https://host/#",
                    "https://a@b", "https://host\\@user", "https://a/\n", "https://x:0",
                    "https://a/../", "https://a/%2f", "https://a:100000", "https://a:",
                    "https://[::1]:", "https://[::1]wrong", "https://foo..bar", "https://-foo",
                    "https://foo%2fbar", "https://foo_bar", "https://a/" + "x" * 2048]:
            with self.assertRaises(ValueError):
                SyncClient(url, CODE)
        for code in (CODE + "=", CODE[:-1] + "9", CODE[4:], "ct1." + "+" * 43):
            with self.assertRaises(ValueError):
                SyncClient("https://host", code)
        for kind, body in [(1, b""), (1, b"aa\x00"), (1, b"\xff"), (3, b"unknown"),
                           (2, PNG[:20]), (2, PNG[:-20]), (2, PNG[:-1]), (2, PNG + b"hidden"),
                           (1, b"x" * (MAX_PAYLOAD + 1))]:
            with self.assertRaises(Exception):
                Clip(kind, body)

    def test_snapshot_bounds(self):
        row = dict(id=CLIP_ID, createdAt=100, size=34)
        for rows in ([row, row], [dict(row, id="../")], [dict(row, size=29)],
                     [dict(row, createdAt=True)], [dict(row, size=MAX_PAYLOAD + 30)]):
            with self.assertRaises(ValueError):
                parse_items(json.dumps({"items": rows}).encode())
        with self.assertRaises(ValueError):
            parse_items(b'{"items":[]}' + b" " * 32768)

    @patch("sync.HTTPSConnection")
    def test_tls_only_no_redirect(self, connect):
        http = connect.return_value
        http.getresponse.return_value.status = 302
        with self.assertRaises(ConnectionError):
            self.client.list_items()
        http.request.assert_called_once_with("GET", "/clip/v1/clips", body=None,
                                             headers={"Authorization": "Bearer " + VECTORS["token"]})
        http.close.assert_called_once()

    @patch("sync.HTTPSConnection")
    def test_network_sees_ciphertext(self, connect):
        http = connect.return_value
        http.getresponse.return_value.status = 201
        clip = Clip(1, b"Private text\n" * 10)
        value = self.client.put(clip)
        request = http.request.call_args
        self.assertEqual(request.args, ("PUT", "/clip/v1/clips/" + value))
        self.assertNotIn(clip.payload, request.kwargs["body"])
        self.assertNotIn(CODE, str(request))
        self.assertNotIn("Private text", repr(clip))


def fake_panel():
    ui = Panel.__new__(Panel)
    ui.client, ui.pending = Mock(host="example.test"), None
    ui.confirming = ui.busy = False
    ui.page = "feed"
    ui.visibility_epoch = 0
    ui.modal = None
    ui.window, ui._busy, ui.status = Mock(), Mock(), Mock()
    ui.work = lambda _, operation, *args: operation()
    return ui


class Local(unittest.TestCase):
    def test_expiry_duplicate_and_count(self):
        h = History()
        for i in range(60):
            h.add(Clip(1, str(i).encode()), now=100)
        self.assertEqual(len(h.records), 50)
        self.assertEqual(h.records[-1].clip.payload, b"10")
        h.add(Clip(1, b"12"), now=101)
        self.assertEqual(len(h.records), 50)
        h.prune(100 + MAX_AGE_MS)
        self.assertEqual([it.clip.payload for it in h.records], [b"12"])
        h.remove(h.records[0])
        self.assertEqual(h.records, [])

    def test_quota_includes_cipher_overhead(self):
        h = History()
        for i in range(5):
            h.add(Clip(1, str(i).encode() * MAX_PAYLOAD))
        self.assertEqual(len(h.records), 4)

    def test_history_encryption_reload_clear_tamper(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "archive"
            key = bytes(range(32))
            clip = Clip(1, b"no unencrypted contents")
            h = History(path, key)
            h.add(clip)
            h.add(Clip(2, PNG))
            self.assertEqual(History(path, key).records, h.records)
            self.assertNotIn(clip.payload, path.read_bytes())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(InvalidTag):
                History(path, bytes(32))
            data = path.read_bytes()
            path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
            with self.assertRaises(InvalidTag):
                History(path, key)
            h.clear()
            self.assertEqual(History(path, key).records, [])

    def test_expire_on_restart(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "archive"
            History(path, bytes(32)).add(Clip(1, b"stale"), now=now_ms() - MAX_AGE_MS)
            self.assertEqual(History(path, bytes(32)).records, [])
            self.assertEqual(path.stat().st_size, 0)

    def test_png_pixels_and_plain_labels(self):
        self.assertEqual(pixbuf(Clip(2, PNG)).get_width(), 1)
        self.assertEqual(text_preview(Clip(1, b" <i>Hi</i>\nWorld  ")), "<i>Hi</i> World")

    def test_gtk_styles_sni_and_placement(self):
        Gtk.CssProvider().load_from_path(str(Path(__file__).resolve().parents[1] / "style.css"))
        self.assertTrue(Gio.DBusNodeInfo.new_for_xml(tray.XML).interfaces)
        for prop in tray.PROPS.values():
            GLib.Variant(*prop)
        monitor = SimpleNamespace(x=-1920, y=30, width=1920, height=1010)
        self.assertEqual(tray.placement(-1910, 0, monitor, 370, 430), (-1914, 36))
        self.assertEqual(tray.placement(0, 1080, monitor, 370, 430), (-376, 604))

    @patch("desktop.Gtk.Clipboard")
    def test_explicit_import_callbacks(self, clipboard):
        board = clipboard.get.return_value
        done = Mock()
        read_clipboard(done)
        board.request_targets.call_args.args[0](board, [SimpleNamespace(name=lambda: "STRING")], None)
        callback = board.request_text.call_args.args[0]
        callback(board, "Буфер\n", None)
        callback(board, "late", None)
        done.assert_called_once_with(Clip(1, "Буфер\n".encode()))

    @patch("desktop.Gtk.Clipboard")
    def test_do_not_capture_pairing_code(self, clipboard):
        board = clipboard.get.return_value
        done = Mock()
        read_clipboard(done)
        board.request_targets.call_args.args[0](board, [SimpleNamespace(name=lambda: "STRING")], None)
        board.request_text.call_args.args[0](board, CODE, None)
        done.assert_called_once_with(None)

    @patch("panel.write_clipboard")
    @patch("panel.read_clipboard")
    def test_no_autopaste_or_auto_upload(self, reader, writer):
        ui = Panel.__new__(Panel)
        ui.client = Mock()
        ui.status, ui._rows = Mock(), Mock()
        ui.tray_ready = False
        ui.listbox, ui.connection, ui.empty, ui.banner = Mock(), Mock(), Mock(), Mock()
        ui.page, ui.confirming = "feed", False
        ui.exchange = Mock(status="online")
        ui._changed()
        reader.assert_not_called()
        writer.assert_not_called()
        clip = Clip(1, b"explicit copy only")
        ui.copy(clip)
        writer.assert_called_once_with(clip)
        ui.client.put.assert_not_called()
        ui.client.get.assert_not_called()


class ClipboardBoundaries(unittest.TestCase):
    def board(self, names):
        done, error = Mock(), Mock()
        board = Mock()
        with patch("desktop.Gtk.Clipboard") as clipboard:
            clipboard.get.return_value = board
            read_clipboard(done, error)
            atoms = [SimpleNamespace(name=lambda n=n: n) for n in names]
            board.request_targets.call_args.args[0](board, atoms, None)
        return board, done, error

    def test_denied_metadata_and_missing_targets_do_not_fall_back_to_text(self):
        for names, message in [(["UTF8_STRING", "x-kde-passwordManagerHint"], PROTECTED),
                               (["application/x-kde-passwordmanagerhint", "image/png"], PROTECTED),
                               ([], UNAVAILABLE)]:
            board, done, error = self.board(names)
            error.assert_called_once_with(message)
            done.assert_not_called()
            board.request_text.assert_not_called()
            board.request_contents.assert_not_called()
            board.disconnect.assert_called_once()

    def test_oversize_rejected_before_fetching_payload(self):
        for name in ("UTF8_STRING", "image/png"):
            board, done, error = self.board([name])
            _, callback, kind = board.request_contents.call_args.args
            selection = Mock()
            selection.get_length.return_value = MAX_PAYLOAD + 1
            callback(board, selection, kind)
            error.assert_called_once_with(TOO_LARGE)
            done.assert_not_called()
            selection.get_data.assert_not_called()

    def test_owner_change_aborts_and_ignores_late_reply(self):
        board, done, error = self.board(["UTF8_STRING"])
        _, callback, kind = board.request_contents.call_args.args
        board.connect.call_args.args[1](board, None)
        callback(board, Mock(), kind)
        done.assert_not_called()
        error.assert_called_once()
        board.disconnect.assert_called_once()

    def test_explicit_mime_preserves_newlines_and_image_priority(self):
        for names, data, expected in [(["UTF8_STRING"], b"a\r\nb", 1),
                                      (["UTF8_STRING", "image/png"], PNG, 2)]:
            board, done, error = self.board(names)
            _, callback, kind = board.request_contents.call_args.args
            callback(board, SimpleNamespace(get_length=lambda: len(data), get_data=lambda: data), kind)
            error.assert_not_called()
            done.assert_called_once_with(Clip(expected, data))
            board.disconnect.assert_called_once()

    @patch("sync.HTTPSConnection")
    def test_embedded_code_never_sent(self, http):
        data = ("Подключение: " + CODE + " и другие сведения").encode()
        with self.assertRaises(ValueError):
            SyncClient("https://example.test", CODE).put(Clip(1, data))
        http.assert_not_called()

    @patch("panel.write_clipboard", side_effect=RuntimeError())
    def test_no_success_status_or_hide_after_failed_write(self, writer):
        ui = Panel.__new__(Panel)
        ui.status, ui._hide = Mock(), Mock()
        ui.tray_ready = ui.x11 = True
        ui.copy(Clip(1, b"example"))
        ui._hide.assert_not_called()
        self.assertIn("недоступен", ui.status.call_args.args[0])

    @patch("panel.read_clipboard")
    def test_explicit_paste_sends_one_snapshot_not_second_read(self, reader):
        ui = fake_panel()
        ui.paste()
        snapshot = Clip(1, b"snapshot")
        ui.client.put.assert_not_called()
        reader.call_args.args[0](snapshot)
        ui.client.put.assert_called_once_with(snapshot)
        reader.assert_called_once()


class Persistence(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        env = patch.dict("os.environ", XDG_DATA_HOME=self.home.name, XDG_CONFIG_HOME=self.home.name)
        env.start()
        self.addCleanup(env.stop)
        self.vault = Vault.__new__(Vault)
        self.secrets = {}
        self.vault.set = lambda key, _, value: self.secrets.update({key: value})
        self.vault.get = self.secrets.get
        self.vault.remove = lambda key: self.secrets.pop(key, None)

    def test_markers_contain_no_secrets_and_restore_never_connects(self):
        with patch("sync.HTTPSConnection") as http:
            self.vault.save_link(link_path(), "https://example.test:4443/sync", DEVICE)
            self.assertEqual(link_path().read_bytes(), b"")
            self.assertEqual(link_path().stat().st_mode & 0o777, 0o600)
            client = self.vault.restore_link(link_path())
            self.assertEqual(client.host, "example.test")
            self.assertEqual(client.port, 4443)
            self.assertEqual(client._token, SyncClient("https://example.test", DEVICE)._token)
            self.vault.forget_link(link_path())
            self.assertFalse(link_path().exists())
            self.assertNotIn(CONNECTION, self.secrets)
            self.assertIsNone(self.vault.restore_link(link_path()))
            http.assert_not_called()

    def test_locked_keyring_does_not_replace_archive(self):
        path = history_path()
        History(path, bytes(32)).add(Clip(1, b"archived"))
        data = path.read_bytes()
        with self.assertRaises(ValueError):
            self.vault.history_key(path)
        self.assertEqual(path.read_bytes(), data)
        self.assertNotIn(HISTORY, self.secrets)
        self.secrets[HISTORY] = "11" * 16
        with self.assertRaises(ValueError):
            self.vault.history_key(path)
        self.assertEqual(path.read_bytes(), data)

    def test_expiry_hides_stale_rows_even_if_disk_cannot_be_updated(self):
        history = History(history_path(), bytes(32))
        history.add(Clip(1, b"expired"), now=5)
        with patch("history.os.replace", side_effect=OSError):
            with self.assertRaises(OSError):
                history.prune(MAX_AGE_MS + 5)
        self.assertEqual(history.records, [])
        self.assertEqual(list(history.path.parent.iterdir()), [history.path])

    def test_merge_duplicates_and_archive_bounds(self):
        history = History()
        history.add(Clip(1, b"old"), now=3)
        history.add(Clip(1, b"new"), now=6)
        history.merge([Record(8, Clip(1, b"old")), Record(7, Clip(1, b"second"))], now=10)
        self.assertEqual([it.created_at for it in history.records], [8, 7, 6])
        path = history_path()
        path.parent.mkdir(parents=True)
        path.write_bytes(b"partial")
        with self.assertRaises(ValueError):
            History(path, bytes(32))

    def test_unavailable_keyring_never_creates_settings_marker(self):
        self.vault.set = Mock(side_effect=RuntimeError())
        with self.assertRaises(RuntimeError):
            self.vault.save_link(link_path(), "https://example.test", DEVICE)
        self.assertFalse(link_path().exists())


class PanelGeometry(unittest.TestCase):
    def test_negative_origins_fractional_dpi_and_small_screen(self):
        work = SimpleNamespace(x=-2560, y=-1600, width=2560, height=1560)
        self.assertEqual(tray.metrics(work, 156, 1), (682, 845, 1.625))
        self.assertEqual(tray.metrics(work, 192, 2), (420, 520, 1.0))
        self.assertEqual(tray.metrics(work, -1, 1), (420, 520, 1.0))
        screen = SimpleNamespace(x=100, y=300, width=320, height=420)
        self.assertEqual(tray.metrics(screen, 156, 1)[:2], (308, 408))
        self.assertEqual(tray.placement(400, 640, screen, 320, 420), (100, 300))

    def test_failure_messages_never_echo_secrets(self):
        self.assertEqual(failure_text(RuntimeError(CODE), "offline"), "offline")
        self.assertIn("отозван", failure_text(ConnectionError("relay", 401), "oops"))


class DevicePairing(unittest.TestCase):
    @patch("sync.HTTPSConnection")
    def test_exact_device_activation_and_safe_same_device_retry(self, transport):
        with patch("sync.secrets.token_bytes", return_value=bytes(range(64, 96))):
            pending = Enrollment("https://example.test/path/", INVITE)
        self.assertEqual(pending.credential, DEVICE)
        http = transport.return_value
        http.getresponse.return_value.status = 201
        client = pending.activate()
        self.assertEqual(client.device_digest,
                         "7810dd52a86b78d6261581a193dacdc93d894dfa4738180382d9b8eda40e4a05")
        self.assertEqual(client._token, "mxzsTvnzehJsNMtN5S7LQbnhFV9HRcc_SgADoi6a8hU")
        http.request.assert_called_once_with(
            "PUT", "/path/v1/device", body=client.device_digest.encode("ascii"),
            headers={"Authorization": "Bearer baPFN75NmlFWoB4JVr8GWGHTMpgUQyNfeojuWo8ALbo",
                     "Content-Type": "application/octet-stream"})
        http.getresponse.return_value.status = 204
        self.assertIs(pending.activate(), client)
        self.assertEqual(http.request.call_args_list[0], http.request.call_args_list[1])
        for secret in (INVITE, DEVICE, client._token):
            self.assertNotIn(secret, repr(http.request.call_args_list))
            self.assertNotIn(secret, repr(pending))
        http.getresponse.return_value.status = 401
        with self.assertRaises(ConnectionError):
            pending.activate()

    def test_room_and_device_or_invitation_must_be_independent(self):
        same = b64(bytes(range(32)))
        with self.assertRaises(ValueError):
            Enrollment("https://example.test", "ct2." + same + "." + same)
        with self.assertRaises(ValueError):
            SyncClient("https://example.test", "dt2." + same + "." + same)
        with patch("sync.secrets.token_bytes", return_value=bytes(range(32, 64))):
            with self.assertRaises(ValueError):
                Enrollment("https://example.test", INVITE)

    def test_distinct_credentials_shared_encryption_space(self):
        first = Enrollment("https://example.test", INVITE)
        second = Enrollment("https://example.test", INVITE)
        self.assertNotEqual(first.client.device_digest, second.client.device_digest)
        for row in VECTORS["items"]:
            clip = Clip(row["kind"], base64.b64decode(row["payloadBase64"]))
            envelope = first.client._seal(row["id"], clip)
            item = Item(row["id"], 1234, len(envelope))
            self.assertEqual(second.client._open(item, envelope), clip)
            self.assertEqual(second.client._open(item, base64.b64decode(row["envelopeBase64"])), clip)

    @patch("sync.HTTPSConnection")
    def test_only_canonical_invitations_accepted_and_no_credentials_uploaded(self, http):
        for bad in (CODE, DEVICE, INVITE[:-1] + "9", INVITE + "=", INVITE + ".extra", INVITE[4:]):
            with self.assertRaises(ValueError):
                Enrollment("https://example.test", bad)
        with self.assertRaises(ValueError):
            SyncClient("https://example.test", INVITE)
        for code in (CODE, INVITE, DEVICE):
            client = SyncClient("https://example.test", DEVICE)
            with self.assertRaises(ValueError):
                client.put(Clip(1, ("Copied: " + code).encode()))
        http.assert_not_called()

    def test_temporary_pairing_needs_confirmation_before_network(self):
        ui = Panel.__new__(Panel)
        ui.busy, ui.pending, ui.client = False, None, None
        ui.confirm, ui._activate_pending = Mock(), Mock()
        ui.connect("https://example.test", INVITE, remember=False)
        self.assertIsNone(ui.pending)
        ui._activate_pending.assert_not_called()
        self.assertIn("новый", ui.confirm.call_args.args[2])
        ui.confirm.call_args.args[1]()
        ui._activate_pending.assert_called_once()

    @patch("panel.read_clipboard")
    @patch("panel.write_clipboard")
    def test_pause_blocks_new_data_and_network_but_allows_local_copy_and_clear(self, write, read):
        ui = Panel.__new__(Panel)
        ui.status, ui.client, ui.work, ui.show_page = Mock(), Mock(), Mock(), Mock()
        ui.history, ui.paused, ui.tray_ready, ui.x11 = History(), True, False, True
        clip = Clip(1, b"saved")
        ui.history.add(clip)
        ui.paste()
        ui.connect("https://example.test", INVITE)
        ui.remove_remote(Mock())
        read.assert_not_called()
        ui.work.assert_not_called()
        self.assertEqual(ui.client.mock_calls, [])
        ui.copy(clip)
        write.assert_called_once_with(clip)
        ui.history.clear()
        self.assertEqual(ui.history.records, [])

    def test_revocation_drops_cache_and_prevents_reconnecting_on_keyring_failure(self):
        with tempfile.TemporaryDirectory() as root, patch.dict("os.environ", XDG_DATA_HOME=root):
            link_path().parent.mkdir(parents=True)
            link_path().touch()
            ui = Panel.__new__(Panel)
            ui.client, ui.exchange = Mock(), Mock()
            ui.show_page, ui.work = Mock(), Mock()
            ui.disconnect(rejected=True)
            self.assertIsNone(ui.client)
            ui.exchange.reset.assert_called_once_with()
            self.assertIn("отозван", ui.show_page.call_args.args[1])
            self.assertFalse(link_path().exists())
            self.assertTrue(unlink_path().exists())

    def test_xdg_toggles_are_persistent_opt_in_and_never_clobber_user_edits(self):
        with tempfile.TemporaryDirectory() as root, patch.dict("os.environ", XDG_CONFIG_HOME=root):
            for path, content in ((autostart_path(), AUTOSTART), (pause_path(), PAUSED)):
                self.assertFalse(managed(path, content))
                set_flag(path, content, True)
                set_flag(path, content, True)
                self.assertTrue(managed(path, content))
                self.assertTrue(path.is_relative_to(root))
                set_flag(path, content, False)
                self.assertFalse(path.exists())
                path.write_bytes(b"custom")
                with self.assertRaises(FileExistsError):
                    set_flag(path, content, False)
                self.assertEqual(path.read_bytes(), b"custom")
                path.unlink()
                path.symlink_to(path.with_name("missing"))
                with self.assertRaises(FileExistsError):
                    set_flag(path, content, True)


class StatusMenu(unittest.TestCase):
    def test_static_menu_layout_contains_no_clipboard_records_or_urls(self):
        from menu import TrayMenu
        menu = TrayMenu(Mock(), Mock(), Mock())
        invocation = Mock()
        params = GLib.Variant("(iias)", (0, -1, []))
        menu._call(None, None, None, None, "GetLayout", params, invocation)
        result = invocation.return_value.call_args.args[0]
        self.assertEqual(result.get_type_string(), "(u(ia{sv}av))")
        children = result.unpack()[1][2]
        self.assertEqual([child[1]["label"] for child in children], ["Открыть BuferTURN", "Выйти"])

    @patch("menu.GLib.idle_add")
    def test_menu_only_dispatches_explicit_clicks(self, idle):
        from menu import TrayMenu
        show, quit_app = Mock(), Mock()
        menu = TrayMenu(Mock(), show, quit_app)
        invocation = Mock()
        params = GLib.Variant("(a(isvu))", ([(1, "clicked", GLib.Variant("s", ""), 0),
                                             (2, "hovered", GLib.Variant("s", ""), 0)],))
        menu._call(None, None, None, None, "EventGroup", params, invocation)
        idle.assert_called_once_with(show)


class DelayedClipboardReads(unittest.TestCase):
    @patch("panel.read_clipboard")
    def test_closed_panel_or_changed_link_cancels_pending_upload(self, reader):
        for event in ("reopened", "changed", "paused", "hidden", "unchanged"):
            ui = fake_panel()
            initial = ui.client
            ui.paste()
            self.assertEqual(reader.call_count, 1)
            if event == "reopened":
                ui.visibility_epoch += 1
            if event == "changed":
                ui.client = Mock()
            if event == "paused":
                ui.paused = True
            if event == "hidden":
                ui.window.get_visible.return_value = False
            reader.call_args.args[0](Clip(1, b"private"))
            if event == "unchanged":
                initial.put.assert_called_once()
            else:
                initial.put.assert_not_called()
                ui.client.put.assert_not_called()
            reader.reset_mock()
