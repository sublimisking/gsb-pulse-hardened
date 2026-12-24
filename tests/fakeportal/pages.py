"""XHTML and partial-response templates for the pages the client reads."""

from __future__ import annotations

from html import escape

TEXT = {
    "tr": {
        "welcome": "Hoş geldiniz", "session": "Oturum Süresi", "login_time": "Giriş Zamanı",
        "package": "Paket Tipi", "total": "Toplam Kota", "remaining": "Toplam Kalan Kota",
        "start": "Başlangıç Tarihi", "end": "Sona Erme Tarihi", "time_left": "Kalan Kota Zamanı",
        "logout": "Oturumu Sonlandır", "kick": "Sonlandır", "limit_title": "Maksimum Cihaz Hakkı Dolu",
        "limit_text": "Maksimum giriş sayısına ulaştınız. Devam etmek için diğer oturumu sonlandırın.",
        "active": "Aktif Oturum IP", "entry": "Giriş", "wrong": "Kullanıcı adı veya şifre hatalı.",
        "captcha": "Lütfen güvenlik kodu giriniz.", "submit": "Giriş",
        "social": "Sosyal Medya", "general": "Toplam",
        "session_time": "0 Gün 1 s 12 dk 5 sn", "remaining_time": "15 Gün 23 s 36 dk 24 sn",
    },
    "en": {
        "welcome": "Welcome", "session": "Session Time", "login_time": "Login Time",
        "package": "Package Type", "total": "Total Quota", "remaining": "Total Remaining Quota",
        "start": "Start Date", "end": "Expiration Date", "time_left": "Remaining Quota Time",
        "logout": "End Session", "kick": "End Session", "limit_title": "Maximum Device Limit",
        "limit_text": "You have reached the maximum number of logins. End the other session to continue.",
        "active": "Active Session IP", "entry": "Login", "wrong": "Invalid username or password.",
        "captcha": "Please enter the captcha.", "submit": "Login",
        "social": "Social Media", "general": "Total",
        "session_time": "0 Day 1 h 12 m 5 s", "remaining_time": "15 Day 23 h 36 m 24 s",
    },
}

NUMBER_FORMATS = ("dot", "tr", "en", "comma", "space_mb", "gb", "gb_nospace", "thousands_dot")


def format_quota(mb: float, style: str) -> str:
    """Render an MB value in the number formats the parser has to read."""
    if style == "dot":
        return f"{mb:.2f}"
    if style == "en":
        return f"{mb:,.2f}"
    if style == "tr":
        return f"{mb:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    if style == "comma":
        return f"{mb:.2f}".replace(".", ",")
    if style == "space_mb":
        return f"{mb:,.0f} MB".replace(",", " ")
    if style == "gb":
        return f"{mb / 1024:g} GB"
    if style == "gb_nospace":
        return f"{mb / 1024:g}GB"
    if style == "thousands_dot":
        return f"{mb:,.0f}".replace(",", ".")
    raise ValueError(f"unknown number format: {style}")


def view_state_input(value: str) -> str:
    return (
        '<input type="hidden" name="javax.faces.ViewState" id="j_id1:javax.faces.ViewState:0" '
        f'value="{escape(value)}" autocomplete="off" />'
    )


def _page(lang: str, title: str, body: str) -> str:
    return (
        "<?xml version='1.0' encoding='UTF-8' ?>\n<!DOCTYPE html>\n"
        f'<html xmlns="http://www.w3.org/1999/xhtml" lang="{lang}"><head><title>{title}</title>\n'
        '<script src="/javax.faces.resource/captcha/captcha.js.html?ln=primefaces"></script>\n'
        "<script>var captchaWidget = 'recaptcha';</script>\n</head><body>\n"
        '<form id="localeForm" name="localeForm" method="post" action="/locale.html">'
        '<button id="localeForm:tr" name="localeForm:tr" type="submit">TR</button>'
        '<button id="localeForm:en" name="localeForm:en" type="submit">EN</button></form>\n'
        f"{body}\n</body></html>\n"
    )


def login_page(lang: str, view_state: str, *, error: bool = False, captcha: bool = False) -> str:
    t = TEXT[lang]
    notes = (f'<div class="ui-messages-error">{t["wrong"]}</div>' if error else "") + (
        f"<div>{t['captcha']}</div>" if captcha else ""
    )
    return _page(
        lang,
        "GSB Wi-Fi",
        f"""{notes}
<form name="f" id="f" action="/j_spring_security_check" method="post">
  <input type="text" name="j_username" />
  <input type="password" name="j_password" />
  <input type="submit" name="submit" value="{t['submit']}" />
  {view_state_input(view_state)}
</form>""",
    )


