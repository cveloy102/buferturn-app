#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
dev="$(xcode-select -p)"
frameworks="$dev/Library/Developer/Frameworks"
plugins="$dev/usr/lib/swift/host/plugins/testing"
if [[ -d "$frameworks/Testing.framework" && -f "$plugins/libTestingMacros.dylib" ]]; then
    # The CLT distribution may require explicitly supplying the Apple Testing paths.
    exec swift test --disable-xctest --no-parallel --jobs 3 \
        -Xswiftc "-F$frameworks" -Xswiftc -plugin-path -Xswiftc "$plugins" \
        -Xlinker "-F$frameworks" -Xlinker -rpath -Xlinker "$frameworks" \
        -Xlinker -rpath -Xlinker "$dev/Library/Developer/usr/lib" "$@"
fi
exec swift test --disable-xctest --no-parallel --jobs 3 "$@"
