# Windows x64 updater build profiles

The branded per-user installer and the native update dialog use the same
identity and installation layout in each mode. The active profile is a **build
setting**, not a setting users or a relay can change. In a default/portable or
isolated QA build the updater does not contact GitHub.

- `off`: default, no update networking.
- `github-digest`: only the fixed public repository
  `cveloy102/buferturn-app`, anonymous GitHub Releases API, no key or account.
- `github-public`: separately built previous signed-manifest verification;
  requires an explicit release RSA SPKI and rejects known test pins.
  This mode **never** falls back to GitHub digest or an unsigned manifest.
  Digest mode does not fall back to a manifest.

For a closed build from the repository root with no updater enabled:

```powershell
pwsh -File apps/windows/tools/pack_windows_setup.ps1 -Out out/windows -Version 1.0.0-rc.2 -Build 9902 -Channel rc
```

An authorized public-release build can explicitly add `-UpdateMode github-digest`
to the packer. This compiles the corresponding `BuferUpdateMode`,
`BuferUpdateVersion`, `BuferUpdateBuild`, and `BuferUpdateChannel` properties
into the App; it does not publish or install anything. Use a fresh output
directory and positive monotonically increasing build numbers, and prepare the
complete platform assets on the highest eligible tag before enabling the feed.
The download name must be
`BuferTURN-<version>-windows-x64-setup.exe` exactly.

Digest mode selects the newest compatible version before looking at its assets.
It requires a single uploaded x64 setup entry, positive IDs, a valid size, and
the exact lowercase `sha256:` digest supplied by GitHub. It rechecks that same
release/asset tuple before downloading and again before opening the installer.
The installer is size-bounded, fully hashed in staging, and rehashed in a read
lock before handing off. Actual PE x64, BuferTURN Setup product and company,
exact tag version and a strictly newer native build are required. The app does
not use editorial URLs or release notes as instructions. At most one TLS
redirect to the approved GitHub asset host is accepted. There is no automatic
installation: the user chooses the offer, then chooses to download and install.

GitHub SHA-256 protects the selected bytes in transit; it is **not** a publisher
signature or protection against compromise of the releasing GitHub account or
repository. The downloaded Setup keeps the Windows Internet zone mark and opens
normally by ShellExecute. If Authenticode is absent, Windows may warn; do not
disable or work around SmartScreen. Default-off builds do not probe package hosts,
store GitHub credentials, or use the clipboard relay for updates.

## Verification

```powershell
dotnet run --project apps/windows/Tests/BuferTurn.Tests.csproj -c Release -- protocol/vectors.json --update-fixtures protocol/updates/v1/fixtures --digest-fixtures protocol/updates/digest-v1/fixtures
```

The optional package lifecycle rehearsal `--setup-qa-digest <old QA Setup> <new
QA Setup> <new app payload ZIP>` takes only rehearsals built with the separate
`-IsolatedQa` switch (no update networking); it uses a fake GitHub transport
and real Windows PE Setup in disposable installation and profile directories.
It is not a test of live release availability, Authenticode or SmartScreen
reputation.
