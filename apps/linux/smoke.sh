#!/bin/sh
# Keep the entire test inside new display, bus, runtime and home directories.
set -eu
cd "$(dirname "$0")"
sandbox=$(mktemp -d)
trap 'rm -rf "$sandbox"' EXIT
export GIO_USE_VFS=local GTK_USE_PORTAL=0 GIO_USE_VOLUME_MONITOR=unix
unset DISPLAY WAYLAND_DISPLAY WAYLAND_SOCKET DBUS_SESSION_BUS_ADDRESS XAUTHORITY GNOME_KEYRING_CONTROL
unset GDK_SCALE GDK_DPI_SCALE GTK_MODULES GTK_PATH
export HOME="$sandbox" XDG_DATA_HOME="$sandbox/data" XDG_CONFIG_HOME="$sandbox/config"
export XDG_CACHE_HOME="$sandbox/cache" XDG_RUNTIME_DIR="$sandbox" NO_AT_BRIDGE=1
export GSETTINGS_BACKEND=memory BUFER_TEST_LAUNCHER=./buferturn
if [ "${BUFER_TEST_SYSTEM_INSTALL:-0}" = 1 ]; then
    export BUFER_TEST_LAUNCHER=/usr/bin/buferturn
    case "$("$BUFER_TEST_LAUNCHER" --version)" in "BuferTURN 1.0.0-rc.2"|"BuferTURN 1.0.0-rc.3") ;; *) exit 1 ;; esac
elif [ -e dist/BuferTURN-1.0.0-rc.2-linux-all.deb ]; then
    dpkg-deb -x dist/BuferTURN-1.0.0-rc.2-linux-all.deb "$sandbox/package"
    export BUFER_TEST_LAUNCHER="$sandbox/package/usr/bin/buferturn"
    export PATH="$sandbox/package/usr/bin:$PATH"
    export XDG_DATA_DIRS="$sandbox/package/usr/share:/usr/local/share:/usr/share"
fi
export GDK_BACKEND=x11 G_DEBUG=fatal-criticals
timeout 60s xvfb-run -a -s '-screen 0 1920x1200x24 -nolisten tcp' \
    dbus-run-session -- sh -ec '
        /usr/bin/python3 tests/gtk_x11.py
        /usr/bin/python3 tests/controls.py
        /usr/bin/python3 tests/open_links.py
        /usr/bin/python3 tests/update_dialog.py
        /usr/bin/python3 tests/session.py x11
        BUFER_TEST_DPI=156 /usr/bin/python3 tests/session.py x11
        GDK_SCALE=2 /usr/bin/python3 tests/session.py x11
        if command -v gnome-keyring-daemon >/dev/null; then
            printf "%s" "disposable-fixture" | gnome-keyring-daemon --unlock --components=secrets >/dev/null
            gnome-keyring-daemon --start --components=secrets >/dev/null
            /usr/bin/python3 tests/secret_service.py
        else
            echo "SKIP: gnome-keyring-daemon not installed"
        fi
    '
if command -v weston >/dev/null; then
    export GDK_BACKEND=wayland WAYLAND_DISPLAY=wayland-bufer-fixture
    timeout 30s xvfb-run -a -s "-screen 0 1600x1000x24 -nolisten tcp" dbus-run-session -- sh -ec '
        weston --backend=x11-backend.so --socket="$WAYLAND_DISPLAY" --idle-time=0 \
            --width=1280 --height=800 --no-config --log="$HOME/weston.log" &
        compositor=$!
        trap "kill $compositor 2>/dev/null || true; wait $compositor 2>/dev/null || true" EXIT
        for i in $(seq 1 80); do
            [ ! -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ] || break
            kill -0 "$compositor" 2>/dev/null || { cat "$HOME/weston.log"; exit 1; }
            sleep 0.1
        done
        /usr/bin/python3 tests/session.py wayland
    '
else
    echo "SKIP: weston not installed"
fi
