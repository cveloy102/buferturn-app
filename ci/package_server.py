"""Small deterministic source package. Never glob runtime/config/test data into a release."""
from hashlib import sha256
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / "VERSION").read_text().strip()
NAME = f"BuferTURN-{VERSION}-server.zip"
FILES = (
    "VERSION", "LICENSE", "server/NOTICE.md", "compose.yaml", "server/requirements-deploy.txt",
    "server/deploy/Dockerfile", "server/deploy/Dockerfile.dockerignore",
    "server/__init__.py", "server/__main__.py", "server/pairing.py", "server/check.py",
    "server/store.py", "server/relay.py", "server/README.md", "server/requirements.txt",
    "server/deploy/buferturn.service", "server/deploy/buferturn.caddy",
    "server/deploy/Caddyfile.example", "server/pair.html",
)


def package(destination):
    destination.mkdir(parents=True, exist_ok=True)
    file = destination / NAME
    with zipfile.ZipFile(file, "w", compression=zipfile.ZIP_DEFLATED) as out:
        for entry in sorted(FILES):
            src = ROOT / entry
            if src.is_symlink() or not src.is_file():
                raise ValueError(f"Expected a regular file: {entry}")
            info = zipfile.ZipInfo(entry, date_time=(2026, 12, 13, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            # STORE is deterministic even across different zlib builds; package is small.
            out.writestr(info, src.read_bytes(), compress_type=zipfile.ZIP_STORED)
    return file


if __name__ == "__main__":
    path = package(Path(sys.argv[1] if len(sys.argv) > 1 else "artifacts/server"))
    print(f"{sha256(path.read_bytes()).hexdigest()}  {path.name}")
