"""Run one native test command against a fresh localhost-only TLS relay.

Only the child process inherits the ephemeral code and CA path. Never import
this CA into a machine or user trust store.
"""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
import os
from pathlib import Path
import ssl
import sys
import tempfile

from aiohttp import web
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from server.pairing import issue
from server.tests.devices import activate
from server.relay import make_app
from server.store import Store


def tls_context(path):
    def name(value):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, value)])

    def build(subject, key, ca):
        now = datetime.now(timezone.utc)
        return (x509.CertificateBuilder().subject_name(name(subject)).issuer_name(name("BuferTURN Test"))
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(hours=1))
                .add_extension(x509.BasicConstraints(ca=ca, path_length=0 if ca else None), critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(root_key.public_key()), False)
                .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False,
                                             key_encipherment=not ca, data_encipherment=False,
                                             key_agreement=False, key_cert_sign=ca, crl_sign=ca,
                                             encipher_only=False, decipher_only=False), critical=True))

    root_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca = build("BuferTURN Test", root_key, True).sign(root_key, hashes.SHA256())
    leaf = (build("localhost", key, False)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1")),
                                                        x509.DNSName("localhost")]), False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
            .sign(root_key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    (path / "ca.pem").write_bytes(ca.public_bytes(pem))
    (path / "tls.pem").write_bytes(leaf.public_bytes(pem) + key.private_bytes(
        pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(path / "tls.pem")
    return context


@asynccontextmanager
async def loopback():
    with tempfile.TemporaryDirectory(prefix="bufer-test-") as directory:
        path = Path(directory)
        bundle = issue(3)
        store = Store(path / "test.sqlite")
        store.allow(bundle.space, bundle.invitations)
        code, _ = activate(store, bundle.codes[0])
        peer, _ = activate(store, bundle.codes[1])
        runner = web.AppRunner(make_app(store), access_log=None)
        await runner.setup()
        try:
            site = web.TCPSite(runner, host="127.0.0.1", port=0, ssl_context=tls_context(path))
            await site.start()
            port = runner.addresses[0][1]
            yield {"BUFERTEST_INVITE": bundle.codes[2], "BUFERTEST_PEER": peer,
                   "BUFERTEST_URL": f"https://127.0.0.1:{port}", "BUFERTEST_CODE": code,
                   "SSL_CERT_FILE": str(path / "ca.pem"),
                   "NO_PROXY": "localhost,127.0.0.1", "no_proxy": "localhost,127.0.0.1"}
        finally:
            await runner.cleanup()


async def run(command):
    async with loopback() as environment:
        environment.pop("BUFERTEST_PEER")
        process = await asyncio.create_subprocess_exec(*command, env={**os.environ, **environment})
        try:
            return await asyncio.wait_for(process.wait(), timeout=300)
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("Usage: python3 -m server.tests.loopback <test-program> [args ...]")
    sys.exit(asyncio.run(run(sys.argv[1:])))
