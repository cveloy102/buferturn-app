#!/bin/bash
# Release build only. This recipe never launches or installs the application.
set -euo pipefail
umask 022
cd "$(dirname "$0")/.."
[[ "$(uname -s)" == Darwin ]]
[[ $# -le 1 ]]

app_name=BuferTURN.app
bundle_id=io.github.cveloy102.buferturn.macos
version=1.0.0
build=10000
volname='BuferTURN macOS'
image="BuferTURN-$version-macos-universal.dmg"
final="${1:-"$PWD/dist/macos-release"}"
[[ "$final" != / && "$final" != */ && ! -e "$final" && ! -L "$final" ]]
parent="$(dirname "$final")"
mkdir -p "$parent"
parent="$(cd "$parent" && pwd -P)"
final="$parent/$(basename "$final")"
source_commit="$(git rev-parse HEAD)"
[[ "$source_commit" =~ ^[0-9a-f]{40,64}$ ]]
[[ -z "$(git status --porcelain --untracked-files=normal -- .)" ]]

tmp="$(mktemp -d "$parent/.release-build.XXXXXX")"
trap 'rm -rf -- "$tmp"' EXIT
tree="$tmp/volume"
out="$tmp/output"
app="$tree/$app_name"
plist="$app/Contents/Info.plist"
exe="$app/Contents/MacOS/BuferTURN"
resources="$app/Contents/Resources"
mkdir -p "$out" "$app/Contents/MacOS" "$resources/Fonts" "$tmp/iconset/BuferTURN.iconset"

plutil -lint -- Info.plist
cp Info.plist "$plist"
cp LICENSE NOTICE.txt "$resources/"
cp Fonts/Inter-Display-Black.ttf Fonts/Inter-Medium.ttf Fonts/JetBrainsMono-Medium.ttf \
    Fonts/OFL-Inter.txt Fonts/OFL-JetBrainsMono.txt "$resources/Fonts/"
swift Scripts/Icon.swift "$tmp/iconset/BuferTURN.iconset"
iconutil -c icns "$tmp/iconset/BuferTURN.iconset" -o "$resources/BuferTURN.icns"

parts=()
for arch in arm64 x86_64; do
    scratch="$tmp/swift-$arch"
    args=(--scratch-path "$scratch" --arch "$arch" -c release)
    # Fresh scratch, no inherited QA compiler flags and no externally
    # supplied Swift build options. Sanitize debug paths before stripping.
    swift build "${args[@]}" --jobs 3 --product BuferTURN \
        -Xswiftc -gnone -Xswiftc -debug-prefix-map -Xswiftc "$PWD=."
    dir="$(swift build "${args[@]}" --show-bin-path)"
    parts+=("$dir/BuferTURN")
done
lipo -create "${parts[@]}" -output "$exe"
/usr/bin/strip -S -x "$exe"
codesign --force --sign - --options runtime --timestamp=none "$app"
codesign --verify --deep --strict --all-architectures --verbose=2 "$app"
codesign -dv --verbose=4 "$app" 2>"$tmp/signature"
grep -Fxq 'Signature=adhoc' "$tmp/signature"
grep -Fxq 'TeamIdentifier=not set' "$tmp/signature"
[[ "$(plutil -extract CFBundleIdentifier raw "$plist")" == "$bundle_id" ]]
[[ "$(plutil -extract CFBundleVersion raw "$plist")" == "$build" ]]
[[ "$(plutil -extract BuferTURNVersion raw "$plist")" == "$version" ]]
[[ "$(plutil -extract LSMinimumSystemVersion raw "$plist")" == '13.0' ]]
[[ "$(plutil -extract LSUIElement raw "$plist")" == true ]]
lipo "$exe" -verify_arch arm64 x86_64
lipo -info "$exe"

(cd "$app" && find . -type f -print | sed 's#^\./##' | LC_ALL=C sort) >"$tmp/bundle-files"
cat >"$tmp/expected-files" <<'EXPECTED_FILES'
Contents/Info.plist
Contents/MacOS/BuferTURN
Contents/Resources/BuferTURN.icns
Contents/Resources/Fonts/Inter-Display-Black.ttf
Contents/Resources/Fonts/Inter-Medium.ttf
Contents/Resources/Fonts/JetBrainsMono-Medium.ttf
Contents/Resources/Fonts/OFL-Inter.txt
Contents/Resources/Fonts/OFL-JetBrainsMono.txt
Contents/Resources/LICENSE
Contents/Resources/NOTICE.txt
Contents/_CodeSignature/CodeResources
EXPECTED_FILES
diff -u "$tmp/expected-files" "$tmp/bundle-files"
[[ -z "$(find "$app" -type l -print)" ]]

for arch in arm64 x86_64; do
    xcrun vtool -arch "$arch" -show-build "$exe" >"$tmp/load-$arch"
    grep -Eq '^[[:space:]]*platform MACOS[[:space:]]*$' "$tmp/load-$arch"
    grep -Eq '^[[:space:]]*minos 13\.0(\.0)?[[:space:]]*$' "$tmp/load-$arch"
    lipo "$exe" -thin "$arch" -output "$tmp/verify-$arch"
    /usr/bin/strings -a "$tmp/verify-$arch" >"$tmp/strings-$arch"
    /usr/bin/otool -L "$tmp/verify-$arch" >"$tmp/libs-$arch"
    # Deny QA sources/hooks/namespaces, synthetic test strings, configured
    # numeric hosts and inline connection/invite credentials. Never emit a match.
    if grep -aiEq -- \
       '--qa-|BUFERTEST_|\.example\.invalid|/Users/|https://[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+|BEGIN [A-Z ]*PRIVATE KEY|github_pat_|ghp_|(ct2|dt2)\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}' \
       "$tmp/strings-$arch" || grep -qiE 'testing|xctest|cryptoswift' "$tmp/libs-$arch"; then
        printf 'Unexpected QA, host, non-system linkage or sensitive marker in %s image.\n' "$arch" >&2
        exit 1
    fi
    grep -Fxq "$bundle_id" "$tmp/strings-$arch"
    printf 'Release checks passed: %s, min macOS 13.0.\n' "$arch"
done

ln -s /Applications "$tree/Applications"
cp Install.txt "$tree/README.txt"
/usr/bin/hdiutil create -fs HFS+ -volname "$volname" -srcfolder "$tree" -format UDZO "$out/$image"
/usr/bin/hdiutil verify "$out/$image"
cp README.md "$out/README.md"
cp NOTICE.txt "$out/NOTICE.txt"
cp LICENSE "$out/LICENSE"
(cd "$out" && shasum -a 256 "$image" >SHA256SUMS.txt)
python3 - "$out" "$image" "$version" "$build" "$bundle_id" "$source_commit" <<'PY'
import hashlib, json, pathlib, sys
out, name, version, build, identifier, commit = sys.argv[1:]
out = pathlib.Path(out)
dmg = out / name
meta = {
    "schema": 1,
    "product": "BuferTURN for macOS",
    "channel": "stable",
    "version": version,
    "build": int(build),
    "source_commit": commit,
    "bundle_identifier": identifier,
    "minimum_macos": "13.0",
    "architectures": ["x86_64", "arm64"],
    "artifact": {"file": name, "bytes": dmg.stat().st_size,
                 "sha256": hashlib.sha256(dmg.read_bytes()).hexdigest(),
                 "type": "DMG/UDZO"},
    "app_signature": "ad hoc",
    "developer_id": False,
    "notarized": False,
    "auto_update": False,
    }
(out / "artifact-manifest.json").write_text(json.dumps(meta, indent=2) + "\n")
PY

mv "$out" "$final"
printf 'macOS DMG staged, not installed or published: %s\n' "$final/$image"
cat "$final/SHA256SUMS.txt"
