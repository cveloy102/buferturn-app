#!/usr/bin/env python3
"""Offline digest-profile asset audit. Builds no packages, uploads nothing."""
import argparse
import json
from pathlib import Path
from contract import REPO, from_path, version_info
from publisher import package_header
from digest_oracle import NATIVE_PLATFORMS

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version", required=True)
    p.add_argument("--out", type=Path, required=True)
    for platform in sorted(NATIVE_PLATFORMS):
        p.add_argument("--" + platform, type=Path, required=True)
    args = p.parse_args()
    channel = version_info(args.version)[0]
    rows = []
    for platform in sorted(NATIVE_PLATFORMS):
        path = getattr(args, platform)
        # Build 1 is an internal placeholder for a canonical file record only.
        # No claim about the native build, package signature or readiness.
        record = from_path(path, platform, args.version, 1)
        package_header(path, record)
        rows.append({"platform": platform, "filename": record.asset, "size": record.size,
                     "digest": "sha256:" + record.digest,
                     "nativeDebApkOrPeBuildAndSigner": "verify separately", "publicAssetId": None})
    plan = {"mode": "github-digest", "repo": REPO, "tag": "v" + args.version, "channel": channel,
            "publicReleaseId": None, "claimedUploaderDigest": None,
            "status": "local byte inventory only, no release or package signature verified", "assets": rows}
    if args.out.is_symlink() or args.out.parent.is_symlink():
        raise ValueError("unsafe audit output")
    with args.out.open("x", encoding="utf-8", newline="\n") as out:
        out.write(json.dumps(plan, indent=2) + "\n")

if __name__ == "__main__":
    main()
