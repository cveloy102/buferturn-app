"""Pair locally. Only an administrator with local database access can grant or rotate."""
import argparse
import getpass
import os
from pathlib import Path
import sys
import warnings

from .pairing import digest_arg, issue


def verify_digest(value):
    try:
        return digest_arg(value)
    except ValueError:
        raise argparse.ArgumentTypeError("Use only a public 64-character fingerprint") from None


def show_bundle(parser, args):
    if not sys.stdout.isatty():
        parser.error("Use a private terminal. Do not pipe invitation codes to logs.")
    previous = None
    if args.additional:
        if not (sys.stdin.isatty() and sys.stderr.isatty()):
            parser.error("Use a private interactive terminal")
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                previous = getpass.getpass("Previous ct2 code for this room (hidden, local only): ")
        except (getpass.GetPassWarning, EOFError):
            parser.error("Cannot read a code securely")
    try:
        bundle = issue(args.count, previous_code=previous)
    except ValueError:
        parser.error("Expected an existing ct2 code and a count from 1 to 32")
    print("Public administrator arguments (space followed by invite digests):")
    print(bundle.space, *bundle.invitations)
    print("Private invitations: ONE different code per device. Never send these to the relay.")
    for i, code in enumerate(bundle.codes, 1):
        print(f"{i:02}:", code)


def main():
    parser = argparse.ArgumentParser(prog="python3 -m server")
    commands = parser.add_subparsers(dest="action", required=True)
    pair = commands.add_parser("pair", help="Generate random one-time codes offline")
    pair.add_argument("--count", type=int, default=2)
    pair.add_argument("--additional", action="store_true", help="Add invitations to an existing room")
    check = commands.add_parser("check", help="Check relay HTTPS challenge without sending secrets")
    check.add_argument("url", help="Trusted base HTTPS URL, not a pairing code")
    for name in ("allow", "devices", "revoke", "rotate", "serve"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--db", type=Path, required=True, help="Dedicated BuferTURN v2 SQLite file")
        if name == "serve":
            cmd.add_argument("--container", action="store_true", help=argparse.SUPPRESS)
            cmd.add_argument("--port", type=int, default=8765, help="Loopback port (default: 8765)")
        elif name == "revoke":
            cmd.add_argument("digest", type=verify_digest, help="Full device or unused invitation digest")
        else:
            if name == "rotate":
                cmd.add_argument("--confirm", action="store_true", required=True,
                                 help="Delete all previous server history, devices and invitations")
                cmd.add_argument("old", type=verify_digest, help="Old room digest")
            cmd.add_argument("space", type=verify_digest, help="Room digest (NEW digest on rotation)")
            if name in ("allow", "rotate"):
                cmd.add_argument("invites", type=verify_digest, nargs="+", help="New invitation digest(s)")
    args = parser.parse_args()
    if args.action == "pair":
        return show_bundle(parser, args)
    if args.action == "check":
        import http.client
        import ssl
        from .check import probe

        try:
            status = probe(args.url)
        except ssl.SSLError:
            parser.error("TLS verification failed. Check the hostname and certificate chain.")
        except (OSError, http.client.HTTPException):
            parser.error("Could not reach the relay. Check service and reverse proxy.")
        except ValueError:
            parser.error("Invalid HTTPS base URL or relay response")
        if status != 401:
            parser.error(f"HTTP {status}. Expected an authorization challenge.")
        print("OK: HTTPS and bearer challenge. No code sent, no invitation consumed.")
        return

    from .store import Store

    os.umask(0o077)
    if args.action not in ("allow", "serve") and not args.db.is_file():
        parser.error("Database does not exist")
    if args.action == "serve" and not 1 <= args.port <= 65535:
        parser.error("Invalid loopback port")
    if (args.action == "serve" and args.container and
            (not Path("/.dockerenv").is_file() or os.geteuid() != 10001)):
        parser.error("The container listener is only for the isolated non-root Compose service")
    try:
        store = Store(args.db)
        if args.action == "allow":
            store.allow(args.space, args.invites)
            print("Invitations authorized for 24 hours:", len(args.invites))
        elif args.action == "devices":
            for device, timestamp in store.devices(args.space):
                print(device, timestamp)
        elif args.action == "revoke":
            if not store.revoke(args.digest):
                parser.error("No active device or invitation found")
            print("Revoked. Rotate the room to replace its shared encryption secret.")
        elif args.action == "rotate":
            store.rotate(args.old, args.space, args.invites)
            print("Rotated. Previous history deleted. Re-pair every trusted device.")
        else:
            from aiohttp import web
            from .relay import make_app

            # In Docker only, accept traffic from the dedicated Compose bridge.
            # compose.yaml publishes it exclusively on the host's loopback interface.
            address = "0.0.0.0" if args.container else "127.0.0.1"
            web.run_app(make_app(store), host=address, port=args.port, access_log=None,
                        keepalive_timeout=15, shutdown_timeout=35, backlog=64)
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
