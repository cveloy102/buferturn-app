"""Run only with the two trusted DEBs built for this checkout, never system paths."""
from pathlib import Path
import subprocess as sp
import sys
import tempfile


def unpack(package, directory):
    sp.run(["dpkg-deb", "--extract", str(package), directory], check=True, timeout=15)


def version(root):
    return sp.check_output([root / "usr/bin/buferturn", "--version"], text=True, timeout=5).strip()


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: python3 tests/cache_upgrade.py <old.deb> <new.deb>")
    old, new = (sp.check_output(["dpkg-deb", "-f", path, "Version"], text=True, timeout=5).strip()
                for path in sys.argv[1:])
    sp.run(["dpkg", "--compare-versions", old, "lt", new], timeout=5, check=True)
    with tempfile.TemporaryDirectory(prefix="buferturn-cache-upgrade-") as directory:
        root = Path(directory)
        unpack(sys.argv[1], directory)
        assert version(root) == "BuferTURN " + old.replace("~", "-")
        lib = root / "usr/lib/buferturn"
        module = lib / "update_identity.py"
        cache, = (lib / "__pycache__").glob("update_identity.*.pyc")
        old_stamp, old_cache = int(module.stat().st_mtime), cache.read_bytes()
        unpack(sys.argv[2], directory)
        assert cache.read_bytes() == old_cache, "test requires an intact old bytecode cache"
        assert version(root) == "BuferTURN " + new.replace("~", "-"), "stale timestamp-based Python cache"
        assert int(module.stat().st_mtime) != old_stamp
        assert cache.read_bytes() != old_cache
        print(f"Linux: writable tree, old {old} bytecode retained through unpack, {new} invoked")
