"""Actual distributable → allow → serve → TLS reverse-proxy prefix → revoke, all loopback."""
import argparse
from contextlib import contextmanager, ExitStack
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from uuid import uuid4
import zipfile

from package_server import ROOT, package

sys.path.insert(0, str(ROOT))
from server.pairing import issue, invite_token, pair_token  # noqa: E402
from server.tests.loopback import tls_context  # noqa: E402
from server.tests.devices import new_pair  # noqa: E402
from server.check import probe  # noqa: E402


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextmanager
def process(args, directory, wait_port, env=None):
    child = subprocess.Popen(args, cwd=directory, env=env, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
    try:
        for _ in range(120):
            if child.poll() is not None:
                raise RuntimeError(f"{Path(args[0]).name} unexpectedly stopped ({child.returncode})")
            try:
                with socket.create_connection(("127.0.0.1", wait_port), timeout=0.1):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise TimeoutError("Temporary service did not start")
        yield
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=6)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--caddy", type=Path)
    parser.add_argument("--verify-unit", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as td, ExitStack() as stack:
        tmp = Path(td)
        app = tmp / "install"
        one, two = package(tmp / "one"), package(tmp / "two")
        assert sha256(one.read_bytes()).digest() == sha256(two.read_bytes()).digest()
        with zipfile.ZipFile(one) as archive:
            assert archive.testzip() is None
            archive.extractall(app)
        if args.verify_unit:
            unit = (app / "server/deploy/buferturn.service").read_text()
            # systemd-analyze checks that the interpreter exists. Never install a unit.
            test_unit = tmp / "buferturn.service"
            test_unit.write_text(unit.replace("/opt/buferturn/.venv/bin/python", sys.executable))
            subprocess.run(["systemd-analyze", "verify", str(test_unit)], check=True)
        room = issue(2)
        code, digest = new_pair(room.codes[0])
        db = tmp / "relay.sqlite"
        base = [sys.executable, "-B", "-m", "server"]
        env = {**os.environ, "PYTHONPATH": "", "PYTHONDONTWRITEBYTECODE": "1"}
        subprocess.run([*base, "allow", "--db", db, room.space, *room.invitations], check=True, cwd=app, env=env)
        assert not db.stat().st_mode & 0o077
        relay = port()
        stack.enter_context(process([*base, "serve", "--db", db, "--port", str(relay)], app, relay, env))
        active = relay
        prefix = ""
        context = None
        if args.caddy:
            caddy = str(args.caddy.resolve())
            tls_context(tmp)
            # tls_context writes the combined leaf/key PEM. Split it for Caddy.
            cert, key = (tmp / "tls.pem").read_text().split("-----BEGIN PRIVATE KEY-----")
            (tmp / "leaf.pem").write_text(cert)
            (tmp / "private.pem").write_text("-----BEGIN PRIVATE KEY-----" + key)
            active, prefix = port(), "/buferturn"
            conf = tmp / "Caddyfile"
            snippet = (app / "server/deploy/buferturn.caddy").read_text().replace(":8765", f":{relay}")
            (tmp / "buferturn.caddy").write_text(snippet)
            conf.write_text("{\n admin off\n auto_https off\n}\n" +
                            f"https://127.0.0.1:{active} {{\n bind 127.0.0.1\n" +
                            " tls leaf.pem private.pem\n import buferturn.caddy\n" +
                            ' handle {\n respond "unrelated" 404\n }\n}\n')
            isolated = {**env, "HOME": str(tmp), "XDG_DATA_HOME": str(tmp), "XDG_CONFIG_HOME": str(tmp)}
            subprocess.run([caddy, "validate", "--config", str(conf), "--adapter", "caddyfile"],
                           cwd=tmp, env=isolated, check=True)
            stack.enter_context(process([caddy, "run", "--config", str(conf)], tmp, active, isolated))
            context = ssl.create_default_context(cafile=tmp / "ca.pem")
            assert probe(f"https://127.0.0.1:{active}{prefix}", context=context) == 401

        def request(method, path, status, data=None, authorized=True, token=None):
            headers = {"Content-Type": "application/octet-stream"}
            if authorized:
                headers["Authorization"] = "Bearer " + (token or pair_token(code))
            conn = (http.client.HTTPSConnection("127.0.0.1", active, timeout=4, context=context)
                    if context else http.client.HTTPConnection("127.0.0.1", active, timeout=4))
            try:
                conn.request(method, path, data, headers)
                reply = conn.getresponse()
                assert reply.status == status, (method, status, reply.status)
                return reply.read()
            finally:
                conn.close()

        if context:
            assert request("GET", "/v1/clips", 404, authorized=False) == b"unrelated"
            assert request("GET", "/buferturn-other/", 404, authorized=False) == b"unrelated"
        index = prefix + "/v1/clips"
        uid = str(uuid4())
        item = index + "/" + uid
        request("GET", index, 401, authorized=False)
        request("GET", index, 401)
        claim = prefix + "/v1/device"
        invite = invite_token(room.codes[0])
        request("PUT", claim, 201, digest.encode(), token=invite)
        request("PUT", claim, 204, digest.encode(), token=invite)
        request("PUT", claim, 401, new_pair(room.codes[0])[1].encode(), token=invite)
        if context:
            assert probe(f"https://127.0.0.1:{active}{prefix}", code, context=context) == 200
        body = os.urandom(256)
        request("PUT", item, 201, body)
        assert json.loads(request("GET", index, 200))["items"][0]["id"] == uid
        assert request("GET", item, 200) == body
        subprocess.run([*base, "revoke", "--db", db, digest], cwd=app, env=env, check=True)
        request("GET", item, 401)
        request("PUT", claim, 401, digest.encode(), token=invite)
        fresh = issue(1)
        subprocess.run([*base, "rotate", "--db", db, "--confirm", room.space, fresh.space,
                        *fresh.invitations], cwd=app, env=env, check=True)
        request("PUT", claim, 401, new_pair(room.codes[1])[1].encode(),
                token=invite_token(room.codes[1]))
        new_code, new_digest = new_pair(fresh.codes[0])
        request("PUT", claim, 201, new_digest.encode(), token=invite_token(fresh.codes[0]))
        request("GET", item, 404, token=pair_token(new_code))
        print("PASS: reproducible install ZIP, loopback-only process, allow/claim/PUT/GET/revoke/rotate"
              + (", prefix isolation and authenticated Caddy TLS" if context else ""))


if __name__ == "__main__":
    main()
