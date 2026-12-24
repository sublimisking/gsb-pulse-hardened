"""Page recognition and parsers for the GSB portal."""

from __future__ import annotations

from dataclasses import dataclass, field
import html as stdhtml
import re
from typing import Any
import unicodedata
from urllib.parse import urlsplit

from lxml import html as lxml_html

_VIEW_STATE_RE = re.compile(
    r'name=["\']javax\.faces\.ViewState["\'][^>]*value=["\']([^"\']+)["\']', re.IGNORECASE
)
_VIEW_STATE_ALT_RE = re.compile(
    r'value=["\']([^"\']+)["\'][^>]*name=["\']javax\.faces\.ViewState["\']', re.IGNORECASE
)
_PRIMEFACES_AB_RE = re.compile(
    r"""PrimeFaces\.ab\(\{[^}]*?s\s*:\s*["']([^"']+)["']""", re.IGNORECASE | re.DOTALL
)
_REDIRECT_XML_RE = re.compile(r"""<redirect\s+url=(?:"([^"]+)"|'([^']+)')""", re.IGNORECASE)
_XML_DECL_RE = re.compile(r"^\s*<\?xml[^>]*\?>", re.IGNORECASE)
_HIDDEN_PARTS_RE = re.compile(r"<(script|head|style)\b[^>]*>.*?</\1>|<!--.*?-->", re.IGNORECASE | re.DOTALL)

# Markers and labels are compared after fold(), so they are written without Turkish letters.
CAPTCHA_MARKERS = ("captcha", "dogrulama kodu", "guvenlik kodu", "tek kullanimlik sifre")
LIMIT_URL_MARKERS = ("maksimumcihazhakkidolu", "maxdevice")
LIMIT_MARKERS = (
    "maksimumcihazhakkidolu",
    "maksimum cihaz hakki dolu",
    "maksimum giris sayisina ulastiniz",
    "maximum device",
    "maximum number of",
)
WRONG_PASSWORD_URL_MARKERS = ("error", "fail", "hata", "denied")
WRONG_PASSWORD_MARKERS = (
    "kullanici adi veya sifre hatali",
    "invalid username or password",
    "bad credentials",
    "hatali sifre",
    "kimlik dogrulama basarisiz",
    "login_error",
)
# The word alone is not enough: announcements mention surveys too.
SURVEY_MARKERS = ("anket", "survey")
_SURVEY_WORD_RE = re.compile(r"\b(?:anket|survey)")
_SURVEY_REQUEST_RE = re.compile(
    r"zorunlu anket|\banket\w* (?:\w+ ){0,2}?(?:"
    r"(?:doldur|tamamla|cevapla|yanitla|katil|bitir|gonder|cevap ver)"
    r"(?:y?[iu]n(?:[iu]z)?\b|(?:[iu]l|n)?m(?:ali|eli|adan\b|eden\b"
    r"|(?:a|e)(?:niz|si) (?:gerek|zorunlu|sart|rica)|(?:ak|ek) (?:zorun|gerek|sart)))"
    r"|katilim\w* (?:zorunlu|gerek|sart))"
)
_SURVEY_OPTIONAL_RE = re.compile(
    r"zorunlu (?:\w+ )?degil|zorunda degil|gerek(?:mez|miyor|memekte|li degil| yok)|istege bagli|gonullu"
    r"|zorunlu anket\w* (?:yok|kalk|kaldir)|m[ae]d[ae]n (?:\w+ ){0,4}?\w+bilir"
)
_CLOSE_BUTTON_RE = re.compile(r"kapat|vazgec|iptal|close|cancel")
_SURVEY_BUTTON_RE = re.compile(r"gonder|kaydet|oyla|tamamla|basla|katil|doldur|cevapla|yanitla|submit|start")
KICK_BUTTON_LABELS = ("sonlandir", "durdur", "end session", "terminate", "disconnect")
LOGOUT_BUTTON_LABELS = ("end session", "oturumu sonlandir", "cikis", "logout")
LOGOUT_BUTTON_FALLBACK_ID = "servisUpdateForm:j_idt127"

