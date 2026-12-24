"""Parser tests. Samples follow the portal pages described in docs/PORTAL.md."""

import pytest

from pulse.portal import parsing as p
from tests.fakeportal import pages

EN_INDEX = pages.index_page(
    "en", "12345:67890", owner="TEST KULLANICI", number_format="dot", session_time="", remaining_time="",
    packages=[("social", 5120.0, 4556.14), ("general", 32768.0, 20581.72)], logout_id="servisUpdateForm:j_idt127",
)
TR_INDEX = pages.index_page(
    "tr", "TRSTATE:99", owner="AYSE YILMAZ", number_format="tr", session_time="0 Gün 0 s 45 dk 10 sn",
    remaining_time="10 Gün 12 s 0 dk 0 sn", packages=[("general", 32768.0, 16384.5)], logout_id="servisUpdateForm:x9",
)
LIMIT = pages.limit_page("tr", "KICK_VS_999", button_id="maxForm:j_idt45")
LOGIN = pages.login_page("tr", "VS:1")


def test_english_index():
    st = p.parse_index_page(EN_INDEX)
    assert st.authenticated and not st.login_page
    assert (st.owner_name, st.portal_version[:5]) == ("TEST KULLANICI", "4.0.5")
    assert (st.session_seconds, st.login_time) == (3600 + 12 * 60 + 5, "16/12/2026 00:23:35")
    assert st.primary_package().total_mb == 32768.0 and st.primary_package().remaining_mb == 20581.72
    assert st.social_package().remaining_mb == 4556.14
    assert st.primary_package().daily_budget_mb > 1000


def test_turkish_index():
    st = p.parse_index_page(TR_INDEX)
    assert (st.owner_name, st.session_seconds) == ("AYSE YILMAZ", 45 * 60 + 10)
    package = st.primary_package()
    assert (package.total_mb, package.remaining_mb, package.remaining_days) == (32768.0, 16384.5, 10.5)
    assert (package.start_date, package.end_date) == ("01.12.2026", "31.12.2026")


def test_status_dict_shape():
    data = p.parse_index_page(EN_INDEX).to_dict()
    assert set(data) == {
        "reachable", "authenticated", "owner_name", "session_time_text", "session_seconds", "login_time",
        "portal_version", "packages", "primary", "social", "fetched_at", "error",
    }
    assert set(data["primary"]) == {
        "package_type", "total_mb", "remaining_mb", "used_mb", "percent_remaining", "percent_used",
        "start_date", "end_date", "remaining_time", "remaining_days", "daily_budget_mb",
    }


def test_upper_case_labels_gb_and_clock_duration():
    st = p.parse_index_page("""
        <div id="mainPanel:kota"><table>
          <tr><td>OTURUM SÜRESİ:</td><td>00:15:30</td></tr>
          <tr><td>GİRİŞ ZAMANI:</td><td>16/12/2026 01:00:00</td></tr>
          <tr><td>Toplam Kota (GB)</td><td>32 GB</td></tr>
          <tr><td>Kalan Kota (MB)</td><td>12 288 MB</td></tr>
        </table></div>""")
    assert (st.session_seconds, st.login_time) == (930, "16/12/2026 01:00:00")
    assert [(q.package_type, q.total_mb, q.remaining_mb) for q in st.packages] == [("Genel", 32768.0, 12288.0)]


def test_zero_remaining_and_incomplete_packages():
    def page(rows):
        return f'<div id="mainPanel:kota"><table>{rows}</table></div>'

    zero = p.parse_index_page(page(
        "<tr><td>Toplam Kota</td><td>32768</td></tr><tr><td>Kalan Kota</td><td>0,00</td></tr>"))
    assert zero.packages[0].remaining_mb == 0 and zero.packages[0].percent_used == 100
    assert p.parse_index_page(page("<tr><td>Toplam Kota</td><td>32768</td></tr>")).packages == []


@pytest.mark.parametrize("raw,expected", [
    ("4556.14", 4556.14), ("32768.0", 32768.0), ("32.768,00", 32768.0), ("32,768.00", 32768.0),
    ("16384,50", 16384.5), ("12 288 MB", 12288.0), ("12\u00a0288 MB", 12288.0), ("32 GB", 32768.0),
    ("32GB", 32768.0), ("1,5 GB", 1536.0),  # no space before the unit
    ("32.768", 32768.0), ("5.120 MB", 5120.0), ("1.048.576", 1048576.0),
    ("1.024 GB", 1.024 * 1024), ("20581.720", 20581.72), ("0.512", 0.512),
    ("0", 0.0), ("-5", None), ("nan", None), ("", None), ("-", None), ("GB", None),
])
def test_numbers(raw, expected):
    assert p.parse_number(raw) == (pytest.approx(expected) if expected is not None else None)


