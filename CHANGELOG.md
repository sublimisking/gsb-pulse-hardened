# Changelog

Versions before 3.0.0 belong to [UruxUs/gsb-pulse](https://github.com/UruxUs/gsb-pulse).

## 3.2.1 (2026-12-24)

- The portal's mandatory survey page is recognised and explained. The app never fills it in: one button opens the
  page in the browser, and automatic login waits without sending the password and goes on when the survey is done.
- A survey after a login does not count as a refused password.
- Recognition is untested against a real survey. The hints come from UruxUs/gsb-pulse, see docs/PORTAL.md.

## 3.2.0 (2026-12-24)

- Own identity: GSB Pulse Hardened has its own name, installer, folders and autostart entry and is installed
  next to the original GSB Pulse without touching it.
- On the first start, accounts, settings and quota history of an older GSB Pulse are copied once. The old folder
  is left as it is.
- A clear message, and no unattended login, while the original GSB Pulse is running.
- Update button: asks GitHub for the latest release only when clicked and downloads nothing.
- The feedback button opens this repository's issue form, filled in with the app and Windows versions only.
- "Open as administrator" is gone; a DNS change asks for permission itself.

## 3.1.1 (2026-12-24)

- Portable one-file EXE next to the installer.

## 3.1.0 (2026-12-24)

- Plainer wording, larger text and one matching button for each state.
- Six-step tutorial beside the real controls; new installs start in the simple view.
- After a connection drop under portal overload, the direct login is allowed again.

## 3.0.0 (2026-12-24)

- Rewritten core: portal client with verified TLS only, session engine with one Auto-Pilot intent
  table, DPAPI account store, redacted log.
- Window host with a locked page, an allow-list bridge, tray icon and single instance.
- One-folder build, per-user installer and one-command build script.
- Test suite with its own fake portal.
- Android and Linux code removed; Windows only.
