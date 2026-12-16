#!/usr/bin/env bash
# No network, Android installation or pairing required.
set -euo pipefail
cd "$(dirname "$0")/.."
temp="$(mktemp -d)"
trap 'rm -rf "$temp"' EXIT
source_dir=app/src/main/kotlin/io/buferturn/app
java -m jdk.compiler/com.sun.tools.javac.Main -source 17 -target 17 -Xlint:-options -encoding UTF-8 \
  -d "$temp" app/src/main/java/io/buferturn/app/Wire.java
"$KOTLIN_HOME/bin/kotlinc" -classpath "$temp" \
  "$source_dir"/{UpdateWire,FeedOrder,WebLinks}.kt tests/{FeedOrderChecks,WebLinksChecks}.kt \
  -include-runtime -d "$temp/contracts.jar"
for test in FeedOrderChecks WebLinksChecks; do
  java -cp "$temp/contracts.jar:$temp" "io.buferturn.app.$test"
done
