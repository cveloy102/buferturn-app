#!/bin/bash
# Non-destructive distribution check. Does not launch anything.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
[[ "$(uname -s)" == Darwin ]]
[[ $# -eq 2 && -f "$1" && ! -L "$1" && ! -e "$2" && ! -L "$2" ]]
artifact="$(cd "$(dirname "$1")" && pwd -P)/$(basename "$1")"
name="$(basename "$artifact")"
[[ "$name" == BuferTURN-1.0.0-macos-universal.dmg ]]
publisher_dir="$(dirname "$artifact")"
read -r expected expected_name <"$publisher_dir/SHA256SUMS.txt"
[[ "$expected" =~ ^[0-9a-f]{64}$ && "$expected_name" == "$name" ]]
[[ "$(shasum -a 256 "$artifact" | awk '{print $1}')" == "$expected" ]]
mkdir "$2"
sandbox="$(cd "$2" && pwd -P)"
mount="$sandbox/mount"
copy="$sandbox/BuferTURN.app"
mkdir "$mount"
attached=no
trap 'if [[ "$attached" == yes ]]; then /usr/bin/hdiutil detach "$mount" >/dev/null || true; fi' EXIT
/usr/bin/hdiutil verify "$artifact"
/usr/bin/hdiutil attach -readonly -nobrowse -mountpoint "$mount" "$artifact"
attached=yes
[[ -d "$mount/BuferTURN.app" && -L "$mount/Applications" ]]
[[ "$(readlink "$mount/Applications")" == /Applications ]]
[[ -f "$mount/README.txt" ]]
[[ -f "$mount/BuferTURN.app/Contents/Resources/LICENSE" ]]
[[ -f "$mount/BuferTURN.app/Contents/Resources/NOTICE.txt" ]]
codesign --verify --deep --strict --all-architectures --verbose=2 "$mount/BuferTURN.app"
ditto "$mount/BuferTURN.app" "$copy"
diff -qr "$mount/BuferTURN.app" "$copy"
codesign --verify --deep --strict --all-architectures --verbose=2 "$copy"
codesign -dv --verbose=4 "$copy" >"$sandbox/codesign.txt" 2>&1
grep -Fxq 'Signature=adhoc' "$sandbox/codesign.txt"
grep -Fxq 'TeamIdentifier=not set' "$sandbox/codesign.txt"
exe="$copy/Contents/MacOS/BuferTURN"
lipo "$exe" -verify_arch x86_64 arm64
lipo "$exe" -info
for a in x86_64 arm64; do
    xcrun vtool -arch "$a" -show-build "$exe" | tee "$sandbox/minimum-$a.txt"
    grep -Eq '^[[:space:]]*minos 13\.0(\.0)?[[:space:]]*$' "$sandbox/minimum-$a.txt"
done
plist="$copy/Contents/Info.plist"
[[ "$(plutil -extract CFBundleIdentifier raw "$plist")" == io.github.cveloy102.buferturn.macos ]]
[[ "$(plutil -extract CFBundleVersion raw "$plist")" == 10000 ]]
[[ "$(plutil -extract BuferTURNVersion raw "$plist")" == 1.0.0 ]]
/usr/bin/hdiutil detach "$mount"
attached=no
printf 'PASS packaged DMG SHA-256: %s\n' "$expected"
printf 'PASS mounted and copied universal application: %s\n' "$copy"
