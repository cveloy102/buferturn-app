#!/usr/bin/env bash
# Identical sources and JDK/SDK versions, different checkout and wall-clock paths.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
version=$(sed -n 's/^versionName=//p' version.properties)
name="BuferTURN-$version-android-unsigned.apk"
bash build.sh release
mkdir -p "$temp/second/app"
cp version.properties build.sh "$temp/second/"
cp -R app/src "$temp/second/app/"
TZ=Asia/Omsk bash "$temp/second/build.sh" release
cmp "build/$name" "$temp/second/build/$name"
sha256sum "build/$name"
echo "OK: independent unsigned APK rebuild matched byte for byte"
