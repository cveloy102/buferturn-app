"""Synthetic-only provisioning helpers. Never pass a system clipboard or personal token."""
import secrets

from server.pairing import auth_digest, invite_token, issue, pair_token, split_code, url64


def new_pair(invite=None):
    if invite is None:
        invite = issue(1).codes[0]
    code = "dt2." + url64(split_code(invite)[0]) + "." + url64(secrets.token_bytes(32))
    return code, auth_digest(pair_token(code))


def activate(store, invite):
    code, digest = new_pair(invite)
    if store.claim(auth_digest(invite_token(invite)), digest) != 201:
        raise AssertionError("Expected exactly one activation")
    return code, digest


def provision(store, *, previous_code=None):
    bundle = issue(1, previous_code=previous_code)
    store.allow(bundle.space, bundle.invitations)
    return activate(store, bundle.codes[0])