_SESSION_TIME = {"session time", "oturum suresi"}
_LOGIN_TIME = {"login time", "login zamani", "giris zamani", "giris saati"}
_PACKAGE = {"package type", "paket tipi", "kota tipi", "paket adi", "tarife"}
_TOTAL = {"total quota", "toplam kota"}
_REMAINING = {"total remaining quota", "remaining quota", "toplam kalan kota", "kalan kota"}
_START = {"start date", "baslangic tarihi"}
_END = {"expiration date", "end date", "sona erme tarihi", "son erme tarihi", "bitis tarihi"}
_TIME_LEFT = {"remaining quota time", "remaining time", "kalan kota zamani", "kalan sure"}

DEFAULT_DEVICE_SUMMARY = "Hesabınızda şu anda başka bir cihazda aktif oturum bulunuyor."


@dataclass
class QuotaPackage:
    package_type: str
    total_mb: float
    remaining_mb: float
    used_mb: float
    percent_remaining: float
    percent_used: float
    start_date: str = ""
    end_date: str = ""
    remaining_time: str = ""
    remaining_days: float | None = None
    daily_budget_mb: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "package_type": self.package_type,
            "total_mb": round(self.total_mb, 2),
            "remaining_mb": round(self.remaining_mb, 2),
            "used_mb": round(self.used_mb, 2),
            "percent_remaining": round(self.percent_remaining, 1),
            "percent_used": round(self.percent_used, 1),
            "start_date": self.start_date,
            "end_date": self.end_date,
            "remaining_time": self.remaining_time,
            "remaining_days": None if self.remaining_days is None else round(self.remaining_days, 2),
            "daily_budget_mb": None if self.daily_budget_mb is None else round(self.daily_budget_mb, 1),
        }


@dataclass
class PortalStatus:
    reachable: bool
    authenticated: bool
    login_page: bool = False  # the login form was seen; not part of to_dict()
    survey: bool = False  # a survey stands in the way; not part of to_dict() either
    owner_name: str = field(default="", repr=False)
    session_time_text: str = ""
    session_seconds: int = 0
    login_time: str = ""
    portal_version: str = ""
    packages: list[QuotaPackage] = field(default_factory=list)
    fetched_at: float = 0.0
    error: str = ""

    def primary_package(self) -> QuotaPackage | None:
        for package in self.packages:
            if fold(package.package_type) in ("total", "toplam", "genel", "ana paket", "genel kota"):
                return package
        return max(self.packages, key=lambda p: p.total_mb, default=None)

    def social_package(self) -> QuotaPackage | None:
        for package in self.packages:
            kind = fold(package.package_type)
            if "social" in kind or "sosyal" in kind:
                return package
        return None

    def to_dict(self) -> dict[str, Any]:
        primary, social = self.primary_package(), self.social_package()
        return {
            "reachable": self.reachable,
            "authenticated": self.authenticated,
            "owner_name": self.owner_name,
            "session_time_text": self.session_time_text,
            "session_seconds": self.session_seconds,
            "login_time": self.login_time,
            "portal_version": self.portal_version,
            "packages": [p.to_dict() for p in self.packages],
            "primary": primary.to_dict() if primary else None,
            "social": social.to_dict() if social else None,
            "fetched_at": self.fetched_at,
            "error": self.error,
        }


@dataclass(repr=False)
class KickForm:
    action: str
    form_name: str
    source_id: str
    button_name: str
    view_state: str
    hidden_inputs: dict[str, str]
    device_summary: str


@dataclass(repr=False)
class LogoutForm:
    action: str
    form_name: str
    source_id: str
    view_state: str


def clean_text(text: str) -> str:
    return " ".join(stdhtml.unescape(text or "").split())