@pytest.mark.parametrize("raw,expected", [
    ("15 Day 23 h 36 m 24 s", 15 * 86400 + 23 * 3600 + 36 * 60 + 24),
    ("2 Gün 1 s 5 dk 10 sn", 2 * 86400 + 3600 + 300 + 10),
    ("15 gn 23 sa 23 dk 52 sn", 15 * 86400 + 23 * 3600 + 23 * 60 + 52),
    ("01:15:30", 4530), ("15:30", 930), ("", 0),
])
def test_durations(raw, expected):
    assert p.parse_duration_seconds(raw) == expected


def test_login_page_with_captcha_script_only():
    assert p.has_login_form(LOGIN) and not p.has_captcha(LOGIN)
    st = p.parse_index_page(LOGIN)
    assert st.login_page and not st.authenticated
    assert p.extract_view_state(LOGIN) == "VS:1"


@pytest.mark.parametrize("text", ["Lütfen güvenlik kodu girin", "GÜVENLİK KODU", "TEK KULLANIMLIK ŞİFRE",
                                  "do&#287;rulama kodu"])
def test_captcha_text_in_body(text):
    assert p.has_captcha(f"<html><body><div>{text}</div></body></html>")


@pytest.mark.parametrize("text", ["KULLANICI ADI VEYA ŞİFRE HATALI", "Kullanıcı adı veya şifre hatalı.",
                                  "Hatalı şifre", "Invalid username or password"])
def test_wrong_password_text_in_any_case(text):
    assert p.has_wrong_password_text(f"<body><p>{text}</p></body>")


def test_markers_in_script_head_and_comments_are_ignored():
    page = ("<html><head><title>Maksimum cihaz hakkı dolu</title></head><body><!-- captcha -->"
            "<script>var a='hatalı şifre j_spring_security_check'</script><header>ok</header></body></html>")
    assert not (p.has_captcha(page) or p.is_limit_page(page) or p.has_wrong_password_text(page)
                or p.has_login_form(page))


def test_limit_page_and_kick_form():
    assert p.is_limit_page(LIMIT) and p.is_limit_page("", "https://x/maksimumCihazHakkiDolu.html")
    assert p.is_limit_page("<body>MAKSİMUM CİHAZ HAKKI DOLU</body>")
    form = p.parse_kick_form(LIMIT)
    assert (form.source_id, form.button_name) == ("maxForm:j_idt45", "maxForm:j_idt45")
    assert (form.view_state, form.form_name) == ("KICK_VS_999", "maxForm")
    assert "10.22.4.18" in form.device_summary
    assert "KICK_VS_999" not in repr(form)


def test_kick_form_id_from_primefaces_call_and_no_form():
    page = """<body><form id="localeForm" action="/locale.html"><button id="l">Durdur</button></form>
      <form name="m" action="/maksimumCihazHakkiDolu.html">
      <button name="btn" onclick="PrimeFaces.ab({s:'m:j9'});">SONLANDIR</button></form></body>"""
    form = p.parse_kick_form(page)
    assert (form.source_id, form.button_name, form.device_summary) == ("m:j9", "btn", p.DEFAULT_DEVICE_SUMMARY)
    assert p.parse_kick_form("<body><p>Maximum device</p></body>") is None


def test_logout_form():
    form = p.parse_logout_form(TR_INDEX)
    assert (form.source_id, form.view_state, form.action) == ("servisUpdateForm:x9", "TRSTATE:99", "/index.html")
    renamed = TR_INDEX.replace("Oturumu Sonlandır", "?").replace("servisUpdateForm:x9", p.LOGOUT_BUTTON_FALLBACK_ID)
    assert p.parse_logout_form(renamed).source_id == p.LOGOUT_BUTTON_FALLBACK_ID
    assert p.parse_logout_form(LOGIN) is None


