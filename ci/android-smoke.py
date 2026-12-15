#!/usr/bin/env python3
"""For a fresh, unlocked GitHub Actions emulator with the candidate APK installed.

Exercise explicit Android sharing and local encrypted persistence. No screenshots,
clipboard commands, network pairing, or uploads. Do not print XML or user data.
"""
import os
import re
import secrets
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

PACKAGE = "io.buferturn.app"
ACTIVITY = PACKAGE + "/.MainActivity"


class Failed(RuntimeError):
    pass


class Emulator:
    def __init__(self):
        self.serial = os.getenv("ANDROID_SERIAL", "")
        if os.getenv("GITHUB_ACTIONS") != "true" or not re.fullmatch(r"emulator-[0-9]{1,5}", self.serial):
            raise Failed("Refusing to run outside a GitHub Actions emulator")
        self.deadline = time.monotonic() + 150
        if self.adb("shell", "getprop", "ro.kernel.qemu").strip() != b"1":
            raise Failed("Emulator property check failed")

    def adb(self, *args):
        timeout = min(self.deadline - time.monotonic(), 20)
        if timeout <= 0:
            raise Failed("Smoke test timed out")
        try:
            result = subprocess.run(
                ["adb", "-s", self.serial, *args], stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout, check=True
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise Failed("ADB command failed or timed out") from exc
        return result.stdout

    def start(self, action, *options):
        out = self.adb("shell", "am", "start", "-W", "-n", ACTIVITY,
                       "-a", "android.intent.action." + action, *options)
        if b"Error:" in out or b"Exception" in out or b"Status: timeout" in out:
            raise Failed("Unable to start BuferTURN")
        print(action, "launched:", b"Status: ok" in out, "reused:", b"not started" in out, flush=True)

    def nodes(self):
        # Only the disposable emulator sees this synthetic hierarchy. Compare
        # attributes in memory; do not log the XML or add it to build artifacts.
        path = "/data/local/tmp/buferturn-ci.xml"
        status = self.adb("shell", "uiautomator", "dump", path)
        if b"dumped" not in status:
            return []
        raw = self.adb("exec-out", "cat", path)
        if len(raw) > 1024 * 1024 or b"<!" in raw:
            raise Failed("Unexpected UI hierarchy")
        start = raw.find(b"<hierarchy ")
        end = raw.rfind(b"</hierarchy>")
        if start < 0 or end < start:
            return []
        try:
            root = ET.fromstring(raw[start:end + len(b"</hierarchy>")])
        except ET.ParseError:
            return []
        return [n.attrib for n in root.iter("node") if n.get("package") == PACKAGE]

    def wait(self, stage, predicate):
        until = time.monotonic() + 35
        previous = None
        while time.monotonic() < until:
            nodes = self.nodes()
            match = predicate(nodes)
            if match:
                print("OK:", stage, flush=True)
                return match
            # Diagnostic state only, never actual UI text or a history value.
            state = (len(nodes), sum(n.get("clickable") == "true" for n in nodes),
                     has_text(nodes, "Сохранить в BuferTURN?"),
                     has_text(nodes, "Сохранить"),
                     any(n.get("resource-id") == "android:id/button1" for n in nodes),
                     has_text(nodes, "Здесь пока пусто"))
            if state != previous:
                previous = state
                print("UI counts + expected confirmation/title/button/empty flags:", state, flush=True)
            time.sleep(0.5)
        raise Failed("Did not observe " + stage)

    def tap(self, node):
        if node.get("package") != PACKAGE or node.get("clickable") != "true" or node.get("enabled") != "true":
            raise Failed("Refusing to tap an unexpected control")
        bounds = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds", ""))
        if not bounds:
            raise Failed("No usable control bounds")
        x, y, right, bottom = map(int, bounds.groups())
        if not (0 <= x < right <= 8192 and 0 <= y < bottom <= 8192):
            raise Failed("Invalid control bounds")
        self.adb("shell", "input", "tap", str((x + right) // 2), str((y + bottom) // 2))


def has_text(nodes, expected):
    return any(n.get("text", "").casefold() == expected.casefold() for n in nodes)


def confirmation(nodes):
    # The framework may omit the dialog title or expose a different ID.
    title = has_text(nodes, "Сохранить в BuferTURN?")
    body = has_text(nodes, "Запись попадёт только в историю телефона.")
    candidates = []
    for n in nodes:
        if n.get("clickable") != "true" or n.get("enabled") != "true":
            continue
        positive = n.get("resource-id") == "android:id/button1"
        save = n.get("text", "").strip().casefold() == "сохранить"
        if (save and (title or body or positive)) or (positive and (title or body)):
            candidates.append(n)
    return candidates[0] if len(candidates) == 1 else None


def single_row(nodes):
    one = any(re.search(r"ИСТОРИЯ\s*/\s*1\s+ИЗ\s+50\b", n.get("text", "")) for n in nodes)
    rows = [n for n in nodes if n.get("content-desc", "").startswith("Текст. ")]
    return rows[0] if one and len(rows) == 1 else None


def main():
    device = Emulator()
    launcher = ("MAIN", "-c", "android.intent.category.LAUNCHER")
    device.start(*launcher)
    device.wait("empty local history", lambda nodes: has_text(nodes, "Здесь пока пусто"))
    marker = "BTtest" + secrets.token_hex(8)
    # Start a new share target, not a launcher task reused by am start.
    device.adb("shell", "am", "force-stop", PACKAGE)
    device.start("SEND", "-c", "android.intent.category.DEFAULT", "-t", "text/plain",
                 "--es", "android.intent.extra.TEXT", marker)
    # Accessibility can report a dialog while its input window is still
    # appearing. Wait for the same positive button in two distinct, idle UI
    # snapshots before the single tap. Do not retry or auto-confirm anything.
    initial = device.wait("share confirmation", confirmation)
    def settled(nodes):
        nonlocal initial
        current = confirmation(nodes)
        previous, initial = initial, current
        if not current or not previous:
            return None
        if all(current.get(k) == previous.get(k) for k in ("resource-id", "bounds", "text")):
            return current
        return None
    device.tap(device.wait("stable share confirmation target", settled))
    device.wait("one saved text item", single_row)
    device.adb("shell", "am", "force-stop", PACKAGE)
    device.start(*launcher)
    device.tap(device.wait("one item after cold launch", single_row))
    device.wait("decrypted synthetic text preview", lambda nodes: has_text(nodes, marker))


if __name__ == "__main__":
    try:
        main()
    except Failed as error:
        print("Android smoke:", error, file=sys.stderr)
        sys.exit(1)
