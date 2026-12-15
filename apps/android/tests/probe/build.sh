#!/usr/bin/env bash
# Produce a disposable second package. No app signing, permission or network configuration is shared.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
sdk="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}"
bt="$sdk/build-tools/35.0.0"
platform="$sdk/platforms/android-35/android.jar"
mkdir -p ../../build
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/classes" "$tmp/dex"
"$bt/aapt2" link -I "$platform" -o "$tmp/base.apk" --manifest AndroidManifest.xml \
  --min-sdk-version 26 --target-sdk-version 35 --version-code 1 --version-name 1
java -m jdk.compiler/com.sun.tools.javac.Main -source 8 -target 8 -Xlint:-options -encoding UTF-8 \
  -bootclasspath "$platform:$bt/core-lambda-stubs.jar" -d "$tmp/classes" Probe.java Picture.java
"$bt/d8" --min-api 26 --lib "$platform" --output "$tmp/dex" "$tmp"/classes/io/buferturn/probe/*.class
zip -q -j "$tmp/base.apk" "$tmp/dex/classes.dex"
"$bt/zipalign" -f -p 4 "$tmp/base.apk" "$tmp/aligned.apk"
keytool -genkeypair -noprompt -keystore "$tmp/probe.p12" -alias probe -keyalg RSA -keysize 2048 \
  -storetype PKCS12 -storepass testonly -keypass testonly -dname 'CN=Test only' -validity 2
"$bt/apksigner" sign --ks "$tmp/probe.p12" --ks-pass pass:testonly --out ../../build/probe.apk "$tmp/aligned.apk"
"$bt/apksigner" verify ../../build/probe.apk
