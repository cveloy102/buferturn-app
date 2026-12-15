#!/usr/bin/env bash
# Exercise the release entry point in a scratch copy. Never sign a distributable
# package with this ephemeral identity; --emulator output stays on the CI runner.
set +x
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
if [[ $# -gt 0 ]]; then
  [[ $# == 1 && $1 == --emulator && ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted ]] || exit 2
fi
testdir=$(mktemp -d)
trap 'rm -rf "$testdir"' EXIT
app="$testdir/repo/apps/android"
mkdir -p "$app/build"
version=$(sed -n 's/^versionName=//p' version.properties)
base="BuferTURN-$version-android"
cp sign.sh version.properties "$app/"
cp "build/$base-unsigned.apk" "$app/build/"
openssl rand -hex 32 > "$testdir/pass"
keytool -genkeypair -noprompt -keystore "$testdir/test.p12" -alias candidate -keyalg RSA -keysize 3072 \
  -storetype PKCS12 -storepass:file "$testdir/pass" -dname 'CN=BuferTURN Test Only' -validity 7
pin=$(keytool -exportcert -keystore "$testdir/test.p12" -storepass:file "$testdir/pass" \
      -alias candidate | sha256sum | cut -d' ' -f1)
if bash "$app/sign.sh" "$testdir/test.p12" candidate "$(printf '%064d' 0)" "$testdir/pass" > /dev/null 2>&1; then
  echo 'Signing accepted the wrong certificate.' >&2
  exit 1
fi
test ! -e "$app/build/$base.apk"
bash "$app/sign.sh" "$testdir/test.p12" candidate "$pin" "$testdir/pass"
if [[ $# == 1 ]]; then cp "$app/build/$base.apk" "build/$base-test.apk"; fi
echo 'OK: non-debug release, wrong certificate refused, temporary v2/v3 signatures verified'
