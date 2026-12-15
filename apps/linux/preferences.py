"""Non-sensitive XDG toggles. Never overwrite another app's or user-edited file."""
import os
from pathlib import Path


AUTOSTART = b"""[Desktop Entry]
Type=Application
Name=BuferTURN
Exec=/usr/bin/buferturn --autostart-production
TryExec=/usr/bin/buferturn
Icon=io.buferturn.app
Terminal=false
StartupNotify=false
X-GNOME-Autostart-enabled=true
"""
if (Path(__file__).resolve().parent ==
        Path.home() / ".local/opt/buferturn/usr/lib/buferturn"):
    # install-user.py validates HOME and installs this link for desktop sessions without ~/.local/bin.
    user_exe = os.fsencode(Path.home() / ".local/bin/buferturn")
    AUTOSTART = AUTOSTART.replace(b"Exec=/usr/bin/buferturn", b"Exec=" + user_exe)
PAUSED = b"paused\n"


def config_home():
    candidate = Path(os.getenv("XDG_CONFIG_HOME", ""))
    return candidate if candidate.is_absolute() else Path.home() / ".config"


def autostart_path():
    return config_home() / "autostart/io.buferturn.app.desktop"


def pause_path():
    return config_home() / "io.buferturn.app/paused"


def managed(path, contents):
    if path.is_symlink():
        raise FileExistsError("symlink is not managed")
    if not path.exists():
        return False
    if not path.is_file() or path.stat().st_size != len(contents) or path.read_bytes() != contents:
        raise FileExistsError("unrecognized preference file")
    return True


def set_flag(path, contents, enabled):
    if managed(path, contents) == enabled:
        return
    if enabled:
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with path.open("xb") as file:
            file.write(contents)
    else:
        path.unlink()