def fold(text: str) -> str:
    """Lower case without Turkish letters or accents, so I/ı/İ/i all compare equal."""
    folded = unicodedata.normalize("NFKD", clean_text(text).replace("ı", "i")).lower()
    for mark in filter(unicodedata.combining, set(folded)):  # one pass per mark: a page can be large
        folded = folded.replace(mark, "")
    return folded


def _parse_doc(page_html: str):
    return lxml_html.fromstring(_XML_DECL_RE.sub("", page_html, count=1))


def _visible(page_html: str) -> str:
    """Folded markup without script, head, style and comments."""
    return fold(_HIDDEN_PARTS_RE.sub(" ", page_html))


def extract_view_state(page_html: str) -> str:
    match = _VIEW_STATE_RE.search(page_html) or _VIEW_STATE_ALT_RE.search(page_html)
    return stdhtml.unescape(match.group(1)) if match else ""


def extract_xml_redirect(body: str) -> str:
    match = _REDIRECT_XML_RE.search(body)
    return stdhtml.unescape(match.group(1) or match.group(2)) if match else ""


def has_login_form(page_html: str) -> bool:
    text = _visible(page_html)
    return any(m in text for m in ("j_spring_security_check", 'name="j_username"', "name='j_username'"))


def has_captcha(page_html: str) -> bool:
    text = _visible(page_html)
    return any(m in text for m in CAPTCHA_MARKERS)


def is_limit_page(page_html: str, url: str = "") -> bool:
    if any(m in url.lower() for m in LIMIT_URL_MARKERS):
        return True
    text = _visible(page_html)
    return any(m in text for m in LIMIT_MARKERS)


def has_wrong_password_text(page_html: str) -> bool:
    text = _visible(page_html)
    return any(m in text for m in WRONG_PASSWORD_MARKERS)


def _is_survey(page_html: str, url: str) -> bool:
    """For a page that is neither the login form nor logged in. Everything else that is known comes first."""
    if has_captcha(page_html) or is_limit_page(page_html, url) or has_wrong_password_text(page_html):
        return False
    if any(m in urlsplit(url).path.lower() for m in SURVEY_MARKERS):
        return True
    try:
        doc = _parse_doc(_HIDDEN_PARTS_RE.sub(" ", page_html))
    except Exception:
        return False
    text = fold(" ".join(doc.itertext()))
    if not _SURVEY_WORD_RE.search(text):
        return False
    is_asked = _SURVEY_REQUEST_RE.search(text) and not _SURVEY_OPTIONAL_RE.search(text)
    for form in doc.xpath("//form"):
        if "locale" in f"{form.get('action')} {form.get('id')}".lower():
            continue
        if form.xpath(".//textarea | .//input[@type='radio']"):
            return True  # questions, and the page speaks of a survey
        buttons = form.xpath(".//button | .//input[@type='submit' or @type='button'] | .//a[@onclick]")
        labels = [fold(f"{b.text_content()} {b.get('value') or ''}") for b in buttons]
        labels = [label for label in labels if not _CLOSE_BUTTON_RE.search(label)]
        if not labels:
            continue
        if is_asked:
            return True
        names = [form.get(key) or "" for key in ("id", "name", "action")]
        if not _SURVEY_WORD_RE.search(fold(" ".join([*form.itertext(), *names, *labels]))):
            continue
        fields = form.xpath(".//select | .//input[@type='checkbox']")
        if fields or any(_SURVEY_BUTTON_RE.search(label) for label in labels):
            return True
    return False


def parse_number(raw: str) -> float | None:
    """MB value; a GB suffix in the value multiplies by 1024."""
    text = re.sub(r"\s", "", clean_text(raw))
    unit = re.search(r"(mb|gb)$", text, re.IGNORECASE)
    is_gb = bool(unit) and unit.group().lower() == "gb"
    if unit:
        text = text[: unit.start()]
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    elif not is_gb and re.fullmatch(r"[1-9]\d{0,2}(\.\d{3})+", text):
        text = text.replace(".", "")  # Turkish thousands separator
    if not re.fullmatch(r"\d+(\.\d+)?", text):
        return None
    return float(text) * (1024.0 if is_gb else 1.0)


