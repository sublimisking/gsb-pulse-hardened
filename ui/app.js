/* GSB Pulse Hardened: page controller (simple and advanced mode, modems, DNS, accounts, settings) */
(() => {
  const RING_CIRCUMFERENCE = 2 * Math.PI * 56;
  let currentState = null;
  let sessionTimerBase = 0;
  let sessionTimerSyncedAt = Date.now();
  let isAuthenticated = false;
  let autoLogoutAt = null;
  let lastFailure = ""; // status of the user's last failed connect
  let failureSsid = "";

  let cachedModems = [];
  let modemFilter = "gsb";
  let selectedBssid = "";
  let dnsBenchmarkMap = {};

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  // ── Bridge ──────────────────────────────────────────────────────────────
  const bridge = new Proxy({}, { get: (_, name) => (...args) => callBridge(name, args) });
  const api = () => (window.pywebview ? bridge : null);

  // The callers of these methods show the returned message themselves.
  const SELF_REPORTING = new Set([
    "connect", "takeover", "disconnect", "resolve_kick", "switch_account", "toggle_warp",
    "scan_modems", "connect_modem", "apply_dns_preset", "toggle_custom_dns", "apply_custom_dns",
    "see_quota_disable_dns", "flush_dns", "run_speed_test",
    "set_auto_logout", "cancel_auto_logout", "check_updates", "install_update", "add_account", "update_account", "import_legacy",
  ]);

  async function callBridge(name, args) {
    let res;
    try {
      res = await window.pywebview.api[name](...args);
    } catch (_) {
      res = { ok: false, message: "İşlem tamamlanamadı." };
    }
    if (res && res.ok === false && !SELF_REPORTING.has(name)) {
      renderState(currentState); // puts a rejected switch back
      showToast(res.message || "İşlem tamamlanamadı.", "error");
      throw new Error(`${name} failed`);
    }
    return res;
  }

  // Replaces markup only when it changed, so open lists and focus survive state updates.
  const renderedHtml = new WeakMap();
  function setHtml(el, html) {
    if (renderedHtml.get(el) === html) return false;
    renderedHtml.set(el, html);
    el.innerHTML = html;
    return true;
  }

  // ── Formatting helpers ──────────────────────────────────────────────────
  const fmtNum = (n, digits) => n.toFixed(digits).replace(".", ",");
  function fmtGB(mb) {
    if (mb === null || mb === undefined || isNaN(mb)) return "—";
    return mb >= 1024 ? `${fmtNum(mb / 1024, mb >= 10240 ? 1 : 2)} GB` : `${mb.toFixed(0)} MB`;
  }
  const fmtAbout = (mb) => (mb >= 1024 ? `${fmtNum(mb / 1024, 1)} GB` : fmtGB(mb));
  function fmtRingGB(mb) {
    if (mb === null || mb === undefined || isNaN(mb)) return "—";
    return fmtNum(mb / 1024, mb >= 10240 ? 1 : 2);
  }
  function fmtSpeed(kbps) {
    if (!kbps || kbps < 0.1) return "0 KB/s";
    return kbps >= 1024 ? fmtNum(kbps / 1024, 2) + " MB/s" : kbps.toFixed(0) + " KB/s";
  }
  function fmtDuration(sec) {
    sec = Math.max(0, Math.floor(sec || 0));
    const d = Math.floor(sec / 86400);
    const h = Math.floor((sec % 86400) / 3600);
    const m = Math.floor((sec % 3600) / 60);
    const s = sec % 60;
    const pad = (n) => String(n).padStart(2, "0");
    return d > 0 ? `${d}g ${pad(h)}:${pad(m)}:${pad(s)}` : `${pad(h)}:${pad(m)}:${pad(s)}`;
  }
  function fmtTimeAgo(ts) {
    if (!ts) return "—";
    const diff = Math.max(0, Math.floor(Date.now() / 1000 - ts));
    if (diff < 10) return "Az önce";
    if (diff < 60) return `${diff} sn önce`;
    const mins = Math.floor(diff / 60);
    return mins < 60 ? `${mins} dk önce` : `${Math.floor(mins / 60)} sa önce`;
  }
  function fmtDaysLeft(pkg) {
    if (pkg.remaining_days == null) return pkg.remaining_time || "";
    return pkg.remaining_days >= 1 ? `${Math.floor(pkg.remaining_days)} gün` : "1 günden az";
  }
  function mark(el, on, attribute = "aria-pressed") {
    el.classList.toggle("active", on);
    if (attribute === "aria-current" && !on) el.removeAttribute(attribute);
    else el.setAttribute(attribute, String(on));
  }
  function escapeHtml(str) {
    return String(str ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  // ── Toast notifications (non-focus-stealing fixed DOM region) ───────────
  function showToast(message, type = "info", durationMs = 0) {
    durationMs ||= Math.max(type === "error" || type === "warn" ? 8000 : 4500, message.length * 80);
    const dialog = document.querySelector("dialog[open]");
    if (dialog && type !== "warn" && type !== "error") return;
    const region = $("#toast-region");
    const host = dialog || document.body;
    if (region.parentElement !== host) host.appendChild(region);
    const toast = document.createElement("div");
    toast.className = `toast-item ${type}`;
    toast.setAttribute("role", "status");
    toast.innerHTML = `
      <span>${escapeHtml(message)}</span>
      <button type="button" class="toast-close" aria-label="Kapat">×</button>
    `;
    const removeToast = () => {
      clearTimeout(timer);
      toast.remove();
    };
    toast.querySelector(".toast-close").addEventListener("click", removeToast);
    region.appendChild(toast);

    if (typeof document.ariaNotify === "function") {
      try { document.ariaNotify(message); } catch (_) {}
    } else {
      $("#sr-announcer").textContent = message;
    }

    const timer = setTimeout(() => {
      if (!toast.contains(document.activeElement)) {
        toast.remove();
      }
    }, durationMs);
  }
  $$("dialog").forEach((d) => d.addEventListener("close", () => document.body.appendChild($("#toast-region"))));

  // ── Navigation & Simple/Advanced Mode ───────────────────────────────────
  const VIEW_TITLES = {
    dashboard: "Genel bakış",
    modems: "Modemler",
    dns: "DNS ve testler",
    accounts: "Hesaplar",
    settings: "Ayarlar",
    logs: "Kayıtlar",
  };

  function switchView(name) {
    $$(".nav-btn").forEach((b) => mark(b, b.dataset.view === name, "aria-current"));
    $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${name}`));
    $("#page-title").textContent = VIEW_TITLES[name] || "GSB Pulse Hardened";
    if (name === "logs") loadLogs();
    if (name === "modems" && cachedModems.length === 0) triggerModemScan(false);
    if (name === "dns" && currentState?.dns) renderDnsView(currentState.dns);
  }

  $$(".nav-btn").forEach((btn) => btn.addEventListener("click", () => switchView(btn.dataset.view)));
  $("#topbar-account-pill").addEventListener("click", () => switchView("accounts"));
  $("#btn-goto-modems").addEventListener("click", () => switchView("modems"));

  function applyUiMode(mode) {
    const m = mode === "simple" ? "simple" : "advanced";
    document.documentElement.dataset.mode = m;
    $$(".mode-btn").forEach((b) => mark(b, b.dataset.uiMode === m));
  }

  $$(".mode-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const m = btn.dataset.uiMode;
      applyUiMode(m);
      if (api()) await api().update_settings({ ui_mode: m });
    });
  });

  function applyTheme(theme) {
    const valid = ["komuta", "kagit", "terminal", "gece"];
    const t = valid.includes(theme) ? theme : "komuta";
    document.documentElement.dataset.theme = t;
    $$(".theme-card").forEach((c) => mark(c, c.dataset.themePick === t));
  }

  $$(".theme-card").forEach((card) => {
    card.addEventListener("click", async () => {
      const t = card.dataset.themePick;
      applyTheme(t);
      if (api()) await api().update_settings({ theme: t });
    });
  });

  // ── Keyboard Shortcuts ──────────────────────────────────────────────────
  document.addEventListener("keydown", (e) => {
    if (!e.ctrlKey || document.querySelector("dialog[open]")) return;
    if (e.key.toLowerCase() === "r") {
      e.preventDefault();
      $("#btn-refresh").click();
    } else if (e.key === "Enter") {
      e.preventDefault();
      $("#btn-hero-connect").click();
    } else if (e.key.toLowerCase() === "m") {
      e.preventDefault();
      const next = document.documentElement.dataset.mode === "simple" ? "advanced" : "simple";
      applyUiMode(next);
      if (api()) api().update_settings({ ui_mode: next });
    } else if (["1", "2", "3", "4", "5", "6"].includes(e.key)) {
      const order = ["dashboard", "modems", "dns", "accounts", "settings", "logs"];
      switchView(order[parseInt(e.key, 10) - 1]);
    }
  });

  // ── Quota Rings & Bandwidth ─────────────────────────────────────────────
  function renderRing(prefix, pkg, defaultTitle) {
    const fg = $(`#${prefix}-ring-fg`);
    const pctBadge = $(`#${prefix}-pkg-pct`);
    if (!pkg) {
      $(`#${prefix}-pkg-title`).textContent = defaultTitle;
      $(`#${prefix}-pkg-dates`).textContent = "Bağlandığınızda burada görünür";
      pctBadge.textContent = "—";
      $(`#${prefix}-rem-gb`).textContent = "—";
      $(`#${prefix}-total-gb`).textContent = "—";
      $(`#${prefix}-used-gb`).textContent = "—";
      if (prefix === "primary") {
        $(`#${prefix}-daily-gb`).textContent = "—";
        $(`#${prefix}-rem-time`).textContent = "—";
      }
      fg.style.strokeDashoffset = RING_CIRCUMFERENCE;
      return;
    }

    const pct = Math.max(0, Math.min(100, pkg.percent_remaining));
    fg.style.strokeDashoffset = (RING_CIRCUMFERENCE * (1 - pct / 100)).toFixed(2);
    fg.classList.remove("brass", "crimson");
    pctBadge.classList.remove("olive", "steel", "brass", "crimson");
    if (pct <= 15) {
      fg.classList.add("crimson");
      pctBadge.classList.add("crimson");
    } else if (pct <= 35) {
      fg.classList.add("brass");
      pctBadge.classList.add("brass");
    } else {
      pctBadge.classList.add(prefix === "social" ? "steel" : "olive");
    }

    const titleMap = { total: "Genel kota", toplam: "Genel kota", "social media": "Sosyal medya kotası", "sosyal medya": "Sosyal medya kotası" };
    $(`#${prefix}-pkg-title`).textContent = titleMap[(pkg.package_type || "").toLowerCase()] || pkg.package_type || defaultTitle;
    $(`#${prefix}-pkg-dates`).textContent = pkg.cached_note
      ? pkg.cached_note
      : (pkg.start_date && pkg.end_date ? `${pkg.start_date} – ${pkg.end_date}` : "Bu dönem");
    pctBadge.textContent = `%${pct.toFixed(0)} kaldı`;
    $(`#${prefix}-rem-gb`).textContent = fmtRingGB(pkg.remaining_mb);
    $(`#${prefix}-total-gb`).textContent = fmtGB(pkg.total_mb);
    $(`#${prefix}-used-gb`).textContent = fmtGB(pkg.used_mb);
    if (prefix === "primary") {
      $(`#${prefix}-daily-gb`).textContent = pkg.daily_budget_mb ? fmtAbout(pkg.daily_budget_mb) : "—";
      $(`#${prefix}-rem-time`).textContent = fmtDaysLeft(pkg) || "—";
      $(`#${prefix}-rem-time`).title = pkg.remaining_time || "";
    }
  }

  function renderBandwidth(bw) {
    if (!bw) return;
    $("#bw-rx").textContent = fmtSpeed(bw.rx_kbps);
    $("#bw-tx").textContent = fmtSpeed(bw.tx_kbps);
    $("#bw-session-total").textContent = `Bu oturumda: ${fmtNum(bw.session_total_mb || 0, 1)} MB`;

    const pts = bw.spark_rx || [];
    if (pts.length < 2) return;
    const W = 320, H = 68, padTop = 8, padBot = 4;
    const maxVal = Math.max(50, ...pts);
    const step = W / (pts.length - 1);
    const coords = pts.map((v, i) => [
      (i * step).toFixed(1),
      (H - padBot - (v / maxVal) * (H - padTop - padBot)).toFixed(1),
    ]);
    const lineD = "M " + coords.map(([x, y]) => `${x},${y}`).join(" L ");
    $("#spark-line").setAttribute("d", lineD);
    $("#spark-area").setAttribute("d", `${lineD} L ${W},${H} L 0,${H} Z`);
  }

  // ── Subtle Portal Hints Renderer ────────────────────────────────────────
  function renderHints(hints) {
    const boxes = [
      [$("#portal-hints-box"), $("#portal-hints-list")],
      [$("#simple-hints-box"), $("#simple-hints-list")],
    ];
    for (const [box, list] of boxes) {
      if (!hints || hints.length === 0) {
        box.classList.add("hidden");
        box.open = false;
      } else {
        box.classList.remove("hidden");
        setHtml(list, hints.map((h) => `<li>${escapeHtml(h)}</li>`).join(""));
      }
    }
  }

  // ── MODEM RADAR & LIST ──────────────────────────────────────────────────
  async function triggerModemScan(active = true) {
    if (!api()) return;
    const btn = $("#btn-scan-modems");
    btn.disabled = true;
    btn.textContent = "Taranıyor…";
    if (!cachedModems.length) $("#modem-list").innerHTML = `<div class="empty-box">Yakındaki modemler aranıyor. Birkaç saniye sürer.</div>`;
    try {
      const res = await api().scan_modems(active);
      if (res && res.ok) {
        cachedModems = res.aps || [];
        $("#nav-modem-count").textContent = String(res.gsb_count || 0);
        $("#nav-modem-count").classList.remove("hidden");
        if (!selectedBssid && res.best_gsb) selectedBssid = res.best_gsb.bssid;
        renderModems();
      } else {
        showToast((res && (res.error || res.message)) || "Modemler aranamadı.", "warn");
        if (!cachedModems.length) $("#modem-list").innerHTML = `<div class="empty-box">Modemler aranamadı. Bilgisayarın Wi-Fi'si açık mı bakın, sonra <strong>Yeniden tara</strong> düğmesine basın.</div>`;
      }
    } finally {
      btn.disabled = false;
      btn.textContent = "Yeniden tara";
    }
  }

  function filteredModems() {
    if (modemFilter === "gsb") return cachedModems.filter((a) => a.is_gsb);
    if (modemFilter === "5g") return cachedModems.filter((a) => a.is_5ghz);
    return cachedModems;
  }

  function renderModems() {
    const list = filteredModems();
    $("#radar-count-tag").textContent = `${list.length} modem`;

    const bestGsb = cachedModems.find((a) => a.recommended);
    const btnBest = $("#btn-connect-best-modem");
    if (bestGsb) {
      $("#modem-best-banner").textContent = `Önerilen: ${bestGsb.ssid}, sinyal %${bestGsb.signal}, puan ${bestGsb.score}`;
      btnBest.classList.remove("hidden");
      btnBest.onclick = () => connectToModem(bestGsb.ssid, bestGsb.bssid);
    } else {
      $("#modem-best-banner").textContent = "Yakında GSB modemi bulunamadı.";
      btnBest.classList.add("hidden");
    }

    // Draw SVG Radar Nodes
    const nodesG = $("#radar-nodes");
    nodesG.innerHTML = list
      .map((ap) => {
        const cx = (ap.radar_x * 96).toFixed(1);
        const cy = (ap.radar_y * 96).toFixed(1);
        let fill = "var(--accent-steel)";
        if (ap.recommended) fill = "var(--accent-brass)";
        else if (ap.is_5ghz) fill = "var(--accent-olive)";
        const isSel = ap.bssid === selectedBssid;
        return `
          <g class="radar-node ${isSel ? "selected" : ""}" data-radar-bssid="${escapeHtml(ap.bssid)}">
            ${ap.is_current ? `<circle cx="${cx}" cy="${cy}" r="11" fill="none" stroke="var(--accent-olive)" stroke-width="1.5" stroke-dasharray="2 2"/>` : ""}
            ${isSel ? `<circle class="halo" cx="${cx}" cy="${cy}" r="10"/>` : ""}
            <circle class="blip" cx="${cx}" cy="${cy}" r="${ap.recommended ? 7 : 5.5}" fill="${fill}" stroke="var(--bg-canvas)"/>
            <title>${escapeHtml(ap.ssid)} • ${escapeHtml(ap.bssid)} • ${escapeHtml(ap.band)} • %${ap.signal}</title>
          </g>
        `;
      })
      .join("");

    nodesG.querySelectorAll("[data-radar-bssid]").forEach((g) => {
      g.addEventListener("click", () => {
        selectedBssid = g.dataset.radarBssid;
        renderModems();
      });
    });

    // Render Selected Modem Inspector
    const selAp = list.find((a) => a.bssid === selectedBssid) || list[0];
    const box = $("#selected-ap-box");
    if (selAp) {
      selectedBssid = selAp.bssid;
      const staTxt = selAp.connected_stations != null ? `${selAp.connected_stations}` : "bilinmiyor";
      const utilTxt = selAp.channel_util_pct != null ? `%${selAp.channel_util_pct}` : "bilinmiyor";
      box.innerHTML = `
        <div class="modem-title-line">
          <strong>${escapeHtml(selAp.ssid)}</strong>
          <span class="score-pill">Puan ${selAp.score}</span>
        </div>
        <div>Sinyal: <strong>%${selAp.signal}</strong></div>
        <div>Bağlı cihaz: <strong>${staTxt}</strong></div>
        <div>Doluluk: <strong>${utilTxt}</strong></div>
        <div class="muted"><span class="code">${escapeHtml(selAp.bssid)}</span>, ${escapeHtml(selAp.band)}, kanal ${selAp.channel || "?"}</div>
        <button type="button" class="primary-btn" id="btn-radar-connect">Bu modeme bağlan</button>
      `;
      $("#btn-radar-connect").addEventListener("click", () => connectToModem(selAp.ssid, selAp.bssid));
    } else {
      box.innerHTML = `<span class="muted">Bu seçimde modem yok.</span>`;
    }

    // Render Structured List
    const listEl = $("#modem-list");
    if (!list.length) {
      listEl.innerHTML = `<div class="empty-box">Bu seçimde modem yok. <strong>Tümü</strong> seçeneğine bakın ya da yeniden tarayın.</div>`;
      return;
    }

    listEl.innerHTML = list
      .map((ap) => {
        const cls = [
          "modem-row",
          ap.recommended ? "recommended" : "",
          ap.is_current ? "current" : "",
          ap.bssid === selectedBssid ? "selected" : "",
        ].join(" ");
        const sta = ap.connected_stations != null ? `<span>${ap.connected_stations} cihaz bağlı</span>` : "";
        const util = ap.channel_util_pct != null ? `<span>Doluluk %${ap.channel_util_pct}</span>` : "";
        return `
          <div class="${cls}" data-list-bssid="${escapeHtml(ap.bssid)}">
            <div>
              <div class="modem-title-line">
                <span class="modem-ssid">${escapeHtml(ap.ssid)}</span>
                <span class="score-pill">Puan ${ap.score}</span>
                ${ap.recommended ? '<span class="badge brass">Önerilen</span>' : ""}
                ${ap.is_current ? '<span class="badge olive">Bağlı</span>' : ""}
              </div>
              <div class="modem-metrics num">
                <span>Sinyal %${ap.signal}</span>
                <span>${escapeHtml(ap.band || "Wi-Fi")}</span>
                ${sta}
                ${util}
                <span>Kanal ${ap.channel || "?"} ${escapeHtml(ap.radio_type || "")}</span>
                <span class="code">${escapeHtml(ap.bssid)}</span>
              </div>
            </div>
            <button type="button" class="secondary-btn" data-conn-bssid="${escapeHtml(ap.bssid)}" data-conn-ssid="${escapeHtml(ap.ssid)}">
              ${ap.is_current ? "Yeniden bağlan" : "Bağlan"}
            </button>
          </div>
        `;
      })
      .join("");

    listEl.querySelectorAll("[data-list-bssid]").forEach((row) => {
      row.addEventListener("click", (e) => {
        if (e.target.closest("button")) return;
        selectedBssid = row.dataset.listBssid;
        renderModems();
      });
    });

    listEl.querySelectorAll("[data-conn-bssid]").forEach((btn) => {
      btn.addEventListener("click", () => connectToModem(btn.dataset.connSsid, btn.dataset.connBssid));
    });
  }

  async function connectToModem(ssid, bssid) {
    if (!api()) return;
    showToast(`${ssid} modemine bağlanılıyor…`, "info");
    const res = await api().connect_modem(ssid, bssid, true);
    if (res && res.message) showToast(res.message, res.ok ? "success" : "warn");
    triggerModemScan(false);
  }

  $("#btn-scan-modems").addEventListener("click", () => triggerModemScan(true));
  $$("#modem-filter-group .seg-btn").forEach((b) => {
    b.addEventListener("click", () => {
      modemFilter = b.dataset.mfilter;
      $$("#modem-filter-group .seg-btn").forEach((x) => mark(x, x === b));
      renderModems();
    });
  });

  // ── DNS & PING VIEW ─────────────────────────────────────────────────────
  function renderDnsView(dns) {
    if (!dns) return;
    $("#dns-iface").textContent = dns.interface || "Wi-Fi";
    const modeMap = { dhcp: "Otomatik (yurdun DNS'i)", static: "Özel DNS", unknown: "Henüz bilinmiyor" };
    $("#dns-mode").textContent = modeMap[dns.mode] || dns.mode;
    $("#dns-servers").textContent = dns.servers && dns.servers.length ? dns.servers.join(", ") : "Yurdun sunucusu";
    if (dns.system_gsb_ip) {
      $("#dns-gsb-ip").textContent = `Bulunuyor (${dns.system_gsb_ip})`;
    } else if (!dnsBenchmarkMap._tested) {
      $("#dns-gsb-ip").textContent = "Bulunamadı";
    }

    const masterToggle = $("#dns-master-toggle");
    if (masterToggle) masterToggle.checked = Boolean(dns.custom_dns_on);
    $("#btn-dns-see-quota").classList.toggle("hidden", !dns.custom_dns_on);
    if (dns.custom_dns_on) {
      $("#dns-master-desc").textContent = "Açık. Kotanız görünmüyorsa kapatın.";
    } else if (dns.using_public_dns) {
      $("#dns-master-desc").textContent = `Kapalı. Ağınız şu an kendiliğinden ${(dns.servers || []).join(", ")} kullanıyor.`;
    } else {
      $("#dns-master-desc").textContent = "Kapalı. Yurdun kendi DNS'i kullanılıyor, kotanızı görmek için en uygunu budur.";
    }

    const grid = $("#dns-presets-grid");
    const presets = dns.presets || [];
    const changed = setHtml(grid, presets
      .map((p) => {
        const isActive = dns.preset_id === p.id;
        const bm = dnsBenchmarkMap[p.id];
        const msTxt = bm ? (bm.reachable ? `${bm.latency_ms} ms` : "Yanıt yok") : isActive ? "Kullanılıyor" : p.tag;
        const gsbNote = bm && p.id !== "dhcp" ? `Giriş sayfasını ${bm.gsb_resolved ? "buluyor" : "bulamıyor"}` : "";
        return `
          <article class="dns-preset-card ${isActive ? "active" : ""}">
            <div class="dns-preset-head">
              <strong>${escapeHtml(p.name)}</strong>
              <span class="mini-tag ${isActive ? "on" : ""}">${escapeHtml(msTxt)}</span>
            </div>
            <div class="dns-desc">${escapeHtml(p.desc)}</div>
            ${p.primary ? `<div class="muted num">${p.primary}, ${p.secondary}</div>` : ""}
            ${gsbNote ? `<div class="muted">${gsbNote}</div>` : ""}
            <button type="button" class="secondary-btn" data-dns-preset="${p.id}">${isActive ? "Yeniden uygula" : "Bunu kullan"}</button>
          </article>
        `;
      })
      .join(""));
    if (!changed) return;

    grid.querySelectorAll("[data-dns-preset]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const res = await api().apply_dns_preset(btn.dataset.dnsPreset);
        if (res && res.message) showToast(res.message, res.ok ? "success" : "warn");
        if (res && res.dns) renderDnsView(res.dns);
      });
    });
  }

  $("#dns-master-toggle").addEventListener("change", async (e) => {
    if (!api()) return;
    const enable = e.target.checked;
    const res = await api().toggle_custom_dns(enable);
    if (res && res.message) showToast(res.message, res.ok ? "success" : "warn");
    if (res && res.dns) renderDnsView(res.dns);
  });

  async function runSeeQuotaDisableDns() {
    if (!api()) return;
    showToast("Özel DNS kapatılıyor, sonra kotanıza bakılacak…", "info");
    const res = await api().see_quota_disable_dns();
    if (res && res.message) showToast(res.message, res.ok ? "success" : "warn", 6000);
  }
  $("#btn-hero-see-quota").addEventListener("click", runSeeQuotaDisableDns);
  $("#btn-simple-see-quota").addEventListener("click", runSeeQuotaDisableDns);
  $("#btn-dns-see-quota").addEventListener("click", runSeeQuotaDisableDns);

  $("#btn-benchmark-dns").addEventListener("click", async () => {
    if (!api()) return;
    const btn = $("#btn-benchmark-dns");
    btn.disabled = true;
    btn.textContent = "Ölçülüyor…";
    try {
      const res = await api().benchmark_dns();
      dnsBenchmarkMap = { _tested: true };
      (res.results || []).forEach((r) => { dnsBenchmarkMap[r.id] = r; });
      $("#dns-gsb-ip").textContent = res.system_gsb_ip ? `Bulunuyor (${res.system_gsb_ip})` : "Bulunamadı";
      if (currentState?.dns) renderDnsView(currentState.dns);
      if (res.fastest) {
        showToast(`En hızlısı ${res.fastest.name}: ${res.fastest.latency_ms} ms`, "success");
      }
    } finally {
      btn.disabled = false;
      btn.textContent = "Hızlarını karşılaştır";
    }
  });

  $("#btn-flush-dns").addEventListener("click", async () => {
    if (!api()) return;
    const res = await api().flush_dns();
    if (res && res.message) showToast(res.message, res.ok ? "success" : "error");
  });

  $("#custom-dns-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!api()) return;
    const p1 = $("#custom-dns-1").value.trim();
    const p2 = $("#custom-dns-2").value.trim();
    const res = await api().apply_custom_dns(p1, p2);
    if (res && res.message) showToast(res.message, res.ok ? "success" : "warn");
    if (res && res.dns) renderDnsView(res.dns);
  });

  $("#btn-run-ping").addEventListener("click", async () => {
    if (!api()) return;
    const btn = $("#btn-run-ping");
    btn.disabled = true;
    btn.textContent = "Ölçülüyor…";
    try {
      const res = await api().run_ping_suite();
      $("#ping-results").innerHTML = (res.results || [])
        .map((r) => `
          <div class="ping-tile">
            <span>${escapeHtml(r.name)}</span>
            <strong class="num ${r.ok ? "good" : "bad"}">
              ${r.ok ? `${r.ms} ms` : "Ulaşılamadı"}
            </strong>
          </div>
        `)
        .join("");
    } finally {
      btn.disabled = false;
      btn.textContent = "Test et";
    }
  });

  // ── ACCOUNTS ────────────────────────────────────────────────────────────
  function renderAccounts(accounts) {
    $("#nav-account-count").textContent = String(accounts.length);
    $("#nav-account-count").classList.toggle("hidden", !accounts.length);
    $("#btn-simple-edit-acc").classList.toggle("hidden", !accounts.length);
    const active = accounts.find((a) => a.is_active);
    $("#topbar-account-name").textContent = active ? active.label : "Hesap yok";

    // Sync Simple Mode account selector
    const sel = $("#simple-account-select");
    if (sel) {
      if (!accounts.length) {
        setHtml(sel, `<option value="">Henüz hesap yok</option>`);
      } else {
        setHtml(sel, accounts
          .map((a) => `<option value="${a.id}" ${a.is_active ? "selected" : ""}>${escapeHtml(a.label)} (${escapeHtml(a.tc_masked)})</option>`)
          .join(""));
        if (active && sel.value !== active.id) sel.value = active.id;
      }
    }

    const grid = $("#accounts-grid");
    if (!accounts.length) {
      setHtml(grid, `<div class="empty-box wide"><strong>Henüz hesap yok</strong><br />Başlamak için <strong>Hesap ekle</strong> düğmesine basın.</div>`);
      return;
    }

    const changed = setHtml(grid, accounts
      .map((acc) => {
        const hasQ = acc.last_remaining_mb !== null && acc.last_total_mb;
        const pct = hasQ ? Math.max(0, Math.min(100, (acc.last_remaining_mb / acc.last_total_mb) * 100)) : 0;
        const quotaLine = hasQ
          ? `${fmtGB(acc.last_remaining_mb)} kaldı, toplam ${fmtGB(acc.last_total_mb)}`
          : "Kota, bu hesapla bağlandığınızda görünür";
        return `
          <article class="account-card ${acc.is_active ? "active" : ""}">
            <div class="acc-head">
              <div>
                <div class="acc-name">${escapeHtml(acc.label)}</div>
                <div class="muted num">${escapeHtml(acc.tc_masked)}</div>
              </div>
              ${acc.is_active ? '<span class="badge olive">Kullanılan</span>' : ""}
            </div>
            ${acc.last_owner_name ? `<div class="muted">${escapeHtml(acc.last_owner_name)}</div>` : ""}
            <div class="num">${quotaLine}</div>
            <div class="meter-track" aria-hidden="true"><div class="meter-fill" style="width:${pct.toFixed(1)}%"></div></div>
            <div class="acc-actions">
              <button type="button" class="primary-btn" data-switch-acc="${acc.id}">
                ${acc.is_active ? "Bağlan" : "Bu hesaba geç"}
              </button>
              <button type="button" class="secondary-btn" data-edit-acc="${acc.id}" data-label="${escapeHtml(acc.label)}">Düzenle</button>
              <button type="button" class="danger-ghost-btn" data-del-acc="${acc.id}">Sil</button>
            </div>
          </article>
        `;
      })
      .join(""));
    if (!changed) return;

    grid.querySelectorAll("[data-switch-acc]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        showToast("Bu hesapla bağlanılıyor…", "info");
        reportConnect(await api().switch_account(btn.dataset.switchAcc, true));
      });
    });
    grid.querySelectorAll("[data-edit-acc]").forEach((btn) => {
      btn.addEventListener("click", () => openAccountModal({ id: btn.dataset.editAcc, label: btn.dataset.label }));
    });
    grid.querySelectorAll("[data-del-acc]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const res = await api().delete_account(btn.dataset.delAcc);
        if (res && res.ok) showToast("Hesap silindi.", "info");
      });
    });
  }

  // ── Main card: what ui/status.js decided, in both modes ─────────────────
  const ACTIONS = {
    connect: () => connectNow(),
    takeover: () => handleTakeover(),
    refresh: () => refreshQuota(),
    addAccount: () => openAccountModal(null),
    editAccount: () => editActiveAccount(),
    openPortal: () => api() && api().open_portal_browser(),
    disableDns: () => runSeeQuotaDisableDns(),
  };
  const TONE_ICONS = { ok: "✓", warn: "!", off: "×", info: "i", busy: "…" };
  const PILL_CLASS = { ok: "connected", warn: "warn", busy: "warn", off: "offline", info: "" };
  let card = null;

  function renderCard(st) {
    if (window.pulseStatus.isOver(st) || (st.wifi?.ssid || "") !== failureSsid) lastFailure = "";
    card = window.pulseStatus.describe(st, lastFailure);
    const pill = $("#global-status-pill");
    pill.textContent = card.pill;
    pill.className = `status-pill ${PILL_CLASS[card.tone]}`;
    for (const prefix of ["hero", "simple"]) {
      const connect = $(`#btn-${prefix}-connect`);
      const alt = $(`#btn-${prefix}-alt`);
      $(`#${prefix}-status`).dataset.tone = card.tone;
      $(`#${prefix}-icon`).textContent = TONE_ICONS[card.tone];
      for (const [id, text] of [[`#${prefix}-title`, card.title], [`#${prefix}-sub`, card.text]]) {
        if ($(id).textContent !== text) $(id).textContent = text; // read out only when it changed
      }
      $(`#${prefix}-btn-label`).textContent = card.button;
      connect.disabled = !card.action;
      connect.classList.toggle("quiet", card.tone === "ok");
      $(`#${prefix}-spinner`).classList.toggle("hidden", card.tone !== "busy");
      $(`#btn-${prefix}-disconnect`).classList.toggle("hidden", !card.logout);
      alt.classList.toggle("hidden", !card.alt);
      alt.textContent = card.alt || "";
      $(`#${prefix}-dns-callout`).classList.toggle("hidden", !st.dns_blocks_quota || Boolean(card.dns) || Boolean(st.busy));
    }
  }

  // ── Banner: the most important of three messages ───────────────────────
  function renderBanner(st) {
    const legacy = (st.accounts || []).length ? [] : st.legacy_configs || [];
    let title = "", text = "";
    if (st.other_app_running) {
      title = "Diğer GSB Pulse uygulaması da açık";
      text = "İkisi aynı oturum için yarışır, bu yüzden burada otomatik bağlanma bekliyor. Birini kullanın: diğerinin saatin yanındaki simgesine sağ tıklayıp uygulamadan çıkın.";
    } else if (st.notice) {
      title = "Bu bilgisayarda eski bir GSB Pulse bulundu";
      text = st.notice;
    } else if (legacy.length) {
      title = "Bu bilgisayarda eski bir GSB hesabı bulundu";
      text = `${legacy.map((x) => x.tc_masked).join(", ")} numaralı hesabı tek tıkla buraya alabilirsiniz.`;
    }
    $("#message-banner").classList.toggle("hidden", !title);
    $("#message-title").textContent = title;
    $("#message-text").textContent = text;
    $("#btn-dismiss-notice").classList.toggle("hidden", st.other_app_running || !st.notice);
    $("#btn-import-legacy-banner").classList.toggle("hidden", st.other_app_running || Boolean(st.notice) || !legacy.length);
  }
  $("#btn-dismiss-notice").addEventListener("click", () => api() && api().dismiss_notice());

  // ── MAIN STATE RENDERER ─────────────────────────────────────────────────
  function renderState(st) {
    if (!st) return;
    currentState = st;
    const settings = st.settings || {};

    applyTheme(settings.theme || "komuta");
    applyUiMode(settings.ui_mode || "simple");

    renderBanner(st);

    // Automatic connection
    const apOn = Boolean(settings.auto_pilot);
    $("#quick-autopilot-toggle").checked = apOn;
    $("#simple-autopilot-toggle").checked = apOn;
    const watching = apOn && st.autopilot?.alive !== false; // never claims to watch with a dead loop
    $("#sidebar-autopilot").classList.toggle("off", !watching);
    $("#sidebar-autopilot-text").textContent = !apOn ? "Kapalı" : !watching ? "Şu an çalışmıyor" : st.autopilot?.reason ? "Açık, bekliyor" : "Açık";

    // Policy sync across Simple, Toolbar & Settings
    const pol = settings.other_device_policy || "ask";
    $$("[data-policy]").forEach((b) => mark(b, b.dataset.policy === pol));
    const radio = document.querySelector(`input[name="policy"][value="${pol}"]`);
    if (radio) radio.checked = true;

    // Settings controls sync
    $$("[data-setting]").forEach((el) => { el.checked = Boolean(settings[el.dataset.setting]); });
    $("#setting-tls-fallback").checked = Boolean(settings.tls_chain_fallback);

    $$("[data-setting-num]").forEach((el) => {
      if (document.activeElement !== el) el.value = settings[el.dataset.settingNum] ?? "";
    });
    $$("[data-setting-float]").forEach((el) => {
      if (document.activeElement !== el) el.value = settings[el.dataset.settingFloat] ?? "";
    });
    $$("[data-setting-text]").forEach((el) => {
      if (document.activeElement !== el) el.value = settings[el.dataset.settingText] ?? "";
    });

    // Auto-logout timer state
    autoLogoutAt = st.auto_logout_at || null;
    $("#btn-cancel-timer").classList.toggle("hidden", !autoLogoutAt);

    // Status & Hero (Advanced + Simple)
    const portal = st.portal || {};
    const inet = st.internet || {};
    isAuthenticated = Boolean(portal.authenticated);
    sessionTimerBase = portal.live_session_seconds || 0;
    sessionTimerSyncedAt = Date.now();

    renderCard(st);
    renderHints(card.known ? [] : st.portal_hints || []);

    $("#meta-owner").textContent = portal.owner_name || "—";
    $("#meta-session-time").textContent = isAuthenticated ? fmtDuration(sessionTimerBase) : "—";
    $("#meta-login-time").textContent = portal.login_time || "—";
    $("#meta-latency").textContent = inet.latency_ms != null ? `${inet.latency_ms} ms` : "—";
    updateLogoutCountdown();

    // Quotas (Advanced + Simple) with Cached Quota Fallback when portal is temporarily unreachable
    const activeAcc = (st.accounts || []).find((a) => a.is_active);
    let primaryPkg = portal.primary;
    if (!primaryPkg && activeAcc && activeAcc.last_remaining_mb != null && activeAcc.last_total_mb) {
      const rem = activeAcc.last_remaining_mb;
      const tot = activeAcc.last_total_mb;
      primaryPkg = {
        package_type: "Genel kota",
        total_mb: tot,
        remaining_mb: rem,
        used_mb: Math.max(0, tot - rem),
        percent_remaining: tot > 0 ? (rem / tot) * 100 : 0,
        cached_note: `Son bilinen değer, ${fmtTimeAgo(activeAcc.last_sync).toLocaleLowerCase("tr")}`,
      };
    }

    renderRing("primary", primaryPkg, "Genel kota");
    renderRing("social", portal.social, "Sosyal medya kotası");
    $("#quota-last-sync").textContent = portal.authenticated
      ? fmtTimeAgo(portal.fetched_at)
      : (activeAcc?.last_sync ? fmtTimeAgo(activeAcc.last_sync) : "—");

    const insights = st.quota_insights || {};
    $("#quota-today-used").textContent = insights.today_used_mb != null ? fmtGB(insights.today_used_mb) : "—";
    const low = insights.low_warning && primaryPkg;
    for (const box of [$("#low-quota-note"), $("#simple-low-note")]) {
      box.classList.toggle("hidden", !low);
      box.textContent = low ? `Kotanız azaldı, ${fmtNum(insights.low_threshold_gb, 1).replace(",0", "")} GB sınırının altında.` : "";
    }

    // Simple quota bar
    const p = primaryPkg;
    const bar = $("#simple-quota-bar");
    $("#simple-quota-text").textContent = p ? `${fmtGB(p.remaining_mb)} kaldı` : "Kota bilgisi henüz yok";
    $("#simple-quota-share").textContent = p ? `Toplam ${fmtGB(p.total_mb)}, %${p.percent_remaining.toFixed(0)} kaldı` : "";
    bar.style.width = p ? `${Math.max(0, Math.min(100, p.percent_remaining)).toFixed(1)}%` : "0%";
    bar.classList.toggle("low", Boolean(p) && p.percent_remaining <= 15);
    bar.classList.toggle("warn", Boolean(p) && p.percent_remaining > 15 && p.percent_remaining <= 35);
    const daysLeft = p && !p.cached_note && fmtDaysLeft(p);
    $("#simple-quota-days").textContent = !p ? "Bağlandığınızda burada görünür."
      : p.cached_note || (daysLeft ? `Dönemin bitmesine ${daysLeft}` : "");
    $("#simple-quota-daily").textContent = p?.daily_budget_mb ? `Günde yaklaşık ${fmtAbout(p.daily_budget_mb)}` : "";

    // Wi-Fi card
    const wifi = st.wifi || {};
    if (wifi.state === "location_denied") {
      $("#wifi-ssid").textContent = "Wi-Fi adı okunamıyor";
      $("#wifi-details").textContent = "Windows konum izni kapalı. Ayarlar > Gizlilik ve güvenlik > Konum bölümünden açın.";
    } else if (wifi.connected && wifi.ssid) {
      $("#wifi-ssid").textContent = `Wi-Fi: ${wifi.ssid}`;
      $("#wifi-details").textContent = `Sinyal %${wifi.signal || 0}, ${wifi.band || "Wi-Fi"}, ${Math.round(wifi.rx_mbps || 0)} Mbps`;
    } else {
      $("#wifi-ssid").textContent = "Wi-Fi bağlı değil";
      $("#wifi-details").textContent = "“Modem seç” düğmesiyle yakındaki bir modeme bağlanabilirsiniz";
    }

    // WARP, in both modes
    const warp = st.warp || {};
    const warpText = !warp.installed ? "Kurulu değil" : (WARP_STATES[warp.state] || (warp.connected ? "Açık" : "Kapalı"));
    $("#warp-badge").textContent = warpText;
    $("#simple-warp-status").textContent = warpText;
    for (const btn of [$("#btn-toggle-warp"), $("#btn-simple-warp")]) {
      btn.classList.toggle("hidden", !warp.installed);
      btn.disabled = !warp.installed;
      btn.textContent = warp.connected ? "Kapat" : "Aç";
    }

    renderBandwidth(st.bandwidth);
    renderAccounts(st.accounts || []);
    if (st.dns) renderDnsView(st.dns);
    if (st.pending_kick) openKickModal(st.pending_kick);
    tour.sync(st);
  }

  const WARP_STATES = { connected: "Açık", connecting: "Açılıyor…", disconnected: "Kapalı", unknown: "Durumu okunamadı" };

  function updateLogoutCountdown() {
    const left = autoLogoutAt && Math.max(0, Math.floor(autoLogoutAt - Date.now() / 1000));
    $("#logout-countdown").textContent = autoLogoutAt ? `Oturum ${fmtDuration(left)} sonra kapanacak` : "Zamanlayıcı kapalı";
  }

  setInterval(() => {
    if (isAuthenticated && currentState && !currentState.busy) {
      const elapsed = Math.floor((Date.now() - sessionTimerSyncedAt) / 1000);
      $("#meta-session-time").textContent = fmtDuration(sessionTimerBase + elapsed);
      if (currentState.portal?.fetched_at) {
        $("#quota-last-sync").textContent = fmtTimeAgo(currentState.portal.fetched_at);
      }
    }
    if (autoLogoutAt && currentState) {
      updateLogoutCountdown();
    }
  }, 1000);

  // ── Logs ────────────────────────────────────────────────────────────────
  const LOG_LEVELS = { info: "Bilgi", success: "Tamam", warn: "Uyarı", error: "Hata" };
  function appendLogRow(entry) {
    const box = $("#log-console");
    if (!box) return;
    const row = document.createElement("div");
    row.className = "log-row";
    row.innerHTML = `<span class="log-ts">${escapeHtml(entry.ts)}</span><span class="log-lvl ${escapeHtml(entry.level)}">${escapeHtml(LOG_LEVELS[entry.level] || entry.level)}</span><span class="log-msg">${escapeHtml(entry.message)}</span>`;
    box.appendChild(row);
    if (box.childElementCount > 300) box.firstElementChild.remove();
    box.scrollTop = box.scrollHeight;
  }
  async function loadLogs() {
    if (!api()) return;
    const logs = await api().get_logs();
    $("#log-console").innerHTML = "";
    (logs || []).forEach(appendLogRow);
  }

  // ── Kick Modal ──────────────────────────────────────────────────────────
  const kickDialog = $("#kick-dialog");
  function openKickModal(info) {
    $("#kick-device-summary").textContent = (info && info.device_summary) || "Bilgi verilmedi";
    if (kickDialog.open) return;
    $("#kick-remember-auto").checked = false;
    tour.giveWay();
    kickDialog.showModal();
  }
  async function keepOtherDevice() {
    if (!api()) return;
    await api().resolve_kick(false, false);
    setFailure("other_device_connected"); // the card keeps offering the switch
    showToast("Diğer cihaz bağlı kaldı.", "info");
  }
  $("#btn-kick-cancel").addEventListener("click", () => {
    kickDialog.close("cancel");
    return keepOtherDevice();
  });
  $("#btn-kick-confirm").addEventListener("click", async () => {
    const remember = $("#kick-remember-auto").checked;
    kickDialog.close("confirm");
    if (api()) {
      showToast("Bu bilgisayara geçiliyor…", "info");
      setFailure("");
      reportConnect(await api().resolve_kick(true, remember));
    }
  });
  kickDialog.addEventListener("cancel", keepOtherDevice);

  // ── Account Modal ───────────────────────────────────────────────────────
  const accDialog = $("#account-dialog");
  const accForm = $("#account-form");
  function openAccountModal(editData = null) {
    accForm.reset();
    $("#acc-pw").type = "password";
    $("#btn-pw-toggle").textContent = "Göster";
    if (editData) {
      $("#acc-dialog-title").textContent = "Hesap bilgilerini düzenle";
      $("#acc-edit-id").value = editData.id;
      $("#acc-label").value = editData.label || "";
      $("#acc-tc").required = false;
      $("#acc-pw").required = false;
      $("#acc-tc").placeholder = "Değişmeyecekse boş bırakın";
      $("#acc-pw").placeholder = "Değişmeyecekse boş bırakın";
    } else {
      $("#acc-dialog-title").textContent = "GSB hesabınızı ekleyin";
      $("#acc-edit-id").value = "";
      $("#acc-tc").required = true;
      $("#acc-pw").required = true;
      $("#acc-tc").placeholder = "11 rakam";
      $("#acc-pw").placeholder = "";
    }
    tour.giveWay();
    accDialog.showModal();
    $(editData ? "#acc-pw" : "#acc-tc").focus();
  }
  function editActiveAccount() {
    const active = currentState?.accounts?.find((a) => a.is_active) || currentState?.accounts?.[0];
    openAccountModal(active ? { id: active.id, label: active.label } : null);
  }
  $("#btn-simple-edit-acc").addEventListener("click", editActiveAccount);
  $("#btn-add-account").addEventListener("click", () => openAccountModal(null));
  $("#btn-simple-add-acc").addEventListener("click", () => openAccountModal(null));
  $("#btn-acc-cancel").addEventListener("click", () => accDialog.close());
  $("#btn-pw-toggle").addEventListener("click", () => {
    const inp = $("#acc-pw");
    const show = inp.type === "password";
    inp.type = show ? "text" : "password";
    $("#btn-pw-toggle").textContent = show ? "Gizle" : "Göster";
  });
  accForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!accForm.checkValidity()) { // the inline error says it; no native bubble
      accForm.querySelector("input:invalid").focus();
      return;
    }
    const editId = $("#acc-edit-id").value;
    const res = editId
      ? await api().update_account(editId, $("#acc-label").value.trim(), $("#acc-tc").value.trim(), $("#acc-pw").value)
      : await api().add_account($("#acc-label").value.trim(), $("#acc-tc").value.trim(), $("#acc-pw").value, true);
    if (res && res.ok) {
      accDialog.close();
      setFailure("");
      showToast(editId ? "Değişiklikler kaydedildi." : "Hesap kaydedildi. Artık Bağlan'a basabilirsiniz.", "success");
    } else {
      showToast((res && res.message) || "Hesap kaydedilemedi.", "error");
    }
  });

  // ── Core Actions ────────────────────────────────────────────────────────
  function setFailure(status) {
    lastFailure = status;
    failureSsid = currentState?.wifi?.ssid || "";
    if (currentState) renderCard(currentState);
  }
  /* The card explains a failure in full; the toast repeats its first line for the other views. */
  function reportConnect(res) {
    if (!res) return;
    if (res.ok) {
      showToast(res.online === false ? res.message : "İnternete bağlandınız.", res.online === false ? "warn" : "success");
    } else if (["needs_kick_confirmation", "cancelled", "busy"].includes(res.status) || !res.status) {
      if (res.status !== "needs_kick_confirmation" && res.message) showToast(res.message, "warn");
    } else {
      if (res.status !== "no_account") setFailure(res.status);
      const title = window.pulseStatus.failureTitle(res.status);
      showToast((res.status !== "error" && title) || res.message || title, ["other_device_connected", "survey_required"].includes(res.status) ? "warn" : "error");
    }
  }
  async function refreshQuota() {
    if (!api()) return;
    lastFailure = ""; // a manual check starts over
    const snap = await api().refresh_now();
    renderState(snap);
    const fresh = snap?.portal?.authenticated;
    if (!fresh && snap?.autopilot?.reason === "survey_required") {
      showToast(window.pulseStatus.failureTitle("survey_required"), "warn");
      return;
    }
    showToast(fresh ? "Kota güncellendi." : "Giriş sayfası yanıt vermedi, kota güncellenemedi.", fresh ? "success" : "info");
  }
  async function connectNow() {
    if (!api()) return;
    lastFailure = "";
    reportConnect(await api().connect(null));
  }
  async function handleTakeover() {
    if (!api()) return;
    lastFailure = "";
    reportConnect(await api().takeover());
  }
  async function handleDisconnect() {
    if (!api()) return;
    const res = await api().disconnect();
    if (res) showToast(res.ok ? "Oturum kapatıldı." : res.message, res.ok ? "info" : "error");
  }
  async function handleWarpToggle() {
    if (!api()) return;
    const res = await api().toggle_warp();
    if (res && res.message) showToast(res.message, res.ok ? "success" : "error");
  }

  for (const prefix of ["hero", "simple"]) {
    $(`#btn-${prefix}-connect`).addEventListener("click", () => ACTIONS[card?.action]?.());
    $(`#btn-${prefix}-alt`).addEventListener("click", connectNow);
  }
  $("#btn-simple-more").addEventListener("click", (e) => {
    const open = $("#simple-more").classList.toggle("hidden") === false;
    e.currentTarget.setAttribute("aria-expanded", String(open));
    if (open) $("#simple-more").scrollIntoView({ block: "nearest" });
  });
  $("#btn-hero-disconnect").addEventListener("click", handleDisconnect);
  $("#btn-simple-disconnect").addEventListener("click", handleDisconnect);
  $("#btn-toggle-warp").addEventListener("click", handleWarpToggle);
  $("#btn-simple-warp").addEventListener("click", handleWarpToggle);

  $("#simple-account-select").addEventListener("change", async (e) => {
    if (api() && e.target.value) {
      const res = await api().switch_account(e.target.value, false);
      if (res && res.ok) {
        setFailure("");
        showToast("Bu hesap seçildi. Bağlanmak için Bağlan'a basın.", "info");
      } else {
        renderState(currentState);
        showToast((res && res.message) || "Hesap değiştirilemedi.", "error");
      }
    }
  });

  $("#btn-refresh").addEventListener("click", async () => {
    if (!api()) return;
    const btn = $("#btn-refresh");
    btn.classList.add("spinning");
    lastFailure = "";
    try {
      const snap = await api().refresh_now();
      renderState(snap);
      showToast("Durum yenilendi.", "info");
    } finally {
      btn.classList.remove("spinning");
    }
  });

  $("#btn-open-portal").addEventListener("click", () => api() && api().open_portal_browser());
  $("#btn-speed-test").addEventListener("click", async () => {
    if (!api()) return;
    const btn = $("#btn-speed-test");
    const strip = $("#speedtest-strip");
    btn.disabled = true;
    btn.textContent = "Ölçülüyor…";
    strip.classList.remove("hidden");
    $("#st-dl").textContent = "…";
    $("#st-ul").textContent = "…";
    $("#st-ping").textContent = "…";
    try {
      const res = await api().run_speed_test();
      if (res && res.ok) {
        $("#st-dl").textContent = `${res.download_mbps} Mbps`;
        $("#st-ul").textContent = `${res.upload_mbps} Mbps`;
        $("#st-ping").textContent = res.ping_ms != null ? `${res.ping_ms} ms` : "—";
        showToast(res.message, "success");
      } else {
        $("#st-dl").textContent = "Ölçülemedi";
        $("#st-ul").textContent = "—";
        $("#st-ping").textContent = "—";
        showToast((res && res.message) || "Hız ölçülemedi.", "warn");
      }
    } finally {
      btn.disabled = false;
      btn.textContent = "Hızı ölç";
    }
  });
  $("#btn-clear-logs").addEventListener("click", async () => {
    if (api()) { await api().clear_logs(); $("#log-console").innerHTML = ""; }
  });
  $$("[data-log-file]").forEach((b) => b.addEventListener("click", () => api() && api().show_log_file()));

  async function doImportLegacy() {
    if (!api()) return;
    const res = await api().import_legacy();
    if (!res?.ok) return showToast("Bu bilgisayarda eski hesap dosyası bulunamadı.", "warn");
    const left = (res.accounts || []).map((a) => a.source_path).filter(Boolean).join(", ");
    const note = left ? ` Şifrenizi açıkça gösteren eski dosya silinmedi, onu kendiniz silin: ${left}` : "";
    showToast(`${res.count} hesap alındı.${note}`, "warn", 20000);
  }
  $("#btn-import-legacy").addEventListener("click", doImportLegacy);
  $("#btn-import-legacy-banner").addEventListener("click", doImportLegacy);

  // Auto-Logout Timer buttons
  $$("[data-timer]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!api()) return;
      const mins = parseInt(btn.dataset.timer, 10);
      const res = await api().set_auto_logout(mins);
      if (res && res.message) showToast(res.message, "info");
    });
  });
  $("#btn-cancel-timer").addEventListener("click", async () => {
    if (!api()) return;
    const res = await api().cancel_auto_logout();
    if (res && res.message) showToast(res.message, "info");
  });

  // Policy & Settings wiring
  async function setPolicy(policy) {
    if (!api()) return;
    await api().update_settings({ other_device_policy: policy });
    const names = { ask: "Bana sor", auto: "Sormadan geç", never: "Dokunma" };
    showToast(`Başka cihaz bağlıysa: ${names[policy] || policy}`, "info");
  }
  $$("[data-policy]").forEach((b) => b.addEventListener("click", () => setPolicy(b.dataset.policy)));
  $$('input[name="policy"]').forEach((r) => r.addEventListener("change", () => setPolicy(r.value)));

  for (const el of [$("#quick-autopilot-toggle"), $("#simple-autopilot-toggle")]) {
    el.addEventListener("change", async (e) => {
      if (api()) await api().update_settings({ auto_pilot: e.target.checked });
    });
  }
  $$("[data-setting]").forEach((el) => {
    el.addEventListener("change", async () => {
      if (api()) await api().update_settings({ [el.dataset.setting]: el.checked });
    });
  });
  $$("[data-setting-num]").forEach((el) => {
    el.addEventListener("change", async () => {
      const val = parseInt(el.value, 10);
      if (api() && !isNaN(val)) await api().update_settings({ [el.dataset.settingNum]: val });
    });
  });
  $$("[data-setting-float]").forEach((el) => {
    el.addEventListener("change", async () => {
      const val = parseFloat(el.value);
      if (api() && !isNaN(val)) await api().update_settings({ [el.dataset.settingFloat]: val });
    });
  });
  $$("[data-setting-text]").forEach((el) => {
    el.addEventListener("change", async () => {
      if (api() && el.value.trim()) await api().update_settings({ [el.dataset.settingText]: el.value.trim() });
    });
  });

  // Verified bundled-chain fallback; certificate checks are never turned off
  $("#setting-tls-fallback").addEventListener("change", async (e) => {
    if (!api()) return;
    const on = e.target.checked;
    await api().update_settings({ tls_chain_fallback: on });
    showToast(
      on
        ? "Yedek sertifika açık."
        : "Yedek sertifika kapalı. Yalnızca Windows'un sertifikaları kullanılır.",
      "success",
    );
  });

  // Update check and install: each only on its click
  const btnCheckUpdates = $("#btn-check-updates");
  if (btnCheckUpdates) {
    btnCheckUpdates.addEventListener("click", async () => {
      if (!api()) return;
      btnCheckUpdates.disabled = true;
      try {
        const res = await api().check_updates();
        const statusEl = $("#update-status-text");
        if (statusEl && res && res.message) statusEl.textContent = res.message;
        if (res && res.message) showToast(res.message, res.ok ? "info" : "warn");
        for (const id of ["#btn-install-update", "#btn-open-release"]) {
          $(id).classList.toggle("hidden", !(res && res.has_update));
        }
      } finally {
        btnCheckUpdates.disabled = false;
      }
    });
  }

  $("#btn-install-update").addEventListener("click", async (e) => {
    if (!api()) return;
    const button = e.currentTarget;
    button.disabled = true;
    $("#update-status-text").textContent = "İndiriliyor…";
    const res = await api().install_update();
    button.disabled = Boolean(res && res.ok);
    if (res && res.message) {
      $("#update-status-text").textContent = res.message;
      showToast(res.message, res.ok ? "info" : "warn");
    }
  });

  $("#btn-open-release").addEventListener("click", () => api() && api().open_release_page());

  // Feedback page and technical summary
  const btnOpenFeedback = $("#btn-open-feedback");
  if (btnOpenFeedback) {
    btnOpenFeedback.addEventListener("click", () => {
      if (api() && api().open_feedback_page) api().open_feedback_page();
    });
  }
  const btnCopyDiag = $("#btn-copy-diag");
  if (btnCopyDiag) {
    btnCopyDiag.addEventListener("click", async () => {
      if (!api() || !api().get_sanitized_diagnostics) return;
      try {
        const text = await api().get_sanitized_diagnostics();
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(text);
        }
        showToast("Teknik özet kopyalandı. Bir mesaja yapıştırabilirsiniz.", "success");
      } catch (_) {
        showToast("Özet kopyalanamadı.", "warn");
      }
    });
  }

  // ── Tutorial ────────────────────────────────────────────────────────────
  const tour = window.createTour({
    showOverview: () => {
      switchView("dashboard");
      $("#simple-workspace").scrollTo(0, 0);
      $("#view-dashboard").scrollTo(0, 0);
    },
    openAccount: () => openAccountModal(null),
    saveDone: () => api() && api().update_settings({ tutorial_done: true }).catch(() => {}),
  });
  $$("[data-tour]").forEach((b) => b.addEventListener("click", () => tour.start()));
  for (const dialog of [kickDialog, accDialog]) dialog.addEventListener("close", () => tour.sync());

  // ── Backend Event Receiver ──────────────────────────────────────────────
  window.__pulseEvent = (type, payload) => {
    if (type === "state") renderState(payload);
    else if (type === "bandwidth") renderBandwidth(payload);
    else if (type === "log") appendLogRow(payload);
    else if (type === "kick_prompt") openKickModal(payload);
  };

  async function bootstrap() {
    if (!api()) return;
    const snap = await api().get_state();
    renderState(snap);
    await loadLogs();
  }

  window.addEventListener("pywebviewready", bootstrap);
  if (api()) bootstrap();
})();
