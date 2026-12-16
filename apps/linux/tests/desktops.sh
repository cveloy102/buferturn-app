#!/bin/sh
# Optional deeper validation on an actual Xfce panel and headless wlroots/Sway.
set -eu
cd "$(dirname "$0")/.."
export GIO_USE_VFS=local GTK_USE_PORTAL=0 GIO_USE_VOLUME_MONITOR=unix
unset DISPLAY WAYLAND_DISPLAY WAYLAND_SOCKET DBUS_SESSION_BUS_ADDRESS XAUTHORITY GNOME_KEYRING_CONTROL
unset GDK_SCALE GDK_DPI_SCALE GTK_MODULES GTK_PATH SWAYSOCK SESSION_MANAGER XDG_CURRENT_DESKTOP
. ./tests/select-package.sh
export NO_AT_BRIDGE=1
export GSETTINGS_BACKEND=memory
export G_DEBUG=fatal-criticals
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
