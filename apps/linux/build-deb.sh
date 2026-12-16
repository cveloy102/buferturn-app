#!/bin/sh
# No network, root, active keyring or display required.
set -eu
cd "$(dirname "$0")"
umask 022
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
chmod 0755 "$stage"
mkdir -p "$stage/DEBIAN"
update_mode=${BUFER_BUILD_UPDATE_MODE:-off}
case "$update_mode" in
    off) output=dist; polkit_recommendation=', pkexec' ;;
    github-digest) output=dist/github-digest; polkit_recommendation='' ;;
    *) echo 'Unsupported Linux build update mode (off|github-digest)' >&2; exit 2 ;;
esac
if [ "$update_mode" = github-digest ] && [ ! -s ../../LICENSE ]; then
    echo 'A digest release build requires the reviewed root LICENSE.' >&2; exit 2
fi
mkdir -p "$output"
candidate=rc.2
if [ "$#" -gt 0 ]; then
    [ "$#" -eq 2 ] && [ "$1" = --candidate ] || { echo "Usage: $0 [--candidate rc.2|rc.3|rc.4|stable]" >&2; exit 2; }
    candidate=$2
fi
channel=rc
case "$candidate" in
    rc.2) build=9902 ;;
    rc.3) build=9903 ;;
    rc.4) build=9904 ;;
    stable)
        # Match the shared release version; keep the version and build in
        # .deb control, the launcher, and the digest policy in agreement.
        [ "$(cat ../../VERSION)" = 1.0.0 ] || {
            echo 'Stable Linux build requires root VERSION=1.0.0' >&2
            exit 2
        }
        build=10000
        channel=stable
        ;;
    *) echo 'Unsupported build candidate' >&2; exit 2 ;;
esac
if [ "$channel" = stable ]; then
    display_version=1.0.0
    version=$display_version
    changelog_note='Build the native Debian stable release.'
else
    display_version="1.0.0-$candidate"
    version="1.0.0~$candidate"
    changelog_note='Build a native Debian release candidate with its own versioned profile.'
fi
dpkg --validate-version "$version"
source_commit=${BUFER_SOURCE_COMMIT:-$(git rev-parse HEAD 2>/dev/null || true)}
packaging_commit=${BUFER_PACKAGING_COMMIT:-$source_commit}
for commit in "$source_commit" "$packaging_commit"; do
    printf '%s\n' "$commit" | grep -Eq '^[a-f0-9]{40}$' || {
        echo 'Exact source and packaging commits are required (see BUFER_SOURCE_COMMIT).' >&2; exit 2;
    }
done
# A fixed epoch per source release makes the package reproducible from a ZIP too.
export SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-1797120000}"
desktop-file-validate io.buferturn.app.desktop
install -d "$stage/usr/bin" "$stage/usr/lib/buferturn" "$stage/usr/share/doc/buferturn"
install -m 0644 update_meta.py update_transport.py update_deb.py update_flow.py update_ui.py \
    "$stage/usr/lib/buferturn/"
sed -e "s/^UPDATE_MODE = .*/UPDATE_MODE = \"$update_mode\"/" -e "s/^CURRENT_VERSION = .*/CURRENT_VERSION = \"$display_version\"/" \
    -e "s/^CURRENT_BUILD = .*/CURRENT_BUILD = $build/" -e "s/^UPDATE_CHANNEL = .*/UPDATE_CHANNEL = \"$channel\"/" update_identity.py > "$stage/usr/lib/buferturn/update_identity.py"
chmod 0644 "$stage/usr/lib/buferturn/update_identity.py"
if [ "$update_mode" = off ]; then
    install -Dm0644 io.buferturn.app.install-update.policy "$stage/usr/share/polkit-1/actions/io.buferturn.app.install-update.policy"
    install -m 0755 apply-deb-update "$stage/usr/lib/buferturn/apply-deb-update"
fi
install -m 0644 feed.py links.py exchange.py widgets.py desktop.py history.py menu.py panel.py sync.py tray.py vault.py preferences.py style.css "$stage/usr/lib/buferturn/"
# Timestamp-based .pyc validation uses whole seconds and source size. RC.2
# and RC.3 have equally long version strings; a shared SOURCE_DATE_EPOCH can
# therefore resurrect an older build in a writable installation. Give *all*
# modules a reproducible build-specific mtime, below dpkg's timestamp clamp.
# Anchor at the start of the 2026 release year, not the current build clock.
module_stamp=$((1767225600 + build))
if [ "$module_stamp" -gt "$SOURCE_DATE_EPOCH" ]; then
    # Also support a deliberately older source epoch in reproducibility tests.
    module_stamp=$((SOURCE_DATE_EPOCH - build))
    [ "$module_stamp" -ge 0 ] || { echo "SOURCE_DATE_EPOCH too early" >&2; exit 2; }
