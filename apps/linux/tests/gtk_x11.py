"""Exercise the actual launcher via keyboard and independent synthetic X11 selections."""
import os
import subprocess as sp
import tempfile
import time


if (not os.environ.get("DISPLAY", "").startswith(":")
        or "xvfb-run." not in os.environ.get("XAUTHORITY", "")
        or os.environ.get("HOME") != os.environ.get("XDG_RUNTIME_DIR")):
    raise SystemExit("Use ./smoke.sh to create a disposable Xvfb session")

xdotool = ["xdotool"]


def select(mime, data):
    sp.run(["xclip", "-selection", "clipboard", "-t", mime, "-i"],
           check=True, input=data, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=4)
    time.sleep(.15)


def read(mime):
    return sp.check_output(["xclip", "-selection", "clipboard", "-t", mime, "-o"], timeout=4)


def key(stroke):
    sp.run(xdotool + ["key", "--clearmodifiers", stroke], check=True, timeout=3)
    time.sleep(.35)


with tempfile.TemporaryFile() as logs:
    client = sp.Popen([os.environ["BUFER_TEST_LAUNCHER"]], stderr=logs, stdout=logs)
    try:
        window = sp.check_output(xdotool + ["search", "--sync", "--onlyvisible",
                                           "--name", "^BuferTURN$"], timeout=8).splitlines()[0]
        sp.run(xdotool + ["windowfocus", "--sync", window], check=True, timeout=4)
        text = "Синтетический буфер → BuferTURN\n".encode()
        target = "UTF8_STRING"
        select(target, text)
        key("ctrl+v")
        # No linked group means paste navigates to pairing, not a local capture.
        key("Escape")
        key("ctrl+c")
        if read(target) != text:
            raise RuntimeError("Empty feed overwrote clipboard")
        key("ctrl+q")
        if client.wait(timeout=3):
            raise RuntimeError("Nonzero exit")
        client = sp.Popen([os.environ["BUFER_TEST_LAUNCHER"], "--autostart-production"], stderr=logs, stdout=logs)
        window = sp.check_output(xdotool + ["search", "--sync", "--onlyvisible",
                                           "--name", "^BuferTURN$"], timeout=8).splitlines()[0]
        sp.run(xdotool + ["windowfocus", "--sync", window], check=True, timeout=4)
        key("ctrl+q")
        if client.wait(timeout=3):
            raise RuntimeError("Autostart fallback did not exit")
        print("Linux: autostart fallback and pairing keyboard shortcuts passed")
    except Exception:
        logs.seek(0)
        print(logs.read(4096).decode("utf-8", "replace"))
        raise
    finally:
        if client.poll() is None:
            client.terminate()
            client.wait(timeout=3)
print("Linux: X11 unpaired launcher preserved clipboard")
