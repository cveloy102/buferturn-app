#!/bin/sh
# Run only under python -m server.tests.loopback, never against a configured server.
set -eu
cd "$(dirname "$0")/.."
: "${BUFERTEST_URL:?Use server.tests.loopback}"
: "${BUFERTEST_INVITE:?The fixture must issue one fresh invitation}"
export GIO_USE_VFS=local GTK_USE_PORTAL=0 GIO_USE_VOLUME_MONITOR=unix
unset DISPLAY WAYLAND_DISPLAY WAYLAND_SOCKET DBUS_SESSION_BUS_ADDRESS XAUTHORITY GNOME_KEYRING_CONTROL
unset GDK_SCALE GDK_DPI_SCALE GTK_MODULES GTK_PATH
. ./tests/select-package.sh
export NO_AT_BRIDGE=1
export GSETTINGS_BACKEND=memory GDK_BACKEND=x11 G_DEBUG=fatal-criticals
timeout 90s xvfb-run -a -s '-screen 0 1280x800x24 -nolisten tcp' \
    dbus-run-session -- sh -ec '
        printf "%s" "disposable-fixture" | gnome-keyring-daemon --unlock --components=secrets >/dev/null
        gnome-keyring-daemon --start --components=secrets >/dev/null
        /usr/bin/python3 tests/gtk_online.py
    '
