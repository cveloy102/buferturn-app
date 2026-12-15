# Linux updater: Debian package only

**Off by default.** A normal build does not check any update server.
Modes are selected at build time. There is no login, update token, arbitrary
endpoint, runtime fallback, or switch upon network failure.

## Release asset SHA-256 mode

The explicit **github-digest** mode uses anonymous HTTPS to the fixed
[cveloy102/buferturn-app Releases API](https://docs.github.com/en/rest/releases/releases).
It requires the one exact Linux DEB on the newest compatible release, uploaded
with positive numeric IDs, bounded size and a GitHub-provided SHA-256. It
cannot proceed if that asset or digest is missing, invalid, or replaced.
Drafts, wrong channels, and versions no newer than the installed version are
never offered. An optional daily check only runs when opening the unpaused
panel; **Настройки → Проверить обновления** checks on request. A check does not
download the DEB.

**Обновить → Скачать** rechecks the selected asset, downloads it, then verifies
the exact size and hash. The package must be **buferturn**, **Architecture: all**,
the expected Debian version, and contain a canonical integer **X-Buferturn-Build**
higher than the installed one. **Установить** again checks that the offer was
not replaced or withdrawn and hashes a newly written private copy. It opens
the Debian-owned [GDebi GTK installer](https://manpages.debian.org/unstable/gdebi/gdebi-gtk.1.en.html)
if installed and owned by the distribution on protected paths, with only the local DEB path. GDebi provides its own confirmation.
Otherwise BuferTURN displays a selectable path to the verified DEB, stored
in a private user runtime directory until logout. Without a GUI package manager,
invoke **sudo apt install** yourself, supplying the displayed absolute package
path and reviewing the system prompt. Simply opening GDebi never counts as
installation. BuferTURN never invokes sudo, pkexec, dpkg install, or a
user-selected command in this mode. Cancelling does not change the installed package.

This mode verifies integrity against GitHub's HTTPS metadata, not an
independent publisher signature. It trusts GitHub and release administrators
of the pinned repository. A compromised publisher or system administrator is
not addressed by a digest from the same source. The package stays in a private
per-user staging directory and is rehashed at handoff; the native installer, not
BuferTURN, is the privilege boundary. A compromised process executing as the
same Unix user can alter files owned by that user. Do not install unsolicited
or changed archives. BuferTURN does not request a downgrade or automatically
roll back an install.

## Separate signed mode

The separate **github-public** RSA design and tests are not a fallback. It authenticates
canonical metadata with a pinned RSA-3072 key, and its dedicated root-owned
helper repeats signature, size, digest, identity and monotonicity checks
through Polkit before invoking fixed dpkg. The helper does not access the
network or trust a caller-controlled path. A github-digest package does not
include that helper or its Polkit policy; the launcher, history, keyring, and
application ID remain the same. A normal default-off build configures neither updater.

## Developer rehearsal

Regular build: **./build-deb.sh --candidate rc.3** → **dist/**.
Explicit digest rehearsal: **BUFER_BUILD_UPDATE_MODE=github-digest ./build-deb.sh --candidate rc.3**
→ **dist/github-digest/**. This is a synthetic test build, not a public release.
The artifact name must match the release contract. The isolated updater/GTK tests
and native install/upgrade workflow use inert API fixtures and never contact the
live Releases endpoint. See **MIGRATION.md** for existing profiles.
