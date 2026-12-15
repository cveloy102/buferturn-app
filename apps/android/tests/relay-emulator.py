#!/usr/bin/env python3
"""CI only. Real Android UI ↔ production Linux adapter through a fresh loopback TLS relay.

The production APK is already tested by emulator.py. A second disposable build
changes ONLY the trust resource to the one ephemeral local CA; classes.dex must
match exactly. No CA installation, external credentials, persistent emulators,
app tracing, UI dumps in logs or network outside the test relay.
"""
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

from emulator import ANDROID, LAUNCHER, MARKER, PACKAGE, control, probe, smoke


def check(ok, stage):
    if not ok:
        raise smoke.Failed(stage)
    print("OK:", stage, flush=True)


def qa_build(root, ca):
    qa = root / "repo" / "apps" / "android"
    shutil.copytree(ANDROID / "app" / "src", qa / "app" / "src")
    for item in ["build.sh", "sign.sh", "version.properties", "tests/signing.sh"]:
        (qa / item).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ANDROID / item, qa / item)
    manifest = qa / "app" / "src" / "main" / "AndroidManifest.xml"
    source = manifest.read_text()
    if "networkSecurityConfig" in source:
        raise smoke.Failed("Release manifest must not include QA trust policy")
    manifest.write_text(source.replace("<application ",
                                      '<application android:networkSecurityConfig="@xml/qa_tls" ', 1))
    resources = manifest.parent / "res"
    (resources / "xml").mkdir(exist_ok=True)
    (resources / "raw").mkdir(exist_ok=True)
    (resources / "xml" / "qa_tls.xml").write_text(
        '<network-security-config><base-config cleartextTrafficPermitted="false"><trust-anchors>'
        '<certificates src="@raw/qa_ca"/></trust-anchors></base-config></network-security-config>')
    shutil.copyfile(ca, resources / "raw" / "qa_ca.pem")
    # Keep temporary activation material out of the compiler subprocesses.
    build_env = {k: v for k, v in os.environ.items() if not k.startswith("BUFERTEST_")}
    for cmd in [["bash", "build.sh", "release"], ["bash", "tests/signing.sh", "--emulator"]]:
        subprocess.run(cmd, check=True, cwd=qa, env=build_env, timeout=60)
    test_apk, = (qa / "build").glob("*-android-test.apk")
    release = ANDROID / "build" / test_apk.name
    with zipfile.ZipFile(release) as original, zipfile.ZipFile(test_apk) as test:
        check(original.read("classes.dex") == test.read("classes.dex"), "QA and RC execute byte-identical DEX")
        check(not any("qa_ca" in s or "qa_tls" in s for s in original.namelist()), "no QA trust asset in RC")
    return test_apk


def type_invitation(d, token):
    if not re.fullmatch(r"ct2\.[A-Za-z0-9_-]{43}\.[A-Za-z0-9_-]{43}", token):
        raise smoke.Failed("Bad disposable invitation")
    # Feed only the synthetic one-use code on stdin, not via a host argv / clipboard.
    subprocess.run(["adb", "-s", d.serial, "shell", "-T", "sh"], input=("input text '" + token + "'\n").encode(),
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)


