/* What the main card says: one text and one matching button for every state. No DOM access, no text parsing. */
(() => {
  const OTHER_DEVICE = {
    title: "Başka bir cihaz bağlı olabilir",
    text: "Aynı anda tek cihaz internete girebilir. Bu bilgisayara geçerseniz diğer cihazın interneti kesilir.",
    button: "Bu bilgisayara geç", action: "takeover",
  };
  const UNREADABLE = {
    title: "Kayıtlı bilgiler okunamıyor",
    text: "Kimlik numaranızı ve şifrenizi yeniden yazıp kaydedin.",
    button: "Bilgileri yeniden yaz", action: "editAccount",
  };

  // Keys: autopilot.reason
  const REASONS = {
    other_device: {
      ...OTHER_DEVICE,
      text: `${OTHER_DEVICE.text} Bu sık oluyorsa diğer cihazda da otomatik bağlanma açık olabilir.`,
    },
    logout: {
      title: "Oturum kapalı",
      text: "Siz Bağlan'a basana kadar bağlanmaz. Ama Wi-Fi'ye yeniden katılırsanız ya da uygulama veya bilgisayar yeniden açılırsa kendiliğinden bağlanabilir. Şimdi telefonunuzdan girebilirsiniz.",
      button: "Bağlan", action: "connect",
    },
    password_rejected: {
      title: "Kimlik numarası veya şifre yanlış",
      text: "Bilgileri düzeltip kaydedin. Hesabınız kilitlenmesin diye otomatik bağlanma durdu.",
      button: "Bilgileri düzelt", action: "editAccount", alt: "Bilgiler doğru, yeniden dene",
    },
    not_accepted_waiting: {
      title: "Giriş sayfası yoğun görünüyor",
      text: "Şu an yapmanız gereken bir şey yok, uygulama bir süre sonra kendisi yeniden dener. Çok uzarsa şifrenizi kontrol edin.",
      button: "Şimdi dene", action: "connect",
    },
    not_accepted_stopped: {
      title: "Giriş birkaç denemede onaylanmadı",
      text: "Giriş sayfası yoğun ya da kayıtlı şifre yanlış olabilir. Önce şifrenizi kontrol edin.",
      button: "Şifreyi kontrol et", action: "editAccount", alt: "Şifre doğru, yeniden dene",
    },
    credentials_unreadable: UNREADABLE,
    survey_required: {
      title: "Yurt sizden bir anket istiyor",
      text: "Giriş sayfasını tarayıcıda açıp anketi doldurun. Bağlantı kendiliğinden gelmezse \"Anketi doldurdum, yeniden dene\"ye basın.",
      button: "Anketi tarayıcıda aç", action: "openPortal", alt: "Anketi doldurdum, yeniden dene",
    },
    other_app: {
      title: "Otomatik bağlanma bekliyor",
      text: "Diğer GSB Pulse uygulaması da açık. Ondan çıkınca otomatik bağlanma kendiliğinden devam eder.",
      button: "Bağlan", action: "connect",
    },
  };

  // Keys: `status` of a connect that the user started and that failed
  const FAILURES = {
    unreachable: {
      title: "Giriş sayfası yanıt vermiyor",
      text: "Yoğun saatlerde olabiliyor, sizin yaptığınız bir hata değil. Birkaç dakika sonra yeniden deneyin.",
      button: "Yeniden dene", action: "connect",
    },
    invalid_credentials: {
      title: "Kimlik numarası veya şifre kabul edilmedi",
      text: "Bilgilerinizi kontrol edin. Doğruysa giriş sayfası yoğun olabilir, biraz sonra yeniden deneyin.",
      button: "Bilgileri kontrol et", action: "editAccount", alt: "Bilgiler doğru, yeniden dene",
    },
    captcha_required: {
      title: "Giriş sayfası ek bir doğrulama istiyor",
      text: "Bu adımı uygulama yapamaz. Sayfayı tarayıcıda açıp girişi orada tamamlayın.",
      button: "Giriş sayfasını aç", action: "openPortal",
    },
    ssl_error: {
      title: "Giriş sayfasının gerçek olduğu doğrulanamadı",
      text: "Güvenliğiniz için şifreniz gönderilmedi. Bilgisayarın tarihi ve saati doğru mu bakın, sonra yeniden deneyin.",
      button: "Yeniden dene", action: "connect",
    },
    wifi_failed: {
      title: "Yurt Wi-Fi'sine bağlanılamadı",
      text: "Saatin yanındaki Wi-Fi simgesinden yurdun ağını seçin, sonra yeniden deneyin.",
      button: "Yeniden dene", action: "connect",
    },
    other_device_connected: OTHER_DEVICE,
    survey_required: REASONS.survey_required,
    decrypt_failed: UNREADABLE,
    error: {
      title: "Giriş tamamlanamadı",
      text: "Beklenmeyen bir yanıt geldi. Yeniden deneyin. Düzelmezse kayıt dosyasını size yardım eden kişiye gönderin.",
      button: "Yeniden dene", action: "connect",
    },
  };

  // Without Windows location permission the Wi-Fi name is unknown: never guess which network this is.
  const NO_WIFI_NAME = {
    title: "Wi-Fi adı okunamıyor",
    text: "Windows konum izni kapalı. Ayarlar > Gizlilik ve güvenlik > Konum bölümünde konum hizmetlerini ve masaüstü uygulamalarının konum erişimini açın, sonra uygulamayı kapatıp yeniden açın.",
    button: "Bağlan", action: "connect", known: true,
  };

  const ONLINE = ["connected", "connected_no_portal"];
  const isGsb = (ssid) => /gsb|kyk/i.test(ssid || "");

  /* `failure`: status of the user's last failed connect, or "". `known` in the answer: no guesses needed. */
  function describe(st, failure = "") {
    const status = st.overall_status;
    const wifi = st.wifi || {};
    const settings = st.settings || {};
    const primary = st.portal?.primary;
    const noName = wifi.state === "location_denied";

    if (st.busy) {
      return {
        tone: "busy", pill: "Bekleyin…", title: "Lütfen bekleyin…",
        text: st.busy_message || "Giriş sayfasına bağlanılıyor.", button: "Bekleyin…", action: "",
        logout: st.busy_message === "Giriş yapıldı, internet açılıyor…", // the login is done, only the internet is awaited
      };
    }
    // Before the first network check the snapshot holds only defaults: no check time, no WARP label.
    if (status === "offline" && st.warp?.label === "—" && !st.portal?.fetched_at) {
      return {
        tone: "busy", pill: "Kontrol ediliyor…", title: "Bağlantı kontrol ediliyor…", text: "Bu birkaç saniye sürer.",
        button: "Bekleyin…", action: "",
      };
    }
    if (status === "connected") {
      return {
        tone: "ok", pill: "Bağlı", title: "İnternete bağlısınız", text: "Yurt Wi-Fi'sinde oturumunuz açık.",
        button: "Bağlantıyı kontrol et", action: "connect", logout: true,
      };
    }
    const survey = st.autopilot?.reason === "survey_required";
    if (status === "connected_no_portal" && survey) {
      return {
        ...REASONS.survey_required, tone: "ok", pill: "Bağlı", known: true,
        text: "İnternetiniz çalışıyor. Kotanızı görmek için giriş sayfasını tarayıcıda açıp anketi doldurun.",
      };
    }
    if (status === "connected_no_portal") {
      if (st.portal?.reachable) {
        return {
          tone: "ok", pill: "Bağlı", title: "İnternete bağlısınız",
          text: "Giriş sayfasında açık bir oturum görünmüyor, bu yüzden kota bilgisi eski olabilir. Güncellemek için Bağlan'a basın.",
          button: "Bağlan", action: "connect",
        };
      }
      return {
        tone: "ok", pill: "Bağlı", title: "İnternete bağlısınız",
        text: "Giriş sayfası şu an yanıt vermiyor. Bu yüzden kota bilgisi eski olabilir.",
        button: "Kotayı yenile", action: "refresh",
      };
    }
    if (status === "authenticated_limited") {
      if (primary && primary.remaining_mb <= 0) {
        return {
          tone: "warn", pill: "Kota bitti", title: "Genel kotanız bitmiş",
          text: "İnternet bu yüzden çalışmıyor olabilir. Kota yenilenene kadar yeniden bağlanmak işe yaramaz.",
          button: "Kotayı yenile", action: "refresh", logout: true,
        };
      }
      return {
        tone: "warn", pill: "İnternet yavaş", title: "Oturumunuz açık ama internet yanıt vermiyor",
        text: "Bağlı olduğunuz modem kalabalık olabilir. Bir dakika bekleyin, düzelmezse yeniden bağlanın.",
        button: "Yeniden bağlan", action: "connect", logout: true,
      };
    }

    const pill = {
      portal_login_needed: "Giriş gerekli", online_non_gsb: noName ? "İzin gerekli" : "Başka ağdasınız",
    }[status] || "Bağlantı yok";
    const tone = status === "portal_login_needed" ? "warn" : status === "online_non_gsb" ? "info" : "off";
    if (!(st.accounts || []).length) {
      return {
        tone: tone === "off" ? "warn" : tone, pill, title: "Önce GSB hesabınızı ekleyin",
        text: "Kimlik numaranızı ve yurt Wi-Fi şifrenizi bir kere yazmanız yeterli.",
        button: "Hesap ekle", action: "addAccount",
      };
    }
    if (status === "online_non_gsb" && !noName) {
      return {
        tone, pill, title: "İnternetiniz var, ama yurt Wi-Fi'sinden değil",
        text: wifi.ssid
          ? `Şu an "${wifi.ssid}" ağındasınız. Kotanızı görmek için yurdun Wi-Fi'sine bağlanın.`
          : "Kotanızı görmek için yurdun Wi-Fi'sine bağlanın.",
        button: "Yurt girişini yine de dene", action: "connect",
      };
    }
    if (survey && !settings.auto_pilot) {
      return {
        tone: "warn", pill, known: true, ...REASONS.survey_required,
        text: "Giriş sayfasını tarayıcıda açıp anketi doldurun, sonra yeniden deneyin.",
      };
    }
    const reason = REASONS[st.autopilot?.reason];
    if (reason) return { tone: "warn", pill, known: true, ...reason };
    // Custom DNS is the likelier cause of a page that does not answer as expected.
    const dnsFirst = st.dns_blocks_quota && ["unreachable", "error"].includes(failure);
    // The state itself says whether a survey is still open.
    if (failure && failure !== "survey_required" && !dnsFirst && !(noName && failure === "wifi_failed")) {
      return { tone: "warn", pill, ...(FAILURES[failure] || FAILURES.error) };
    }
    if (st.dns_blocks_quota) {
      return {
        tone: "warn", pill, title: "Özel DNS girişi engelliyor olabilir",
        text: "Özel DNS açıkken yurdun giriş sayfası bulunamayabilir. Kapatırken Windows izin isteyebilir, Evet'e basın.",
        button: "Özel DNS'i kapat", action: "disableDns", dns: true,
      };
    }
    if (status === "portal_login_needed") {
      return {
        tone, pill, title: "Giriş yapmanız gerekiyor",
        text: settings.auto_pilot && (!wifi.ssid || isGsb(wifi.ssid) || wifi.ssid === settings.target_ssid)
          ? "Uygulama birazdan kendisi bağlanmayı dener. Beklemek istemezseniz Bağlan'a basın."
          : "Oturumunuz kapalı. İnternete girmek için Bağlan'a basın.",
        button: "Bağlan", action: "connect",
      };
    }
    if (noName) return { tone, pill, ...NO_WIFI_NAME };
    if (wifi.connected && isGsb(wifi.ssid)) {
      return {
        tone, pill, title: "Giriş sayfası yanıt vermiyor",
        text: "Yurt Wi-Fi'sindesiniz. Sayfa yoğun olabilir, sizin yaptığınız bir hata değil. Biraz sonra yeniden deneyin.",
        button: "Yeniden dene", action: "connect",
      };
    }
    return {
      tone, pill, title: "İnternet bağlantısı yok",
      text: "Saatin yanındaki Wi-Fi simgesinden yurdun ağını seçin, sonra Bağlan'a basın.",
      button: "Bağlan", action: "connect",
    };
  }

  window.pulseStatus = {
    describe,
    /* Whether a failed connect no longer describes the situation. */
    isOver: (st) => ONLINE.includes(st.overall_status) || Boolean(st.portal?.authenticated),
    failureTitle: (status) => FAILURES[status]?.title || "",
  };
})();
