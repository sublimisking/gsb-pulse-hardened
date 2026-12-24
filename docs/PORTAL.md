# Portal protocol notes

What `pulse/portal` assumes about `wifi.gsb.gov.tr`. The live portal has **not** been contacted by
this version, so nothing here is confirmed against it by these authors.

Labels:

- **inherited**: taken from the client of UruxUs/gsb-pulse (commit `2c9344b`), which was written against the real portal.
- **inferred**: a conclusion about the portal that neither code base proves.
- **ours**: a choice of this client, tested only against `tests/fakeportal`.

## Basics

| Fact | Status |
|---|---|
| Base `https://wifi.gsb.gov.tr`, Spring Security login, JSF/PrimeFaces pages with `javax.faces.ViewState` | inherited |
| The portal seems to recognise a device by network address, not by cookie: status and logout use a new session and still see the logged-in page | inferred |
| Some portal nodes omit intermediate certificates (root `SSL.com TLS RSA Root CA 2022`, intermediates `E-Tugra TLS RSA CA 2` and `SubCA 2`) | inferred |

## Endpoints (inherited)

| Method | Path | Use |
|---|---|---|
| GET | `/` | Status and quota |
| GET | `/login.html` | Login page, ViewState, cookie |
| POST | `/j_spring_security_check` | Login: `j_username`, `j_password`, `submit`, `javax.faces.ViewState` |
| GET | `/index.html` | Confirm the login, read the logout form |
| POST | form action, fallback `/maksimumCihazHakkiDolu.html` | Disconnect the other device (PrimeFaces partial request) |
| POST | `servisUpdateForm` action, fallback `/index.html` | Logout |

## Recognising pages

Text is compared lower-cased with Turkish letters folded. Marker lists are in `pulse/portal/parsing.py`.

| Page | Rule | Status |
|---|---|---|
| Login form | `j_spring_security_check` or a `j_username` field | inherited |
| Logged in | no login form, and an element with id `mainPanel:kota` or `servisUpdateForm` | inherited |
| Device limit | URL or text marker | inherited markers; real wording unconfirmed |
| Wrong password | error word in the redirect target, or text marker | inherited markers; real behaviour unconfirmed |
| Captcha or extra verification | text marker; the app stops and asks you to use the browser | inherited |
| Silent return to the login form | treated as "not accepted", not as a wrong password | ours |
| Quota exhausted or overloaded | no page marker is known; timeouts are retried | inherited |

## Quota page (inherited labels, fixtures simplified)

Name spans use class `myinfo`. Table cells alternate label and value: package name, total and
remaining quota (MB, or GB with a suffix), start date, end date, remaining time, session time and
login time, in Turkish or English. `.` followed by three digits is read as a thousands separator.

## Client behaviour (ours)

- Redirects are followed by hand; any hop to another host stops the operation.
- A login sends the password at most twice when the portal silently returns the form, and after a
  lost answer the session is checked before anything is sent again.
- When the login page timed out twice, one attempt posts directly without loading it first.
  This is skipped while a session may still be open.
- The kick ticket (cookies and form state, no credentials) expires after 90 seconds.
- A logout counts only when the login form is seen again.

## When the portal changes

Capture the page, **remove name, TC number, IP, MAC and session values**, add it to
`tests/fakeportal/pages.py`, make the test fail, then change the parser.