def _amount(pattern: str, text: str) -> int:
    match = re.search(rf"(\d+)\s*(?:{pattern})", text)
    return int(match.group(1)) if match else 0


def parse_duration_seconds(raw: str) -> int:
    """'0 Day 2 h 15 m 40 s', '15 Gün 23 s 36 dk 24 sn' (s = saat), '01:15:30' or '15:30'."""
    text = fold(raw)
    days = _amount(r"days?|gun|gn\b|d\b", text)
    if any(token in text for token in ("gun", "gn", "sa", "dk", "dakika", "sn")):
        hours, minutes, seconds = _amount(r"saat|sa\b|s\b", text), _amount(r"dakika|dk\b", text), _amount(r"saniye|sn\b", text)
    else:
        hours = _amount(r"hours?|hr\b|h\b", text)
        minutes = _amount(r"mins?|minutes?|m\b", text)
        seconds = _amount(r"secs?|seconds?|s\b", text)
    total = days * 86400 + hours * 3600 + minutes * 60 + seconds
    if total:
        return total
    match = re.search(r"\b(\d{1,3}):(\d{2})(?::(\d{2}))?\b", text)
    if not match:
        return 0
    first, second, third = match.groups()
    if third is None:
        return int(first) * 60 + int(second)
    return int(first) * 3600 + int(second) * 60 + int(third)


def _package(raw: dict[str, Any]) -> QuotaPackage | None:
    total, remaining = raw.get("total"), raw.get("remaining")
    if total is None or remaining is None:
        return None
    percent = remaining / total * 100.0 if total > 0 else 0.0
    left = parse_duration_seconds(raw.get("remaining_time", ""))
    days = left / 86400.0 if left else None
    return QuotaPackage(
        package_type=raw["type"],
        total_mb=total,
        remaining_mb=remaining,
        used_mb=max(0.0, total - remaining),
        percent_remaining=percent,
        percent_used=max(0.0, min(100.0, 100.0 - percent)),
        start_date=raw.get("start_date", ""),
        end_date=raw.get("end_date", ""),
        remaining_time=raw.get("remaining_time", ""),
        remaining_days=days,
        daily_budget_mb=remaining / max(days, 0.25) if days else None,
    )


def parse_index_page(page_html: str, url: str = "") -> PortalStatus:
    """Status of any portal page; authenticated only for the logged-in main page."""
    if not page_html or not page_html.strip():
        return PortalStatus(reachable=True, authenticated=False)
    if has_login_form(page_html):
        return PortalStatus(reachable=True, authenticated=False, login_page=True)
    try:
        doc = _parse_doc(page_html)
    except Exception as exc:
        return PortalStatus(
            reachable=True, authenticated=False, error=f"HTML ayrıştırma hatası: {type(exc).__name__}"
        )
    if not doc.xpath('//*[@id="mainPanel:kota" or @id="servisUpdateForm"]'):
        return PortalStatus(reachable=True, authenticated=False, survey=_is_survey(page_html, url))

    status = PortalStatus(reachable=True, authenticated=True)
    for span in doc.xpath('//span[contains(@class,"myinfo")]'):
        text, css = clean_text(span.text_content()), span.get("class")
        if "myinfosmall" in css:
            if not status.portal_version and re.match(r"\d+\.\d+\.\d+", text):
                status.portal_version = text
        elif "myinfoDuyuru" not in css and text and not status.owner_name:
            if not fold(text).startswith(("welcome", "hosgeldin", "hos geldin")):
                status.owner_name = text

    cells = [clean_text(td.text_content()) for td in doc.xpath("//td")]
    raw_packages: list[dict[str, Any]] = []

    def current() -> dict[str, Any]:
        if not raw_packages:
            raw_packages.append({"type": "Genel"})
        return raw_packages[-1]

    for cell, value in zip(cells, [*cells[1:], ""]):
        label = fold(cell).rstrip(":").strip()
        quota_label = re.sub(r" \((mb|gb)\)$", "", label)
        if label in _SESSION_TIME:
            status.session_time_text = value
            status.session_seconds = parse_duration_seconds(value)
        elif label in _LOGIN_TIME:
            status.login_time = value
        elif label in _PACKAGE:
            raw_packages.append({"type": value or "Genel"})
        elif quota_label in _TOTAL or quota_label in _REMAINING:
            package, number = current(), parse_number(value)
            if number is not None:
                package["total" if quota_label in _TOTAL else "remaining"] = number
        elif raw_packages:
            if label in _START:
                current()["start_date"] = value
            elif label in _END:
                current()["end_date"] = value
            elif label in _TIME_LEFT:
                current()["remaining_time"] = value

    status.packages = [p for p in map(_package, raw_packages) if p]
    return status


