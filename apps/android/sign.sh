#!/usr/bin/env bash
# Offline only. Never read a release key or password from source control or arguments.
set +x
set -euo pipefail
umask 077
if [[ $# != 3 && $# != 4 ]]; then
  echo 'Usage: bash sign.sh /private/stable.p12 alias CERTIFICATE_SHA256 [/private/password-file]' >&2
  exit 2
fi
keystore=$(realpath -e -- "$1")
alias=$2
pin=${3//:/}
pin=${pin,,}
[[ $pin =~ ^[0-9a-f]{64}$ && -n "$alias" ]] || { echo "Invalid certificate fingerprint or alias." >&2; exit 2; }
if [[ $# == 4 ]]; then password=$(realpath -e -- "$4"); fi
cd "$(dirname "$0")"
sdk="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}"
bt="$sdk/build-tools/35.0.0"
version=$(sed -n 's/^versionName=//p' version.properties)
code=$(sed -n 's/^versionCode=//p' version.properties)
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+(-rc\.[1-9][0-9]*)?$ && $code =~ ^[1-9][0-9]*$ ]]
base="build/BuferTURN-$version-android"
src="$base-unsigned.apk"
root=$(cd ../.. && pwd -P)
private_file() {
  [[ -f $1 && -O $1 && $1 != "$root"/* ]] && (( (8#$(stat -c %a -- "$1") & 077) == 0 )) ||
    { echo "Keep private files outside the checkout and limit access to the owner (chmod 600)." >&2; exit 1; }
}
private_file "$keystore"
pass=()
if [[ -n ${password:-} ]]; then
  private_file "$password"
  pass=(--ks-pass "file:$password")
elif [[ ! -t 0 ]]; then
  echo 'Use a private terminal or a protected password file.' >&2
  exit 1
fi
badging=$("$bt/aapt2" dump badging "$src")
grep -Fq "package: name='io.buferturn.app' versionCode='$code' versionName='$version'" <<< "$badging"
if grep -Fq 'application-debuggable' <<< "$badging"; then echo 'Not a release build.' >&2; exit 1; fi
if "$bt/apksigner" verify "$src" >/dev/null 2>&1; then echo 'Input is already signed.' >&2; exit 1; fi
work=$(mktemp -d "$PWD/build/sign.XXXXXX")
trap 'rm -rf "$work"' EXIT
"$bt/apksigner" sign --ks "$keystore" --ks-type PKCS12 --ks-key-alias "$alias" "${pass[@]}" \
  --v1-signing-enabled false --v2-signing-enabled true --v3-signing-enabled true --v4-signing-enabled false \
  --out "$work/signed.apk" "$src"
details=$("$bt/apksigner" verify --verbose --print-certs "$work/signed.apk")
actual=$(sed -n 's/^Signer #1 certificate SHA-256 digest: //p' <<< "$details")
[[ $actual == "$pin" ]] || { echo 'Certificate does not match the pinned signing identity.' >&2; exit 1; }
grep -q '^Verified using v1 .*: false$' <<< "$details"
grep -q '^Verified using v2 .*: true$' <<< "$details"
grep -q '^Verified using v3 .*: true$' <<< "$details"
"$bt/zipalign" -c 4 "$work/signed.apk"
mv "$work/signed.apk" "$base.apk"
echo "Verified signing certificate SHA-256: $actual"
sha256sum "$base.apk"