@pytest.mark.parametrize("quote", ['"', "'"])
def test_xml_redirect_quotes(quote):
    assert p.extract_xml_redirect(f"<redirect url={quote}/a.html?x=1&amp;y=2{quote}/>") == "/a.html?x=1&y=2"


@pytest.mark.parametrize("junk", ["", "   ", "<", "\x00", "plain text", "<?xml version='1.0'?>"])
def test_junk_never_raises(junk):
    assert not p.parse_index_page(junk).authenticated
    assert p.parse_kick_form(junk) is None and p.parse_logout_form(junk) is None


SURVEY = pages.survey_page("tr", "VS:2")
BUTTON = '<form id="f"><button>{}</button></form>'


@pytest.mark.parametrize("html,url", [
    (SURVEY, ""),
    ("<body><p>Yükleniyor</p></body>", "https://x/memnuniyetAnketi.html"),
    ("<body><p>ZORUNLU ANKET</p>" + BUTTON.format("Devam") + "</body>", ""),
    ("<body><p>LÜTFEN ANKETİ TAMAMLAYINIZ</p>" + BUTTON.format("Tamam") + "</body>", ""),
    ("<body><p>Ankete katılmanız gerekiyor</p>" + BUTTON.format("İleri") + "</body>", ""),
    ('<body><form id="f"><h1>Değerlendirme Anketi</h1><input type="submit" value="GÖNDER"/></form></body>', ""),
    ('<body><form id="f"><h1>Survey</h1><textarea name="a"></textarea><button>Next</button></form></body>', ""),
    ("<body><p>Anketi doldurmanız gerekmektedir</p>" + BUTTON.format("Devam") + "</body>", ""),
])
def test_survey_page(html, url):
    st = p.parse_index_page(html, url)
    assert (st.survey, st.reachable, st.authenticated, st.login_page) == (True, True, False, False)
    assert "survey" not in st.to_dict()


NOTE = "<p>Zorunlu anket: lütfen anketi doldurun</p>"


@pytest.mark.parametrize("html,url", [
    (pages.announcement_page("tr", "VS:3"), ""),
    ("<body><p>Memnuniyet anketi yakında</p></body>", ""),
    ("<body><p>Memnuniyet anketi</p>" + BUTTON.format("Kapat") + "</body>", ""),
    (f'<body>{NOTE}<form id="localeForm"><button>TR</button></form></body>', ""),
    ("<body><p>Banket salonu</p>" + '<form id="f"><select name="a"></select></form></body>', ""),
    ("<body><p>Ankete katılmak zorunlu değildir</p>" + BUTTON.format("Kapat") + "</body>", ""),
    ("<body><p>Ankete katılmak zorunlu değildir</p>" + BUTTON.format("Devam") + "</body>", ""),
    ("<body><p>Anketi doldurmanız gerekmez</p>" + BUTTON.format("Devam") + "</body>", ""),
    ("<body><p>Ankete katılmayın</p>" + BUTTON.format("Devam") + "</body>", ""),
    ("<body><p>Zorunlu anket yoktur</p>" + BUTTON.format("Devam") + "</body>", ""),
    ('<body><p>Anket sonuçları</p><form id="f"><input type="checkbox" name="a"/>Beni hatırla'
     '<button>Gönder</button></form></body>', ""),
    ('<body><p>Anket sonuçları</p><form id="f"><select name="dil"><option>TR</option></select>'
     '<button>Seç</button></form></body>', ""),
    ('<body><form id="f"><p>Anket sonuçları</p><input type="checkbox" name="a"/>Bir daha gösterme'
     '<button>Kapat</button></form></body>', ""),
    (SURVEY.replace("<h2>", "<p>Kullanıcı adı veya şifre hatalı.</p><h2>"), ""),
    (f"<body><!-- {NOTE} --><script>'{NOTE}'</script>{BUTTON.format('Gönder')}</body>", ""),
    # something else comes first
    (EN_INDEX.replace("<body>", "<body>" + NOTE), "https://x/anket.html"),
    (LOGIN.replace("<body>", "<body>" + NOTE), "https://x/anket.html"),
    (LIMIT.replace("<body>", "<body>" + NOTE), "https://x/anket.html"),
    (SURVEY.replace("<h2>", "<p>Güvenlik kodu</p><h2>"), "https://x/anket.html"),
])
def test_not_a_survey_page(html, url):
    assert not p.parse_index_page(html, url).survey
