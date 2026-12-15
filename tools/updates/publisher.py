#!/usr/bin/env python3
"""Offline two-step release manifest builder. Never uploads, executes or signs an installer.

prepare -> take the .unsigned file to the trusted signing machine -> seal -> verify.
All private key handling is outside this tool and outside GitHub Actions.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path
import sys
import zipfile

from contract import (MAX_INT, MAX_SIGNED, Record, Rejected, canonical_b64, check, eligible,
                      from_path, manifest_name, public_key, seal, verify)

# SHA-256 of the DER SPKI, never a secret. The unit test key must never be
# allowed as a distributor identity, even when supplied under a different name.
FIXTURE_PINS = frozenset((
    "b4722bbe114f4786535a8cd3d89d4f0fa0048493e1f410dde7ac3c6a8484cbdb",  # active inert interop vector
    "7e25bdeb7e8afcf47d2781349e2bd54980d7f547d73af44cf93cefb5ea3f1d02",  # retired interop vector
    "8615b8a6fed1de7738025cfb31eefe6e43cab62a82a5002ae22e2119081dedd5",  # previous closed rehearsal; never an operating signer
))


def bounded(path: Path, size: int) -> bytes:
    check(not path.is_symlink() and path.is_file(), "not-a-regular-file")
    with path.open("rb") as stream:
        result = stream.read(size + 1)
    check(0 < len(result) <= size, "input-size")
    return result


def distribution_key(path: Path) -> str:
    raw = bounded(path, 1024).removesuffix(b"\n").removesuffix(b"\r")
    try:
        encoded = raw.decode("ascii")
    except UnicodeError:
        raise Rejected("malformed-key-file") from None
    public_key(encoded)
    check(sha256(canonical_b64(encoded)).hexdigest() not in FIXTURE_PINS, "fixture-not-trusted")
    return encoded


def package_header(path: Path, record: Record) -> None:
    """Catch obvious operator swaps. Does NOT replace native package validation or release QA."""
    with path.open("rb") as f:
        header = f.read(64)
        if record.platform == "linux":
            check(header.startswith(b"!<arch>\ndebian-binary"), "not-deb")
        elif record.platform == "windows":
            check(len(header) == 64 and header.startswith(b"MZ"), "not-pe")
            offset = int.from_bytes(header[60:64], "little")
            check(64 <= offset <= min(record.size - 6, 1024 * 1024), "not-pe")
            f.seek(offset)
            check(f.read(6) == b"PE\x00\x00\x64\x86", "not-x64-pe")
        elif record.platform == "android":
            check(header.startswith(b"PK\x03\x04") and zipfile.is_zipfile(path), "not-apk")
            with zipfile.ZipFile(path) as apk:
                names = apk.namelist()
                check(len(names) == len(set(names)) and {"AndroidManifest.xml", "classes.dex"} <= set(names),
                      "not-apk")
                check(not any("qa_ca" in name or "qa_tls" in name for name in names), "test-ca-in-apk")
        else:
            raise Rejected("target-not-enabled")


def create_exclusive(path: Path, content: bytes) -> None:
    # Only ever create a fresh, derived basename. Do not truncate existing manifests.
    path.parent.mkdir(parents=True, exist_ok=True)
    check(not path.parent.is_symlink(), "unsafe-output")
    with path.open("xb") as f:
        try:
            f.write(content)
            f.flush()
        except BaseException:
            path.unlink(missing_ok=True)
            raise


def work(args) -> Record:
    record = from_path(args.artifact, args.platform, args.version, args.build)
    check(eligible(args.current_version, args.version, args.current_build, args.build),
          "not-a-newer-compatible-build")
    package_header(args.artifact, record)
    fn = manifest_name(args.platform)
    if args.command == "prepare":
        create_exclusive(args.out / (fn + ".unsigned"), record.unsigned())
    elif args.command == "seal":
        pin = distribution_key(args.pin)
        check(bounded(args.unsigned, MAX_SIGNED) == record.unsigned(), "artifact-or-intent-changed")
        signed = seal(record, bounded(args.signature, 384), pin)
        create_exclusive(args.out / fn, signed)
    elif args.command == "verify":
        check(args.manifest.name == fn, "wrong-manifest-name")
        pin = distribution_key(args.pin)
        actual = verify(bounded(args.manifest, MAX_SIGNED), pin, args.platform, record.tag)
        check(actual == record, "artifact-or-intent-changed")
    else:
        raise Rejected("unsupported-action")
    return record


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest="command", required=True)
    for mode in ("prepare", "seal", "verify"):
        sub = actions.add_parser(mode)
        sub.add_argument("--platform", required=True, choices=["android", "windows", "linux"])
        sub.add_argument("--artifact", type=Path, required=True, help="already QA-tested native installer")
        sub.add_argument("--current-version", required=True)
        sub.add_argument("--current-build", required=True, type=int)
        sub.add_argument("--version", required=True)
        sub.add_argument("--build", required=True, type=int, help=f"1..{MAX_INT}, must strictly increase")
        if mode in ("prepare", "seal"):
            sub.add_argument("--out", type=Path, required=True)
        if mode in ("seal", "verify"):
            sub.add_argument("--pin", type=Path, required=True, help="trusted build configuration's SPKI in base64")
        if mode == "seal":
            sub.add_argument("--unsigned", type=Path, required=True)
            sub.add_argument("--signature", type=Path, required=True, help="384 raw bytes from the offline signer")
        if mode == "verify":
            sub.add_argument("--manifest", type=Path, required=True)
    return cli


def main():
    args = parser().parse_args()
    try:
        record = work(args)
    except Rejected as e:
        print("Rejected:", str(e), file=sys.stderr)
        return 2
    except (OSError, zipfile.BadZipFile):
        print("Rejected: input/output error, invalid archive or existing target", file=sys.stderr)
        return 2
    print(f"{args.command}: {record.tag} / {record.channel} / {record.asset} / "
          f"{record.size} bytes / build {record.build} / SHA-256 {record.digest}")
    print("Local only; nothing was uploaded or installed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
