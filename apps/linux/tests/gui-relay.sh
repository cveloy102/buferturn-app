#!/bin/sh
# Run only under python -m server.tests.loopback, never against a configured server.
set -eu
cd "$(dirname "$0")/.."
: "${BUFERTEST_URL:?Use server.tests.loopback}"
: "${BUFERTEST_INVITE:?The fixture must issue one fresh invitation}"
sandbox=$(mktemp -d)
trap 'rm -rf "$sandbox"' EXIT
export GIO_USE_VFS=local GTK_USE_PORTAL=0 GIO_USE_VOLUME_MONITOR=unix
unset DISPLAY WAYLAND_DISPLAY WAYLAND_SOCKET DBUS_SESSION_BUS_ADDRESS XAUTHORITY GNOME_KEYRING_CONTROL
unset GDK_SCALE GDK_DPI_SCALE GTK_MODULES GTK_PATH
export HOME="$sandbox" XDG_DATA_HOME="$sandbox/data" XDG_CONFIG_HOME="$sandbox/config"
export XDG_CACHE_HOME="$sandbox/cache" XDG_RUNTIME_DIR="$sandbox" NO_AT_BRIDGE=1
export GSETTINGS_BACKEND=memory GDK_BACKEND=x11 G_DEBUG=fatal-criticals
export BUFER_TEST_LAUNCHER=./buferturn
if [ "${BUFER_TEST_SYSTEM_INSTALL:-0}" = 1 ]; then
    export BUFER_TEST_LAUNCHER=/usr/bin/buferturn
    case "$("$BUFER_TEST_LAUNCHER" --version)" in "BuferTURN 1.0.0-rc.2"|"BuferTURN 1.0.0-rc.3") ;; *) exit 1 ;; esac
elif [ -e dist/BuferTURN-1.0.0-rc.2-linux-all.deb ]; then
    dpkg-deb -x dist/BuferTURN-1.0.0-rc.2-linux-all.deb "$sandbox/package"
    export BUFER_TEST_LAUNCHER="$sandbox/package/usr/bin/buferturn"
    export XDG_DATA_DIRS="$sandbox/package/usr/share:/usr/local/share:/usr/share"
fi
timeout 90s xvfb-run -a -s '-screen 0 1280x800x24 -nolisten tcp' \
    dbus-run-session -- sh -ec '
        printf "%s" "disposable-fixture" | gnome-keyring-daemon --unlock --components=secrets >/dev/null
        gnome-keyring-daemon --start --components=secrets >/dev/null
        /usr/bin/python3 tests/gtk_online.py
    '
