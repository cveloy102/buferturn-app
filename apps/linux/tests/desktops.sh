#!/bin/sh
# Optional deeper validation on an actual Xfce panel and headless wlroots/Sway.
set -eu
cd "$(dirname "$0")/.."
sandbox=$(mktemp -d)
# dbus-run-session stops the bus before the auto-activated xfconfd
# finishes writing its final XML. Never race that write, retry only this
# disposable test directory's teardown, and propagate any persistent error.
cleanup() {
    for delay in 0.1 0.2 0.4 0.8; do
        sleep "$delay"
        rm -rf -- "$sandbox" 2>/dev/null && return 0
    done
    rm -rf -- "$sandbox"
}
trap cleanup EXIT
export GIO_USE_VFS=local GTK_USE_PORTAL=0 GIO_USE_VOLUME_MONITOR=unix
unset DISPLAY WAYLAND_DISPLAY WAYLAND_SOCKET DBUS_SESSION_BUS_ADDRESS XAUTHORITY GNOME_KEYRING_CONTROL
unset GDK_SCALE GDK_DPI_SCALE GTK_MODULES GTK_PATH SWAYSOCK SESSION_MANAGER XDG_CURRENT_DESKTOP
export HOME="$sandbox" XDG_DATA_HOME="$sandbox/data" XDG_CONFIG_HOME="$sandbox/config"
export XDG_CACHE_HOME="$sandbox/cache" XDG_RUNTIME_DIR="$sandbox" NO_AT_BRIDGE=1
export GSETTINGS_BACKEND=memory BUFER_TEST_LAUNCHER=./buferturn
export G_DEBUG=fatal-criticals
if [ "${BUFER_TEST_SYSTEM_INSTALL:-0}" = 1 ]; then
    export BUFER_TEST_LAUNCHER=/usr/bin/buferturn
    case "$("$BUFER_TEST_LAUNCHER" --version)" in "BuferTURN 1.0.0-rc.2"|"BuferTURN 1.0.0-rc.3") ;; *) exit 1 ;; esac
elif [ -e dist/BuferTURN-1.0.0-rc.2-linux-all.deb ]; then
    dpkg-deb -x dist/BuferTURN-1.0.0-rc.2-linux-all.deb "$sandbox/package"
    export BUFER_TEST_LAUNCHER="$sandbox/package/usr/bin/buferturn"
    export PATH="$sandbox/package/usr/bin:$PATH"
    export XDG_DATA_DIRS="$sandbox/package/usr/share:/usr/local/share:/usr/share"
fi
case "${1:-}" in
    xfce)
        export GDK_BACKEND=x11 XDG_SESSION_TYPE=x11 XDG_CURRENT_DESKTOP=XFCE
        timeout 50s xvfb-run -a -s '-screen 0 1920x1200x24 -nolisten tcp' \
            dbus-run-session -- /usr/bin/python3 tests/xfce.py
        ;;
    sway)
        export WLR_BACKENDS=headless WLR_RENDERER=pixman WLR_HEADLESS_OUTPUTS=1
        export WLR_NO_HARDWARE_CURSORS=1 WLR_LIBINPUT_NO_DEVICES=1
        export GDK_BACKEND=wayland XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=sway
        printf '%s\n' 'output * mode 1280x800' 'default_border none' > "$sandbox/sway.conf"
        timeout 50s dbus-run-session -- sh -ec '
            sway -c "$HOME/sway.conf" >"$HOME/sway.log" 2>&1 &
            compositor=$!
            trap "kill $compositor 2>/dev/null || true" EXIT
            for i in $(seq 1 80); do
                for display in "$HOME"/wayland-*; do
                    [ ! -S "$display" ] || export WAYLAND_DISPLAY="${display##*/}"
                done
                for ipc in "$HOME"/sway-ipc.*.sock; do
                    [ ! -S "$ipc" ] || export SWAYSOCK="$ipc"
                done
                [ -z "$WAYLAND_DISPLAY" ] || [ -z "$SWAYSOCK" ] || break
                kill -0 "$compositor" 2>/dev/null || { cat "$HOME/sway.log"; exit 1; }
                sleep 0.1
            done
            # Keep a keyboard attached while the shorter wtype actions finish and exit.
            wtype -s 100 -k Shift_L -s 35000 &
            keyboard=$!
            trap "kill $keyboard $compositor 2>/dev/null || true; wait $compositor 2>/dev/null || true" EXIT
            /usr/bin/python3 tests/wayland.py
            /usr/bin/python3 tests/session.py wayland
        '
        ;;
    *) echo "Use tests/desktops.sh xfce or tests/desktops.sh sway" >&2; exit 2 ;;
esac
