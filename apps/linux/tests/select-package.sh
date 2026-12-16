# Sourced by the isolated GTK fixtures after cd to apps/linux.
# Only use trusted local packages. No branch installs anything on the host.
sandbox=$(mktemp -d)
# The disposable FUSE document portal and Xfce settings writer can outlive
# their session bus briefly. Retry only removal of the new test directory.
cleanup() {
    for delay in 0.1 0.2 0.4 0.8; do
        sleep "$delay"
        rm -rf -- "$sandbox" 2>/dev/null && return 0
    done
    rm -rf -- "$sandbox"
}
trap cleanup EXIT
export HOME="$sandbox" XDG_RUNTIME_DIR="$sandbox" XDG_DATA_HOME="$sandbox/data"
export XDG_CONFIG_HOME="$sandbox/config" XDG_CACHE_HOME="$sandbox/cache"
export BUFER_TEST_LAUNCHER=./buferturn
package=${BUFER_TEST_DEB:-}
if [ "${BUFER_TEST_SYSTEM_INSTALL:-0}" = 1 ]; then
    [ -z "$package" ] || { echo "Choose system or fixture DEB, not both" >&2; exit 2; }
    export BUFER_TEST_LAUNCHER=/usr/bin/buferturn
    case "$("$BUFER_TEST_LAUNCHER" --version)" in
        "BuferTURN 1.0.0-rc.2"|"BuferTURN 1.0.0-rc.3"|"BuferTURN 1.0.0-rc.4"|"BuferTURN 1.0.0") ;;
        *) exit 1 ;;
    esac
else
    # Keep the implicit RC.2 path for older CI, but let QA name the exact
    # artifact explicitly so testing a later build cannot silently run RC.2.
    if [ -z "$package" ] && [ -f dist/BuferTURN-1.0.0-rc.2-linux-all.deb ]; then
        package=dist/BuferTURN-1.0.0-rc.2-linux-all.deb
    fi
    if [ -n "$package" ]; then
        test -f "$package"
        test "$(dpkg-deb -f "$package" Package)" = buferturn
        dpkg-deb -x "$package" "$sandbox/package"
        export BUFER_TEST_LAUNCHER="$sandbox/package/usr/bin/buferturn"
        export PATH="$sandbox/package/usr/bin:$PATH"
        export XDG_DATA_DIRS="$sandbox/package/usr/share:/usr/local/share:/usr/share"
        expected=$(dpkg-deb -f "$package" Version | tr '~' '-')
        test "$("$BUFER_TEST_LAUNCHER" --version)" = "BuferTURN $expected"
        echo "Linux: extracted DEB $expected"
    fi
fi
