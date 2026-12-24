# Changelog

Versions before 3.0.0 belong to [UruxUs/gsb-pulse](https://github.com/UruxUs/gsb-pulse).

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
