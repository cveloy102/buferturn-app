"""Build-time update policy. Never obtain a signer or endpoint from a manifest."""
UPDATE_MODE = "off"  # off | github-public (RSA) | github-digest; opt-in at build time
UPDATE_REPO = "cveloy102/buferturn-app"
UPDATE_CHANNEL = "rc"
CURRENT_VERSION = "1.0.0-rc.2"
CURRENT_BUILD = 9902
PUBLIC_KEY_SPKI_BASE64 = ""
