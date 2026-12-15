#!/usr/bin/env python3
"""Exercise only synthetic data in the disposable AOSP CI emulator after ci/android-smoke.py."""
import importlib.util
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ANDROID = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("smoke", ANDROID.parents[1] / "ci" / "android-smoke.py")
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)
PACKAGE = smoke.PACKAGE
PROBE = "io.buferturn.probe"
MARKER = "BTProbeWarmSynthetic"
LAUNCHER = ("MAIN", "-c", "android.intent.category.LAUNCHER")


def control(label):
    def locate(nodes):
        found = [n for n in nodes if n.get("clickable") == "true" and n.get("enabled") == "true"
                 and label.casefold() in (n.get("text", "").strip().casefold(),
                                          n.get("content-desc", "").strip().casefold())]
        return found[0] if len(found) == 1 else None
    return locate


def probe(d, mode):
    d.adb("shell", "am", "start", "-W", "-f", "0x10008000", "-n", PROBE + "/.Probe", "--es", "mode", mode)
    if mode == "SHARE_PNG":
        return
    # Use the same package-limited, non-logging UI parser as the cold smoke.
    smoke.PACKAGE = PROBE
    try:
        def outcome(nodes):
            if smoke.has_text(nodes, "FAIL") or smoke.has_text(nodes, "Emulator required"):
                raise smoke.Failed("Synthetic probe rejected " + mode)
            return smoke.has_text(nodes, "PASS " + mode)
        d.wait("external app: " + mode, outcome)
    finally:
        smoke.PACKAGE = PACKAGE


def main():
    if os.getenv("RUNNER_ENVIRONMENT") != "github-hosted":
        raise smoke.Failed("Refusing to run outside disposable GitHub runners")
    d = smoke.Emulator()
    d.deadline = time.monotonic() + 210
    if d.adb("shell", "getprop", "ro.hardware").strip() not in (b"ranchu", b"goldfish"):
        raise smoke.Failed("Unexpected emulator hardware")
    d.wait("unlinked share was refused", lambda n: any(
        row.get("text", "").startswith("Сначала подключи устройство") for row in n))
    version = next(line.split("=", 1)[1] for line in (ANDROID / "version.properties").read_text().splitlines()
                   if line.startswith("versionName="))
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-rc\.[1-9][0-9]*)?", version):
        raise smoke.Failed("Unexpected version")
    apk = ANDROID / "build" / f"BuferTURN-{version}-android-test.apk"
    if b"Success" not in d.adb("install", "-r", str(apk)):
        raise smoke.Failed("Same-certificate reinstall failed")
    d.start(*LAUNCHER)
    d.tap(d.wait("accessible settings action", control("Настройки и устройство")))
    d.tap(d.wait("pause is only in settings", control("Приостановить обмен")))
    d.wait("paused banner", lambda n: any(x.get("text", "").startswith("Пауза включена") for x in n))
    d.adb("shell", "am", "force-stop", PACKAGE)
    d.start(*LAUNCHER)
    d.wait("pause persists across cold start", lambda n: any(x.get("text", "").startswith("Пауза включена") for x in n))
    d.tap(d.wait("open settings after pause", control("Настройки и устройство")))
    d.tap(d.wait("resume explicitly", control("Возобновить обмен")))
    d.wait("resume still requires invitation", control("Подключить устройство"))
    subprocess.run(["bash", str(ANDROID / "tests" / "probe" / "build.sh")], check=True, timeout=40)
    if b"Success" not in d.adb("install", str(ANDROID / "build" / "probe.apk")):
        raise smoke.Failed("Test-only probe installation failed")


if __name__ == "__main__":
    try:
        main()
    except (smoke.Failed, subprocess.SubprocessError) as error:
        print("Android extended smoke:", error, file=sys.stderr)
        sys.exit(1)
