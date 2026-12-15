#!/usr/bin/env bash
# Explicitly disposable *private prerelease* identity. Never used for stable updates.
set +x
set -euo pipefail
umask 077
cd "$(dirname "$0")"
version=$(sed -n 's/^versionName=//p' version.properties)
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+-rc\.[1-9][0-9]*$ ]] ||
  { echo 'Disposable signing is restricted to RC versions.' >&2; exit 2; }
base="build/BuferTURN-$version-android"
[[ -f "$base-unsigned.apk" && ! -e "$base.apk" ]] ||
  { echo 'Build an unsigned candidate first. Existing signed candidates are never replaced.' >&2; exit 2; }
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
openssl rand -hex 32 > "$temp/pass"
keytool -genkeypair -noprompt -keystore "$temp/rc.p12" -alias buferturn-rc -keyalg RSA -keysize 3072 \
  -storetype PKCS12 -storepass:file "$temp/pass" -dname 'CN=BuferTURN Private RC Test' -validity 1825
pin=$(keytool -exportcert -keystore "$temp/rc.p12" -storepass:file "$temp/pass" \
      -alias buferturn-rc | sha256sum | cut -d' ' -f1)
bash sign.sh "$temp/rc.p12" buferturn-rc "$pin" "$temp/pass"
echo 'PRIVATE RC ONLY: test key will be deleted; a future differently signed update requires uninstall.'