def verify(d, url, invitation, peer, admin, space):
    from PIL import Image, ImageColor
    from sync import Clip
    issued = {row[0] for row in admin.devices(space)}
    check(len(issued) == 2, "fresh isolated relay has two initial test identities")
    image = Image.new("RGB", (3, 2), "#ff5048")
    image.putpixel((2, 1), ImageColor.getrgb("#8adbaa"))
    encoded = io.BytesIO()
    image.save(encoded, format="PNG")
    text = Clip(1, MARKER.encode("utf-8"))
    picture = Clip(2, encoded.getvalue())
    text_id = peer.put(text)
    time.sleep(0.03)
    png_id = peer.put(picture)
    check(len(peer.list_items()) == 2, "peer encrypted an image and text for Android")

    def labels(*expected):
        return lambda nodes: all(smoke.has_text(nodes, value) for value in expected)

    def wait_text(stage, prefix):
        return d.wait(stage, lambda nodes: any(x.get("text", "").startswith(prefix) for x in nodes))

    def tap(stage, label):
        d.tap(d.wait(stage, control(label)))

    def field(password):
        return lambda nodes: next((n for n in nodes if n.get("class") == "android.widget.EditText"
                                   and n.get("password") == password), None)

    def share(value, cold=False):
        if cold:
            d.adb("shell", "am", "force-stop", PACKAGE)
        d.start("SEND", "-c", "android.intent.category.DEFAULT", "-t", "text/plain",
                "--es", "android.intent.extra.TEXT", value)
        return d.wait("explicit sharing confirmation", smoke.confirmation)

    def received(before, kind, expected):
        for _ in range(50):
            added = [row for row in peer.list_items() if row.id not in before]
            if added:
                break
            time.sleep(.2)
        check(len(added) == 1, "shared exactly one item")
        data = peer.get(added[0])
        check(data.kind == kind, "expected decrypted payload kind")
        if kind == 1:
            check(data == Clip(1, expected.encode("utf-8")), "peer received exact synthetic UTF-8")
        else:
            actual = Image.open(io.BytesIO(data.payload)).convert("RGB")
            check(actual.size == expected.size and list(actual.getdata()) == list(expected.getdata()),
                  "peer received all PNG pixels exactly")
        return added[0].id

    d.start(*LAUNCHER)
    d.wait("clean installed UI", labels("Подключить устройство"))
    tap("visible onboarding button", "Подключить устройство")
    d.tap(d.wait("address input", field("false")))
    d.adb("shell", "input", "text", url)
    d.wait("correct ephemeral loopback address", labels(url))
    d.tap(d.wait("masked input", field("true")))
    type_invitation(d, invitation)
    if b"mInputShown=true" in d.adb("shell", "dumpsys", "input_method"):
        d.adb("shell", "input", "keyevent", "KEYCODE_BACK")
    tap("activate one-use invite", "Подключить устройство")
    d.wait("paired via UI and decrypted two previews", labels(MARKER, "Изображение"))
    order = [n.get("content-desc", "") for n in d.nodes() if n.get("content-desc") in {MARKER, "Изображение"}]
    check(order == ["Изображение", MARKER], "newest item first")
    claimed = {row[0] for row in admin.devices(space)} - issued
    check(len(claimed) == 1, "one independent Android device joined")
    device = claimed.pop()

    new = "BTProbeAutoNewest"
    update_id = peer.put(Clip(1, new.encode("utf-8")))
    d.wait("foreground poll discovers new text with no tap", labels(new, MARKER, "Изображение"))
    peer.delete(update_id)

    tap("open the accessible text actions", "Действия: " + MARKER)
    tap("explicit text copy", "Скопировать")
    time.sleep(.8)
    probe(d, "READ_TEXT")
    d.start(*LAUNCHER)
    tap("image overflow is discoverable without long press", "Действия: Изображение")
    d.wait("PNG thumbnail rendered", labels("Сохранить PNG"))
    tap("explicit PNG copy", "Скопировать")
    time.sleep(.8)
    probe(d, "READ_PNG")
    d.start(*LAUNCHER)

    before = {item.id for item in peer.list_items()}
    probe(d, "SHARE_PRIVATE")
    wait_text("sensitive Share refused", "Приватная запись")
    probe(d, "WRITE_PRIVATE")
    d.start(*LAUNCHER)
    tap("request sensitive clipboard explicitly", "Вставить из буфера")
    wait_text("sensitive clipboard refused", "Приватная запись")
    check({item.id for item in peer.list_items()} == before, "private data and unrequested copies did not leave Android")

    probe(d, "WRITE_TEXT")
    d.start(*LAUNCHER)
    d.wait("resumed without automatic Clipboard capture", labels(MARKER))
    check({item.id for item in peer.list_items()} == before, "foreground alone did not publish Clipboard")
    tap("one explicit text paste", "Вставить из буфера")
    pasted = received(before, 1, "BTProbeLocalSynthetic")
    peer.delete(pasted)

    before = {item.id for item in peer.list_items()}
    share("BTProbeCancelledSynthetic")
    tap("do not publish canceled Share", "Отмена")
    check({item.id for item in peer.list_items()} == before, "manual cancel left no record")
    for value, cold in [("BTProbeColdSynthetic", True), ("BTProbeWarmSynthetic", False)]:
        before = {item.id for item in peer.list_items()}
        d.tap(share(value, cold=cold))
        ident = received(before, 1, value)
        d.wait("shared text decoded on Android after publish", labels(value))
        peer.delete(ident)

    before = {item.id for item in peer.list_items()}
    probe(d, "SHARE_PNG")
    d.tap(d.wait("reader-granted content URI confirmed", smoke.confirmation))
    sent_png = received(before, 2, image)
    peer.delete(sent_png)
    peer.delete(text_id)
    peer.delete(png_id)
    check(admin.revoke(device) == 1, "revoked only the synthetic Android identity")
    wait_text("401 clears pairing and prompts re-enrollment", "Доступ отозван")
    d.wait("re-enrollment visible", labels("Подключить устройство"))
    check(not peer.list_items(), "peer remains authorized and slate cleared")


