# Rules for AI agents

GSB Pulse Hardened signs a student in to the dormitory Wi-Fi portal on Windows. It handles an ID number and a password, so safety comes before features. Read [README.en.md](README.en.md) for the decisions so far, [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) before you touch `pulse/` or `host/`, and [docs/PORTAL.md](docs/PORTAL.md) before you touch the portal client.

## Commands

```powershell
uv sync --locked
uv run --locked python -m pytest -q --ignore=tests/host   # what CI runs, about 8 minutes on one PC
uv run --locked python -m pytest -q                       # also opens a real WebView2 window
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

## Never

- Contact the real portal from a test, a script or by hand. Use `tests/fakeportal`.
- Change the developer PC's DNS, Wi-Fi, WARP, registry or `%APPDATA%`. `tests/conftest.py` blocks this. Do not weaken it.
- Add a way to turn certificate checks off, a test switch in production code or an address that can be changed from outside.
- Send a password more often than the limits in `docs/ARCHITECTURE.md`. Every attempt counts, also one whose answer was lost.
- Disconnect another device in the background.
- Let the ID number, password, names or addresses reach a log.
- Fill in the portal's survey for the user.

## Working rules

- Make the smallest complete change and add no feature nobody asked for.
- A bug fix starts with a test that fails.
- `pulse/` does not import `host/`, pywebview or pystray.
- What we assume about the portal goes into `docs/PORTAL.md`, labelled inherited, inferred or ours. The fake portal follows that document.
- The interface is Turkish and simple. Keep README.md and README.en.md in step.
- The real portal, the dormitory network and the survey are untested. Say so until someone has tried them.

## Git

- `main` on `sublimisking/gsb-pulse-hardened` is the main branch. `upstream` is UruxUs's original project: never push or open a pull request there.
- No direct push to `main`: branch, pull request, green CI. The maintainer decides on the merge. Merge commits, no squash.
- A commit subject says what changed and why, for example "Count lost answers as password attempts because an overloaded portal hid them".
- If a decision changes, update both READMEs in the same pull request.
- Never commit personal data, audit notes about the original project or local paths of a developer machine.

Repeated job: [releasing a version](.claude/skills/new-version/SKILL.md).
