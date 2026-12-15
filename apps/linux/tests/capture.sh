#!/bin/sh
# Use a private, fresh output directory and disposable bus/display for fixtures only.
set -eu
cd "$(dirname "$0")/.."
umask 077
out=$(mktemp -d)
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
elif [ -e dist/BuferTURN-1.0.0-rc.2-linux-all.deb ]; then
    dpkg-deb -x dist/BuferTURN-1.0.0-rc.2-linux-all.deb "$sandbox/package"
    export BUFER_TEST_LAUNCHER="$sandbox/package/usr/bin/buferturn"
fi
echo "Synthetic screenshots: $out"
for dpi in 96 120 156; do
    export BUFER_TEST_DPI=$dpi
    timeout 18s xvfb-run -a -s '-screen 0 2560x1600x24 -nolisten tcp' \
        dbus-run-session -- /usr/bin/python3 tests/capture.py "$out"
done
