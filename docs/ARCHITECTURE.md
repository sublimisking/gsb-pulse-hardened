# Architecture

GSB Pulse Hardened is a Python 3.13 desktop app for Windows. The window is WebView2 (through pywebview)
and shows a local HTML page; all work happens in Python.

```
ui/ (page)  <-- bridge -->  host/  -->  pulse.service  -->  pulse.engine  -->  pulse.portal  -->  wifi.gsb.gov.tr
                                                                 |---------->  pulse.system   -->  Windows
                                                                 '---------->  pulse.store    -->  %APPDATA%\GSBPulseHardened
```

## Modules

| Path | Responsibility |
|---|---|
| `gsb_pulse.py`, `host/app.py` | Entry point; wires service, window, tray, bridge, single instance |
| `host/bridge.py` | The allow-list of functions the page may call |
| `host/window.py` | Locked WebView2 window and the thread that pushes events to the page |
| `host/tray.py`, `host/instance.py` | Tray icon and notifications; one running copy |
| `pulse/service.py` | Facade: one plain method per bridge function, events by callback |
| `pulse/engine.py` | Login, kick, logout, account switch, Wi-Fi, WARP, Auto-Pilot steps |
| `pulse/monitor.py` | Observed state, read-only checks, snapshot publishing |
| `pulse/worker.py` | The single worker thread and its command queue |
| `pulse/intent.py` | What Auto-Pilot wants to do: states, events, transitions, waits |
| `pulse/snapshot.py` | Facts and the state object the page renders |
| `pulse/portal/` | HTTP client, page parsers, TLS contexts, bundled intermediates |
| `pulse/store/` | DPAPI account store, settings table, redacted log, one-time takeover of older data |
| `pulse/update.py` | Update check and signed installer download, each on a click |
| `pulse/version.py` | Name, version and repository |
| `pulse/system/` | Wi-Fi (WLAN API), DNS, WARP, connectivity probes, traffic, autostart, paths, detection of the original app |
| `ui/` | `app.js` rendering, `status.js` wording per state, `tour.js` tutorial |

## Threads

| Thread | Job |
|---|---|
| main | WebView2 GUI loop |
| `pulse-worker` | Runs every operation, one at a time. A user command interrupts an unattended login |
| `pulse-ticker` | Once a second: traffic sample, looks for the original app, restarts a dead worker |
| `pulse-check` | Short-lived background check (Wi-Fi, internet, portal, WARP, DNS). A result is dropped if an operation started or ended meanwhile |
| `pulse-ui-push` | Sends events to the page; nothing is queued while the window is hidden |
| `pulse-tray`, `pulse-show` | Tray icon loop; "show yourself" signal from a second start |

Bridge calls arrive on pywebview's threads, hand a command to the worker and wait for the answer.

## Session state

Two separate things are tracked.

A login is announced only after a connectivity probe succeeds (at most 45 s, a waiting command ends the wait).

**What the app observes** (`overall_status`):

| Value | Meaning |
|---|---|
| `connecting` | An operation is running |
| `connected` | Portal session open and the internet answers |
| `connected_no_portal` | On a dormitory network and online, portal page not read |
| `authenticated_limited` | Portal session open, internet does not answer |
| `portal_login_needed` | Captive or portal reachable without a session |
| `online_non_gsb` | Online on another network |
| `offline` | Nothing answers |

**What Auto-Pilot intends** (`pulse/intent.py`):

| State | Entered when | Left when |
|---|---|---|
| `active` | Start, user connects, successful login | one of the events below |
| `paused_logout` | The user logs out | user connects, or Wi-Fi is rejoined |
| `yielded` | Another device holds the session | user connects, or Wi-Fi is rejoined |
| `rejected` | The password was refused, or too many unconfirmed attempts | user connects, or the account is edited |
| `cooldown` | A login failed | the wait ends |
| `survey` | The portal wants a survey first | the login form or an open session is seen, the user connects or logs out, the account is edited, or no page has shown the survey for 10 minutes and the wait below is over |

Waits after a password was sent without success run from 2 to 30 minutes; other failures wait 30
seconds to 5 minutes. A running wait is never shortened. A password the portal never accepted is
sent at most 6 times unattended before Auto-Pilot stops.

In `survey` the status page is read once a minute and no password is sent while it shows the survey. If the survey
appears only after the password, the status page cannot show when it is done; then the password is sent again after
10 minutes, 30 minutes and from then on every 2 hours. Such a POST is not one of the 6 above, but a password the
portal never accepted is sent unattended only until 3 surveys have answered it: at most 9 times in all. Wi-Fi is
still joined in this state. The user is notified once, until a session has been open again. `autopilot.reason` is
`survey_required` all that time, also with Auto-Pilot off.

## Next to the original GSB Pulse

The installer, folders, mutex, show signal and Run value have their own names, so neither app replaces the other.

**Data.** `pulse/store/takeover.py` runs before anything creates `%APPDATA%\GSBPulseHardened`. If only
`%APPDATA%\GSBPulse` exists, it copies `config.json` and `quota_history.json` into a temporary folder and
renames that. A damaged config.json means an empty start; a damaged quota_history.json is only left out. A file
over 5 MB counts as damaged. If the copy cannot be moved into place, the next start tries again, unless the new
folder has accounts by then. The old folder is only read. This app restores only DNS changes it made itself.

**Session.** Both apps would sign in to the same portal session. While the mutex of the original exists
(`pulse/system/original.py`), Auto-Pilot starts nothing and the page says why. A click still connects.

## Trust boundaries

**Network.** The Wi-Fi is open, so everything on it is untrusted. The portal client accepts only
`https` to the portal host, checks every redirect hop, ignores proxy and CA settings from the
environment, and verifies certificate and host name against the Windows store, then (setting
`tls_chain_fallback`) against `certifi` roots with two bundled intermediates. Intermediates are
never trust anchors. A certificate failure means nothing is sent. Portal HTML is data: it is parsed,
never rendered in the app window. Connectivity probes are plain HTTP and only decide whether to look
at the portal. The update check is one HTTPS request to `api.github.com` per click, without redirects; only a
version number is taken from the answer. "Update" downloads the installer and its signature from the fixed release
address (redirects allowed, GitHub's file host needs them). The signature covers version and file hash (RSA 3072,
public key in `pulse/update.py`), so neither a changed file nor a renamed older release runs. The installer gets
`/UPDATE`, waits for the app to close and starts it again.

**Page to Python.** pywebview gets plain closures, not an object, so only listed names exist.
Arguments are type-checked. The page is a local file with a Content-Security-Policy, and navigation
away from it and new windows are refused. Addresses opened in the browser are constants; the issue form gets
the app and Windows versions as its only parameters.

**Disk.** TC number and password are DPAPI-encrypted for the current user. Holder name, label and
quota history are plain text. Logs pass through one redactor before they reach the file or the UI.

**Elevation.** The app runs without administrator rights. Changing DNS starts one elevated PowerShell that runs `netsh` with arguments built
only from integers and validated IPv4 addresses, and checks the result afterwards.

**Out of scope.** Code running as the same Windows user.

## Tests

`tests/conftest.py` installs an audit hook for the whole run that blocks processes, registry writes,
Wi-Fi and DNS calls, non-loopback sockets and the real data folder. `tests/fakeportal` is an HTTPS
portal on loopback with its own test certificates and fault scenarios.
