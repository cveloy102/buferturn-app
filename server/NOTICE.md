# BuferTURN relay · notice

First-party relay source: MIT License, see the archive's root LICENSE. No client packages, tokens,
live data, private keys, certificates or third-party wheels are in this archive.

The deployment profile uses CPython 3.12 (PSF-2.0 with component notices),
SQLite (public domain), and these separately installed Python wheels:

| Dependency | Version | License metadata |
| --- | --- | --- |
| aiohttp | 3.14.5 | Apache-2.0 AND MIT |
| aiohappyeyeballs | 2.7.1 | PSF-2.0 |
| aiosignal | 1.4.0 | Apache-2.0 |
| attrs | 26.1.0 | MIT |
| frozenlist | 1.8.0 | Apache-2.0 |
| idna | 3.18 | BSD-3-Clause |
| multidict | 7.2.1 | Apache-2.0 |
| propcache | 0.5.4 | Apache-2.0 |
| typing-extensions | 4.16.0 | PSF-2.0 |
| yarl | 1.25.1 | Apache-2.0 |

See `server/requirements-deploy.txt` for exact wheel hashes. Check respective
installed *.dist-info notices. Docker Engine/Compose, systemd/Caddy, the Python
image and system libraries are not distributed in the ZIP; they retain their
own licensing and notices. systemd and Compose are alternative install methods.
