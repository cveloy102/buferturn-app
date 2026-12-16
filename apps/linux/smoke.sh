#!/bin/sh
# Keep the entire test inside new display, bus, runtime and home directories.
set -eu
cd "$(dirname "$0")"
export GIO_USE_VFS=local GTK_USE_PORTAL=0 GIO_USE_VOLUME_MONITOR=unix
unset DISPLAY WAYLAND_DISPLAY WAYLAND_SOCKET DBUS_SESSION_BUS_ADDRESS XAUTHORITY GNOME_KEYRING_CONTROL
unset GDK_SCALE GDK_DPI_SCALE GTK_MODULES GTK_PATH
. ./tests/select-package.sh
export NO_AT_BRIDGE=1
export GSETTINGS_BACKEND=memory
export GDK_BACKEND=x11 G_DEBUG=fatal-criticals
timeout 60s xvfb-run -a -s '-screen 0 1920x1200x24 -nolisten tcp' \
    dbus-run-session -- sh -ec '
        # A portal may auto-activate a locked Secret Service at the first
        # GTK startup. Unlock only our throwaway session before that can happen.
        if command -v gnome-keyring-daemon >/dev/null; then
            printf "%s" "disposable-fixture" | gnome-keyring-daemon --unlock --components=secrets >/dev/null
            gnome-keyring-daemon --start --components=secrets >/dev/null
        fi
        /usr/bin/python3 tests/gtk_x11.py
        /usr/bin/python3 tests/controls.py
        /usr/bin/python3 tests/open_links.py
        /usr/bin/python3 tests/update_dialog.py
        /usr/bin/python3 tests/session.py x11
        BUFER_TEST_DPI=156 /usr/bin/python3 tests/session.py x11
        GDK_SCALE=2 /usr/bin/python3 tests/session.py x11
        if command -v gnome-keyring-daemon >/dev/null; then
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
