# GSB Pulse Hardened

[Türkçe](README.md) | English

GSB Pulse Hardened signs you in to the dormitory Wi-Fi portal (`wifi.gsb.gov.tr`) on Windows and shows your remaining quota. It reconnects when the session drops and, with the default setting, asks before it disconnects another of your devices.

It is not an official product of GSB, the Turkish Ministry of Youth and Sports (Gençlik ve Spor Bakanlığı), and has no tie to it. Use it only with your own account. The interface is in Turkish.

![Simple view: connected, remaining quota](docs/images/arayuz_sade_bagli.png)

![Advanced view: general and social media quota, connection details](docs/images/arayuz_gelismis_genel.png)

![Six-step tutorial on first start](docs/images/arayuz_egitici_1_hesap.png)

![What the app says when the portal is overloaded](docs/images/arayuz_sade_sorun_yogun.png)

The screenshots show sample data.

## Features

- Simple and advanced views, a six-step tutorial
- Auto reconnect that never disconnects another device in the background
- Remaining quota, social media quota and end of the period
- Several accounts
- Recognises the portal's mandatory survey and tells you. You fill it in in the browser; the app never does
- Timed logout
- Scoring and picking nearby dormitory access points
- DNS presets, latency and speed tests
- Pausing Cloudflare WARP during login
- Tray icon, notifications, optional start with Windows

## Install

You need Windows 10 or 11 (64-bit) and the [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/), which current Windows usually has already.

Download one of these from this repository's [Releases](https://github.com/sublimisking/gsb-pulse-hardened/releases) page:

- `GSB-Pulse-Hardened-Setup.exe`: per-user install, no administrator rights.
- `GSB-Pulse-Hardened-Tasinabilir.exe`: single portable file.

The binaries are not code-signed, so Windows SmartScreen may warn you. Compare the SHA-256 with the `.sha256` file first:

```powershell
Get-FileHash .\GSB-Pulse-Hardened-Setup.exe -Algorithm SHA256
```

If it matches, choose "More info" and "Run anyway". A matching hash shows the download is intact, not who built it. Build from source if you want to be sure.

### Coming from an older GSB Pulse

This app installs next to the original GSB Pulse; it does not remove, upgrade or reconfigure it. If `%APPDATA%\GSBPulse` exists on the first start, your accounts, settings and quota history are copied once and the app tells you so. The old folder is only read, never deleted. If you changed DNS in the old app, this app does not undo it; set it back to Automatic there or in Windows network settings.

Do not run both at the same time. While the original GSB Pulse is open, this app shows a warning and does not sign in by itself.

## Security design

- The portal is reached only over HTTPS with a verified certificate. No setting turns this off. If verification fails, the password is not sent.
- The ID number and password are encrypted with Windows DPAPI for the current user. The account holder's name, the account label and the quota history are stored as plain text in `%APPDATA%\GSBPulseHardened`.
- The page can call only an allow-list of functions with type-checked arguments. It has a Content-Security-Policy, and the window cannot navigate elsewhere.
- Logs have the ID number, password, holder name, account label, cookies, MAC addresses, IP addresses (except well-known public DNS servers) and the Windows user name removed.
- Password attempts are limited: the app waits longer after each unconfirmed login, and stops after a few attempts with a password that was never accepted.
- No telemetry.

Not covered: malware running under your Windows account can read the stored credentials. The dormitory Wi-Fi is an open network, and the app may create a Windows profile that joins it automatically.

### Hosts contacted

| Host | When |
|---|---|
| `wifi.gsb.gov.tr` (HTTPS) | Login, logout, quota |
| `clients3.google.com`, `connectivitycheck.gstatic.com`, `www.msftconnecttest.com` (HTTP) | Background connectivity check |
| `api.github.com` (HTTPS) | Only when you click the update button, one request. Nothing is downloaded |
| `speed.cloudflare.com` | Only when you start a speed test (10 MB at most) |
| `1.1.1.1`, `8.8.8.8`, `store.steampowered.com`, `wifi.gsb.gov.tr` (port 443) | Latency test only |
| The listed public DNS servers (port 53) | DNS comparison only |

Three buttons open a fixed address in your browser: the portal page (also offered when a survey is open), the feedback page and the download page. Only the app and Windows versions are filled in on the feedback page, and you see everything before you send it.

On first start, with no account saved, the app looks for an older version's `config.ini` under Desktop, Downloads and Documents. It imports nothing without your click.

## Architecture

`pulse/` core (portal client, session engine, vault, Windows calls), `host/` window and tray, `ui/` HTML, CSS and JavaScript, `packaging/` build. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/PORTAL.md](docs/PORTAL.md).

## Tests

Python 3.13 and [uv](https://docs.astral.sh/uv/):

```powershell
uv sync --locked
uv run python -m pytest
```

Tests use the fake portal in `tests/fakeportal`, never the real one. A guard blocks changes to Wi-Fi, DNS, the registry, the real data folder and non-loopback traffic. `tests/host` opens a real WebView2 window and is left out of CI.

## Build

Also needs [Inno Setup 6](https://jrsoftware.org/isinfo.php):

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

Output and SHA-256 files land in `dist\`.

## Known limits

- Tried only against the fake portal. Not yet in a real dormitory with a real account; the live portal's certificate chain was not checked either.
- Recognition of the mandatory survey page is untested against a real survey; its real markup is unknown. If it is not recognised, the app shows a general login error.
- Windows only, Turkish interface.
- Not code-signed.
- Changing DNS needs administrator approval.

Measured on one PC, run from source, not on a dormitory network, without an account:

| Measurement | Median (min - max) |
|---|---|
| Process start to window, 3 runs | 2.96 s (2.38 - 4.17) |
| Idle CPU including WebView2, 2 runs | 0.98 CPU-seconds per minute (0.91 - 1.06) |
| Private memory, 2 runs | 286 MB (282 - 289) |
| Login against the fake portal, 2x10 | 23 ms (20 - 27), 3 requests |

Few runs. Start-up time of the packaged EXE was not measured.

## Origin

Built on [UruxUs/gsb-pulse](https://github.com/UruxUs/gsb-pulse) (MIT, commit `2c9344b`). The idea and the first application are UruxUs's work, and the git history is kept.

Changed here: the core was rewritten, the interface simplified and given a tutorial, a test suite with a fake portal and an installer were added, and the Android and Linux code was removed. Use the upstream project for those platforms. See [CHANGELOG.md](CHANGELOG.md).

## Security reports and licence

See [SECURITY.md](SECURITY.md). Licence: [MIT](LICENSE). Third-party components in the binaries: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
