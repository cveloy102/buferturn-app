#!/usr/bin/python3
"""Install this QA build without root; explicit upgrades keep the QA profile."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tempfile

NAME = "buferturn"
ID = "io.buferturn.app"


def install(package, upgrade=False):
    if os.getuid() == 0:
        raise SystemExit("Use your desktop account, not sudo.")
    if sp.check_output(["dpkg-deb", "-f", package, "Package"], text=True).strip() != NAME:
        raise SystemExit("This installer accepts only a BuferTURN feed QA package.")
    local = Path.home() / ".local"
    if not re.fullmatch(r"/[A-Za-z0-9._/-]+", str(local)):
        raise SystemExit("Nonstandard home path: use the DEB package instead.")
    prefix = local / "opt" / NAME
    launcher = local / "bin" / NAME
    desktop = local / "share/applications" / (ID + ".desktop")
    icon = local / "share/icons/hicolor/scalable/apps" / (ID + ".svg")
    links = (
        (launcher, prefix / "usr/bin" / NAME),
        (icon, prefix / "usr/share/icons/hicolor/scalable/apps" / icon.name),
        (desktop, prefix / "usr/share/applications" / desktop.name),
    )
    if upgrade:
        old = prefix / "usr"
        if not old.is_dir() or old.resolve() != old or old.stat().st_uid != os.getuid():
            raise SystemExit("No recognized user QA installation to upgrade.")
        if any(not link.is_symlink() or link.readlink() != target or not target.exists()
               for link, target in links):
            raise SystemExit("QA path differs from the original installer; not changing it.")
    else:
        for path in (prefix, launcher, desktop, icon):
            if path.exists() or path.is_symlink():
                raise SystemExit(f"Refusing to overwrite {path}")
            path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=prefix.parent, prefix=".feed-qa-") as work:
        root = Path(work) / "build"
        sp.run(["dpkg-deb", "-x", package, root], check=True)
        # The DEB recommends the distro package. A non-root install can instead
        # use the same licensed, app-private face as the other native QA clients.
        mono = Path(__file__).with_name("fonts") / "JetBrainsMono-Medium.ttf"
        if mono.is_file():
            data = mono.read_bytes()
            if hashlib.sha256(data).hexdigest() != "50bece20956abd2a87bb451f0ca7b8b740433b7066b44e88c55ed4678aeb8666":
                raise SystemExit("Unexpected private font checksum")
            (root / "usr/lib" / NAME / "fonts" / mono.name).write_bytes(data)
        executable = root / "usr/bin" / NAME
        sp.run([executable, "--version"], check=True)
        source = root / "usr/share/applications" / desktop.name
        # Absolute paths also work before the next login updates PATH.
        content = source.read_text().replace("Exec=/usr/bin/" + NAME, "Exec=" + str(launcher))
        source.write_text(content)
        sp.run(["desktop-file-validate", source], check=True)
        if upgrade:
            previous = Path(work) / "previous"
            old.rename(previous)
            try:
                (root / "usr").rename(old)
                sp.run([launcher, "--version"], check=True)
            except Exception:
                if old.exists():
                    old.rename(root / "usr")
                previous.rename(old)
                raise
            print("Upgraded:", launcher)
            return
        prefix.mkdir(mode=0o700)
        created = []
        try:
            (root / "usr").rename(prefix / "usr")
            for link, target in links:
                link.symlink_to(target)
                created.append(link)
        except Exception:
            for link in created:
                link.unlink(missing_ok=True)
            shutil.rmtree(prefix)
            raise
    print("Installed:", launcher)


if __name__ == "__main__":
    upgrade = len(sys.argv) == 3 and sys.argv[1] == "--upgrade"
    if not upgrade and (len(sys.argv) != 2 or sys.argv[1].startswith("-")):
        raise SystemExit("Usage: ./install-user.py [--upgrade] dist/buferturn_….deb")
    install(Path(sys.argv[-1]).resolve(strict=True), upgrade)