def _source_id(button, form) -> str:
    if button is not None:
        if button.get("id"):
            return button.get("id")
        match = _PRIMEFACES_AB_RE.search(button.get("onclick") or "")
        if match:
            return match.group(1)
    match = _PRIMEFACES_AB_RE.search(stdhtml.unescape(lxml_html.tostring(form, encoding="unicode")))
    return match.group(1) if match else ""


def _find_kick_form(doc):
    forms = doc.xpath("//form")
    for form in forms:
        if "locale" in (form.get("action") or "").lower() or "locale" in (form.get("id") or "").lower():
            continue
        for button in form.xpath(".//button | .//input[@type='submit']"):
            label = fold(button.text_content() or button.get("value") or "")
            if any(m in label for m in KICK_BUTTON_LABELS):
                return form, button
    for form in forms:
        if any(m in (form.get("action") or "").lower() for m in ("maksimumcihaz", "maxdevice")):
            return form, next(iter(form.xpath(".//button")), None)
    return None, None


def _device_summary(doc) -> str:
    rows = []
    for row in doc.xpath("//table//tr"):
        text = clean_text(row.text_content())
        low = fold(text)
        if (
            0 < len(text) < 160
            and any(k in low for k in ("ip", "mac", "cihaz", "device", "oturum", "giris", "202", ":"))
            and not any(k in low for k in ("sonlandir", "end session"))
        ):
            rows.append(text)
    return " • ".join(rows[:3]) or DEFAULT_DEVICE_SUMMARY


def parse_kick_form(page_html: str) -> KickForm | None:
    try:
        doc = _parse_doc(page_html)
    except Exception:
        return None
    form, button = _find_kick_form(doc)
    if form is None:
        return None
    source_id = _source_id(button, form)
    if not source_id:
        return None
    hidden = {i.get("name"): i.get("value") or "" for i in form.xpath(".//input[@type='hidden']") if i.get("name")}
    return KickForm(
        action=form.get("action") or "/maksimumCihazHakkiDolu.html",
        form_name=form.get("name") or form.get("id") or "",
        source_id=source_id,
        button_name=(button.get("name") if button is not None else "") or source_id,
        view_state=extract_view_state(page_html),
        hidden_inputs=hidden,
        device_summary=_device_summary(doc),
    )


def parse_logout_form(page_html: str) -> LogoutForm | None:
    view_state = extract_view_state(page_html)
    if not view_state:
        return None
    try:
        doc = _parse_doc(page_html)
    except Exception:
        return None
    for form in doc.xpath('//form[@id="servisUpdateForm" or @name="servisUpdateForm"]')[:1]:
        buttons = form.xpath(".//button")
        source_id = next(
            (b.get("id") for b in buttons
             if b.get("id") and any(m in fold(b.text_content()) for m in LOGOUT_BUTTON_LABELS)),
            "",
        ) or next((b.get("id") for b in buttons if b.get("id") == LOGOUT_BUTTON_FALLBACK_ID), "")
        if source_id:
            return LogoutForm(
                action=form.get("action") or "/index.html",
                form_name=form.get("name") or form.get("id"),
                source_id=source_id,
                view_state=view_state,
            )
    return None
