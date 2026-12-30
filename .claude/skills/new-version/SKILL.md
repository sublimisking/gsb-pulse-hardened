---
name: new-version
description: Release a new GSB Pulse Hardened version. Use when asked to prepare, build or publish a release.
---

# Release a version

Publishing and making the repository public each need my explicit yes. Preparing does not.

1. Run `gh release list -R sublimisking/gsb-pulse-hardened`. Pick a free number, or keep the number of an existing draft.
2. On a release branch, set the version in `pulse/version.py` and `pyproject.toml`, run `uv lock`, and describe the change in `CHANGELOG.md`. Tests also contain the number: `git grep -n "<old version>" -- tests`.
3. Run the full test suite, including `tests/host`. Have a reviewer who did not write the change read the diff.
4. Open a pull request with `gh pr create -R sublimisking/gsb-pulse-hardened --base main`, so that it does not go to the original project. Wait for green CI and for my approval of the merge.
5. Build from the merged commit with `packaging\build.ps1`. Build again after every later fix: an installer from before the last fixes was nearly delivered once.
6. Start the installed app and the portable EXE.
7. Ask me. After my yes, push the tag and upload the five files from `dist\`: both EXE files, their `.sha256` and `GSB-Pulse-Hardened-Setup.exe.sig` (without it the in-app update refuses the release). If a draft exists, replace its files instead of creating a second release. Keep it a draft until all five files are up; the tag must be exactly `vX.Y.Z`. Before the first publish of a changed installer, update an installed older copy with `/SILENT /NORESTART /UPDATE`.
8. Compare the SHA-256 values with the digests GitHub shows.
