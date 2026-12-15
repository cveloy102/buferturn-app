#!/usr/bin/env bash
# SDK-independent tests. Optional local TLS smoke (server.tests.loopback).
set -euo pipefail
cd "$(dirname "$0")/.."
temp="$(mktemp -d)"
trap 'rm -rf "$temp"' EXIT
source_dir=app/src/main/java/io/buferturn/app
java -m jdk.compiler/com.sun.tools.javac.Main -source 17 -target 17 -Xlint:-options -encoding UTF-8 -d "$temp" \
  "$source_dir"/{Wire,Vault,Relay,Feedback}.java tests/Check.java
vectors=${BUFERTEST_VECTORS:-../../protocol/vectors.json}
python3 - "$vectors" > "$temp/vectors" <<'PY'
import json,sys
from pathlib import Path
src=Path(sys.argv[1])
v=json.loads(src.read_text())
print(v["pairingCode"],v["token"],v["encryptionKeyHex"],sep="\n")
extra=src.with_name("pairing-v2.json")
if extra.exists():
    v2=json.loads(extra.read_text())
    print("v2")
    for field in ("invitationCode","invitationBearer","invitationDigestHex",
                  "deviceCode","deviceBearer","deviceDigestHex","encryptionKeyHex"):
        print(v2[field])
else:
    # The original foundation branch includes only the AES v1 fixture.
    print("legacy")
for item in v["items"]:
    print(*(item[k] for k in ("id","kind","payloadBase64","envelopeBase64","size")),sep="\n")
PY
opts=()
if [[ -n "${BUFERTEST_URL:-}" ]]; then
  keytool -importcert -noprompt -file "$SSL_CERT_FILE" -alias local-test -keystore "$temp/ca.p12" \
    -storetype PKCS12 -storepass testonly
  opts+=("-Djavax.net.ssl.trustStore=$temp/ca.p12" "-Djavax.net.ssl.trustStorePassword=testonly")
fi
java "${opts[@]}" -cp "$temp" io.buferturn.app.Check "$temp" < "$temp/vectors"