fi
touch --date="@$module_stamp" "$stage/usr/lib/buferturn/"*.py
install -m 0755 buferturn "$stage/usr/lib/buferturn/buferturn"
install -d "$stage/usr/lib/buferturn/fonts"
install -m 0644 fonts/Inter*.ttf "$stage/usr/lib/buferturn/fonts/"
ln -s ../lib/buferturn/buferturn "$stage/usr/bin/buferturn"
install -Dm0644 io.buferturn.app.desktop "$stage/usr/share/applications/io.buferturn.app.desktop"
install -Dm0644 icons/qa-copies.svg "$stage/usr/share/icons/hicolor/scalable/apps/io.buferturn.app.svg"
install -Dm0644 icons/qa-copies-tray.svg "$stage/usr/lib/buferturn/icons/qa-copies-tray.svg"
install -m 0644 ru.hl100.BuferTurn.svg "$stage/usr/lib/buferturn/icons/qa-classic.svg"
install -d "$stage/usr/share/man/man1"
gzip -9n < buferturn.1 > "$stage/usr/share/man/man1/buferturn.1.gz"
doc="$stage/usr/share/doc/buferturn"
cat > "$doc/BUILD-INFO" <<BUILDINFO
Source: https://github.com/cveloy102/buferturn-app
Commit: $source_commit
Packaging-Commit: $packaging_commit
Application-ID: io.buferturn.app
Package: buferturn
Architecture: all
Version: $display_version
Debian-Version: $version
Build: $build
Update-Mode: $update_mode
BUILDINFO
gzip -9n < README.md > "$doc/README.md.gz"
gzip -9n < UPDATER.md > "$doc/UPDATER.md.gz"
gzip -9n < MIGRATION.md > "$doc/MIGRATION.md.gz"
cat > "$doc/NOTICE" <<'NOTICE'
BuferTURN for Linux
Copyright (c) 2026 BuferTURN contributors

This DEB includes Inter Display Black and Inter Medium under the SIL Open Font
License 1.1. See OFL-Inter.txt. JetBrains Mono is optional and not bundled.
Python, GTK/GI, cryptography, Pillow and system tools are supplied by the host
distribution. They are not part of this DEB.
NOTICE
install -m 0644 fonts/OFL-Inter.txt "$doc/OFL-Inter.txt"
if [ -f ../../LICENSE ]; then
    grep -Fxq 'MIT License' ../../LICENSE || {
        echo 'Expected the approved MIT text in the source checkout.' >&2; exit 2;
    }
    install -m 0644 ../../LICENSE "$doc/LICENSE"
    printf '\nFirst-party code is under the MIT License. See LICENSE.\n' >> "$doc/NOTICE"
else
    printf '\nPrivate rehearsal source without the approved licence file.\n' >> "$doc/NOTICE"
fi
{
    printf '%s\n' 'Source: https://github.com/cveloy102/buferturn-app'
    cat "$doc/NOTICE"
    if [ -f "$doc/LICENSE" ]; then
        printf '\n'
        cat "$doc/LICENSE"
    fi
    printf '\n'
    cat "$doc/OFL-Inter.txt"
} > "$doc/copyright"
cat <<CHANGELOG | gzip -9n > "$doc/changelog.gz"
buferturn ($version) unstable; urgency=medium

  * $changelog_note

 -- BuferTURN developers <buferturn@users.noreply.github.com>  Tue, 15 Dec 2026 00:00:00 +0000
CHANGELOG
cat > "$stage/DEBIAN/control" <<CONTROL
Package: buferturn
Version: $version
Architecture: all
X-Buferturn-Build: $build
Section: utils
Priority: optional
Installed-Size: $(du -sk --apparent-size "$stage/usr" | cut -f1)
Maintainer: BuferTURN developers <buferturn@users.noreply.github.com>
Depends: python3 (>= 3.10), python3-gi, gir1.2-gtk-3.0, python3-cryptography, python3-pil, ca-certificates, adwaita-icon-theme, librsvg2-common
Recommends: gir1.2-secret-1, gir1.2-gtklayershell-0.1, fonts-jetbrains-mono$polkit_recommendation
Description: compact clipboard panel for text and PNG images
 A native GTK panel for explicit, encrypted clipboard exchange.
 The shared group history is bounded and cached in memory.
 Optional device credentials use the desktop Secret Service.
CONTROL
dest="$output/BuferTURN-$display_version-linux-all.deb"
dpkg-deb --root-owner-group -Zxz --build "$stage" "$dest"
# Validate the actual package, including symlink resolution from outside the source tree.
dpkg-deb --extract "$dest" "$stage/check"
test "$(cd / && "$stage/check/usr/bin/buferturn" --version)" = "BuferTURN $display_version"
test "$(dpkg-deb -f "$dest" Architecture)" = all
test "$(dpkg-deb -f "$dest" Version)" = "$version"
desktop-file-validate "$stage/check/usr/share/applications/io.buferturn.app.desktop"
test "$(dpkg-deb -f "$dest" Package)" = "buferturn"
test "$(dpkg-deb -f "$dest" X-Buferturn-Build)" = "$build"
if [ "$update_mode" = github-digest ]; then
    test ! -e "$stage/check/usr/lib/buferturn/apply-deb-update"
    test ! -e "$stage/check/usr/share/polkit-1/actions/io.buferturn.app.install-update.policy"
fi