def main():
    if os.getenv("RUNNER_ENVIRONMENT") != "github-hosted":
        raise smoke.Failed("Requires an ephemeral GitHub-hosted AOSP emulator")
    d = smoke.Emulator()
    d.deadline = time.monotonic() + 280
    check(d.adb("shell", "getprop", "ro.hardware").strip() in (b"ranchu", b"goldfish"), "AOSP emulator")
    url = os.environ.get("BUFERTEST_URL", "")
    match = re.fullmatch(r"https://127\.0\.0\.1:([1-9][0-9]{0,4})", url)
    ca = Path(os.environ["SSL_CERT_FILE"]).resolve(strict=True)
    db = (ca.parent / "test.sqlite").resolve(strict=True)
    if not match or ca.name != "ca.pem" or not ca.parent.name.startswith("bufer-test-") or db.parent != ca.parent:
        raise smoke.Failed("Refusing to use anything except server.tests.loopback")
    # The preflight workflow uses immutable private test refs; integrated CI uses the checkout itself.
    sys.path.insert(0, str(Path.cwd()))
    sys.path.insert(0, str(Path(os.getenv("ANDROID_TEST_LINUX", ANDROID.parents[1] / "apps" / "linux"))))
    from sync import SyncClient
    from server.pairing import space_id, split_code
    from server.store import Store
    invitation = os.environ["BUFERTEST_INVITE"]
    space = space_id(split_code(invitation)[0])
    peer = SyncClient(url, os.environ["BUFERTEST_CODE"])
    admin = Store(db)
    with tempfile.TemporaryDirectory(prefix="android-bufer-qa-") as directory:
        apk = qa_build(Path(directory), ca)
        # Verify the preceding CI probe is present before replacing its test-only
        # counterpart. No real device, data or background service is involved.
        check(b"package:" in d.adb("shell", "pm", "path", "io.buferturn.probe"), "synthetic peer installed")
        check(b"Success" in d.adb("uninstall", PACKAGE), "removed previous temporary test package")
        check(b"Success" in d.adb("install", str(apk)), "installed isolated QA package")
        port = "tcp:" + match.group(1)
        d.adb("reverse", port, port)
        try:
            verify(d, url, invitation, peer, admin, space)
        finally:
            d.adb("reverse", "--remove", port)


if __name__ == "__main__":
    try:
        main()
    except smoke.Failed as error:
        print("Android relay test:", error, file=sys.stderr)
        sys.exit(1)
    except Exception as error:
        print("Android relay test failed:", type(error).__name__, file=sys.stderr)
        sys.exit(1)