def survey_page(lang: str, view_state: str) -> str:
    """Invented: the markup of the real survey is unknown."""
    return _page(
        lang,
        "GSB Wi-Fi",
        f"""<h2>MEMNUNİYET ANKETİ</h2><p>İnternete girebilmek için lütfen anketi doldurunuz.</p>
<form id="anketForm" name="anketForm" method="post" action="/anket.html">
  <label><input type="radio" name="soru1" value="1" /> Evet</label>
  <label><input type="radio" name="soru1" value="2" /> Hayır</label>
  <button id="anketForm:gonder" name="anketForm:gonder" type="submit">GÖNDER</button>
  {view_state_input(view_state)}
</form>""",
    )


def announcement_page(lang: str, view_state: str) -> str:
    """Looks like a survey only to a careless reader."""
    return _page(
        lang,
        "Memnuniyet anketi",
        f"""<h2>DUYURU</h2><p>Memnuniyet anketi sonuçları açıklandı. Anketi dolduranlara teşekkür ederiz.</p>
<form id="duyuruForm" name="duyuruForm" method="post" action="/index.html">
  <button id="duyuruForm:kapat" name="duyuruForm:kapat" type="submit">Kapat</button>
  {view_state_input(view_state)}
</form>""",
    )


def index_page(lang, view_state, *, owner, packages, number_format, session_time, remaining_time, logout_id) -> str:
    """packages: (kind, total_mb, remaining_mb), kind is "social" or "general"; None renders no quota rows."""
    t = TEXT[lang]
    unit = "GB" if number_format.startswith("gb") else "MB"

    def row(label: str, value: str) -> str:
        return f"<tr><td>{label}:</td><td>{escape(value)}</td></tr>"

    tables = "".join(
        "<table>"
        + row(t["package"], t.get(kind, kind))
        + row(f"{t['total']} ({unit})", format_quota(total, number_format))
        + row(f"{t['remaining']} ({unit})", format_quota(remaining, number_format))
        + row(t["start"], "01.12.2026")
        + row(t["end"], "31.12.2026")
        + row(t["time_left"], remaining_time or t["remaining_time"])
        + "</table>"
        for kind, total, remaining in (packages or ())
    )
    return _page(
        lang,
        "GSB Wi-Fi",
        f"""<span class="myinfo">{t['welcome']}</span> <span class="myinfo">{escape(owner)}</span>
<span class="myinfoDuyuru">-</span>
<form id="mainPanel:kota" name="mainPanel:kota" method="post" action="/index.html">
<table>{row(t['session'], session_time or t['session_time'])}{row(t['login_time'], '16/12/2026 00:23:35')}</table>
{tables}
{view_state_input(view_state)}
</form>
<form id="servisUpdateForm" name="servisUpdateForm" method="post" action="/index.html">
  <input type="hidden" name="servisUpdateForm" value="servisUpdateForm" />
  <button id="{logout_id}" name="{logout_id}" type="submit"><span>{t['logout']}</span></button>
  {view_state_input(view_state)}
</form>
<span class="myinfosmall">4.0.5 - 2026-12-11T17:37:10Z</span>""",
    )


def limit_page(lang: str, view_state: str, *, button_id: str) -> str:
    t = TEXT[lang]
    return _page(
        lang,
        t["limit_title"],
        f"""<p>{t['limit_text']}</p>
<table><tr><td>{t['active']}: 10.22.4.18</td><td>{t['entry']}: 16/12/2026 00:01</td></tr></table>
<form id="maxForm" name="maxForm" method="post" action="/maksimumCihazHakkiDolu.html">
  <input type="hidden" name="maxForm" value="maxForm" />
  <button id="{button_id}" name="{button_id}" type="submit" onclick="PrimeFaces.ab({{s:'{button_id}'}});return false;"><span>{t['kick']}</span></button>
  {view_state_input(view_state)}
</form>""",
    )


_XML = "<?xml version='1.0' encoding='UTF-8'?>\n"


def partial_redirect(url: str, quote: str = '"') -> str:
    return f"{_XML}<partial-response><redirect url={quote}{escape(url)}{quote}></redirect></partial-response>"


def partial_update(view_state: str) -> str:
    return (
        f'{_XML}<partial-response><changes><update id="j_id1:javax.faces.ViewState:0">'
        f"<![CDATA[{view_state}]]></update></changes></partial-response>"
    )


def partial_error(name: str = "javax.faces.application.ViewExpiredException") -> str:
    return (
        f"{_XML}<partial-response><error><error-name>class {name}</error-name>"
        "<error-message><![CDATA[View could not be restored.]]></error-message></error></partial-response>"
    )
