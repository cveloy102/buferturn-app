#!/usr/bin/env bash
# Build offline with a provisioned Android SDK + Kotlin standalone compiler.
set -euo pipefail
umask 077
export TZ=UTC LC_ALL=C
cd "$(dirname "$0")"
case ${1:-qa} in
  release) mode=release; app_id=io.buferturn.app; label="BuferTURN" ;;
  qa|debug) mode=qa; app_id=io.buferturn.app.qa; label="BuferTURN QA" ;;
  *) echo "Usage: bash build.sh [release|qa]" >&2; exit 2 ;;
esac
sdk="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}"
bt="$sdk/build-tools/35.0.0"
platform="$sdk/platforms/android-35/android.jar"
kotlinc="${KOTLIN_HOME:-}/bin/kotlinc"
stdlib="${KOTLIN_HOME:-}/lib/kotlin-stdlib.jar"
if [[ ! -x "$bt/aapt2" || ! -f "$platform" ]]; then
  echo 'Set ANDROID_HOME and install platforms;android-35 and build-tools;35.0.0.' >&2
  exit 1
fi
if [[ ! -x "$kotlinc" || ! -f "$stdlib" ]] || ! "$kotlinc" -version 2>&1 | grep -Eq 'kotlinc-jvm 2[.]2[.]10 '; then
  echo 'Set KOTLIN_HOME to the verified standalone Kotlin compiler 2.2.10.' >&2
  exit 1
fi
version=$(sed -n 's/^versionName=//p' version.properties)
code=$(sed -n 's/^versionCode=//p' version.properties)
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+(-rc\.[1-9][0-9]*)?$ && $code =~ ^[1-9][0-9]*$ ]]
if [[ $mode == qa ]]; then version="$version-feed.qa.1"; fi
mkdir -p build
work=$(mktemp -d "$PWD/build/work.XXXXXX")
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/classes" "$work/dex"
main=app/src/main
sed -e "s/<manifest /<manifest package=\"$app_id\" /" \
    -e 's/\${applicationId}/'"$app_id"'/g' -e 's/\${buferLabel}/'"$label"'/g' \
    "$main/AndroidManifest.xml" > "$work/AndroidManifest.xml"
"$bt/aapt2" compile --dir "$main/res" -o "$work/res.zip"
assets="$main/assets"
for notice in BuferTURN-MIT.txt Inter-OFL-1.1.txt JetBrainsMono-OFL-1.1.txt \
  Kotlin-2.2.10-LICENSE.txt Kotlin-2.2.10-COPYRIGHT.txt Kotlin-2.2.10-NOTICE.txt; do
  [[ -f "$assets/licenses/$notice" ]] || { echo "Missing packaged license: $notice" >&2; exit 1; }
done
opts=()
if [[ $mode == qa ]]; then opts+=(--debug-mode); fi
"$bt/aapt2" link -I "$platform" -o "$work/base.apk" --manifest "$work/AndroidManifest.xml" \
  --min-sdk-version 26 --target-sdk-version 35 --version-code "$code" --version-name "$version" \
  -A "$assets" "${opts[@]}" "$work/res.zip"
java -m jdk.compiler/com.sun.tools.javac.Main -source 8 -target 8 -Xlint:-options -encoding UTF-8 \
  -bootclasspath "$platform:$bt/core-lambda-stubs.jar" -d "$work/classes" "$main"/java/io/buferturn/app/*.java
"$kotlinc" -no-stdlib -no-reflect -jvm-target 1.8 \
  -classpath "$platform:$work/classes:$stdlib" -d "$work/classes" "$main"/kotlin/io/buferturn/app/*.kt
"$bt/d8" --min-api 26 --lib "$platform" --output "$work/dex" "$stdlib" "$work"/classes/io/buferturn/app/*.class
# Pin the DEX archive timestamps for the release repro check.
touch -t 200001010000.00 "$work"/dex/classes*.dex
zip -X -q -j "$work/base.apk" "$work"/dex/classes*.dex
"$bt/zipalign" -f -p 4 "$work/base.apk" "$work/aligned.apk"
"$bt/zipalign" -c 4 "$work/aligned.apk"
badging=$("$bt/aapt2" dump badging "$work/aligned.apk")
grep -Fq "package: name='$app_id' versionCode='$code' versionName='$version'" <<< "$badging"
if [[ $mode == release ]]; then
  if grep -Fq 'application-debuggable' <<< "$badging"; then echo 'Refusing a debuggable release.' >&2; exit 1; fi
  out="build/BuferTURN-$version-android-unsigned.apk"
  mv "$work/aligned.apk" "$out"
  echo "Non-debug APK ready for offline signing: $out"
  exit 0
fi
if [[ ! -f build/feed-qa.p12 ]]; then
  keytool -genkeypair -noprompt -keystore build/feed-qa.p12 -alias qa -keyalg RSA -keysize 2048 \
    -storetype PKCS12 -storepass localqaonly -keypass localqaonly -dname 'CN=BuferTURN Local QA Only' -validity 730
fi
out="build/BuferTURN-android-feed-QA.apk"
"$bt/apksigner" sign --ks build/feed-qa.p12 --ks-pass pass:localqaonly --out "$out" "$work/aligned.apk"
"$bt/apksigner" verify --verbose "$out"
"$bt/zipalign" -c 4 "$out"
echo "Compiled and verified $out"
