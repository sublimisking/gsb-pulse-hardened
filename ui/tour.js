/* The tutorial: a card beside the real control it talks about. It never presses anything by itself.
 *
 * It is a modal <dialog>, so the page behind it is inert and Esc and the focus trap are native.
 * It closes while another dialog is open and comes back at the same step afterwards. */
(() => {
  const $ = (sel) => document.querySelector(sel);

  const isShown = (sel) => $(sel)?.checkVisibility();
  const STEPS = [
    {
      target: { simple: "#simple-account-card", advanced: ".nav-btn[data-view='accounts']" },
      say: ({ hasAccount }) => (hasAccount
        ? { title: "Hesabınız kayıtlı", text: "Uygulama yurt Wi-Fi'sine bu hesapla girer. Şifreniz değişirse buradan düzeltin." }
        : {
          title: "Önce hesabınızı ekleyin",
          text: "Kimlik numaranızı ve yurt Wi-Fi şifrenizi bir kere yazın. Bilgiler yalnızca bu bilgisayarda, şifrelenmiş olarak durur.",
          addAccount: true,
        }),
    },
    {
      target: { simple: "#btn-simple-connect", advanced: "#btn-hero-connect" },
      say: ({ hasAccount }) => ({
        title: "Bağlanmak için bu düğme",
        text: `${hasAccount ? "İnternetiniz yokken" : "Hesabınızı ekledikten sonra"} burada Bağlan yazar. Basın, girişi uygulama sizin yerinize yapar.`,
      }),
    },
    {
      target: { simple: "#simple-quota-box", advanced: "#primary-quota-card" },
      say: () => ({
        title: "Kalan kotanız",
        text: "Ne kadar internetiniz kaldığını ve dönem bitene kadar günde yaklaşık ne kadar kullanabileceğinizi gösterir.",
      }),
    },
    {
      target: { simple: "#simple-status", advanced: "#hero-status" },
      say: ({ policy }) => ({
        title: "Telefondan bilgisayara geçmek",
        text: "Aynı anda tek cihaz internete girebilir.",
        list: [
          `Bilgisayara geçmek için burada Bağlan'a basın. ${policy === "auto"
            ? "Telefonunuzun interneti kesilir, bilgisayar bağlanır."
            : policy === "never"
              ? 'Telefonunuz bağlıysa ona dokunulmaz. Geçmek isterseniz ekranda çıkan "Bu bilgisayara geç" düğmesine basın.'
              : 'Telefonunuz bağlıysa size sorulur, "Bu bilgisayara geç" düğmesini seçin.'}`,
          "Telefona dönmek için burada oturumu kapatın, sonra telefonunuzdan girin.",
        ],
      }),
    },
    {
      target: { simple: "#btn-simple-disconnect", advanced: "#btn-hero-disconnect" },
      fallback: { simple: "#simple-status", advanced: "#hero-status" },
      say: ({ onTarget }) => ({
        title: "Oturumu kapatmak",
        text: `${onTarget ? "İşiniz bitince bu düğmeye basın." : "Bağlıyken burada Oturumu kapat düğmesi çıkar."} `
          + "Siz Bağlan'a basana kadar bağlanmaz. Ama Wi-Fi'ye yeniden katılırsanız ya da uygulama veya bilgisayar yeniden açılırsa kendiliğinden bağlanabilir.",
      }),
    },
    {
      target: { simple: "#simple-help .btn-row", advanced: ".nav-btn[data-view='logs']" },
      say: ({ mode }) => ({
        title: "Bağlanamazsanız",
        text: "Ne olduğu ve ne yapmanız gerektiği ekranın üstünde yazar.",
        list: [
          "Giriş sayfası yoğunsa bekleyin, uygulama yeniden dener.",
          "Şifre kabul edilmezse çıkan düğmeye basıp şifrenizi yeniden yazın.",
          `Düzelmezse ${mode === "simple" ? "buradan" : "Kayıtlar bölümünden"} kayıt dosyasını açıp size yardım eden kişiye gönderin. İçinde şifreniz yoktur.`,
        ],
      }),
    },
  ];

  /* `showOverview` shows the start view, `openAccount` the account dialog, `saveDone` stores tutorial_done. */
  window.createTour = ({ showOverview, openAccount, saveDone }) => {
    const dialog = $("#tour-dialog");
    const card = $("#tour-card");
    const ring = $("#tour-ring");
    let step = null; // null: not running
    let state = null;
    let seen = false;
    let addingAccount = false;
    let shown = false; // still true with the dialog closed: the browser closed it, not we

    const mode = () => document.documentElement.dataset.mode;
    const otherDialog = () => document.querySelector("dialog[open]:not(#tour-dialog)");
    const hasAccount = () => Boolean(state?.accounts?.length);

    function currentTarget() {
      const { target, fallback } = STEPS[step];
      const onTarget = Boolean(isShown(target[mode()]));
      return { onTarget, element: $(onTarget || !fallback ? target[mode()] : fallback[mode()]) };
    }

    function markSeen() {
      if (seen) return;
      seen = true;
      if (!state?.settings?.tutorial_done) saveDone();
    }

    function end() {
      markSeen();
      step = null;
      hide();
    }

    function hide() {
      shown = false;
      dialog.close();
    }

    function setText(el, text) {
      if (el.textContent !== text) el.textContent = text; // the live region reads only real changes
    }

    function render() {
      const { onTarget } = currentTarget();
      const words = STEPS[step].say({
        hasAccount: hasAccount(), onTarget, mode: mode(), policy: state.settings?.other_device_policy,
      });
      const last = step === STEPS.length - 1;
      setText($("#tour-progress"), `Adım ${step + 1} / ${STEPS.length}`);
      setText($("#tour-title"), words.title);
      setText($("#tour-text"), words.text);
      const list = $("#tour-list");
      const items = words.list || [];
      if (Array.from(list.children, (li) => li.textContent).join("\n") !== items.join("\n")) {
        list.replaceChildren(...items.map((text) => Object.assign(document.createElement("li"), { textContent: text })));
      }
      list.classList.toggle("hidden", !items.length);
      $("#btn-tour-account").classList.toggle("hidden", !words.addAccount);
      $("#btn-tour-next").classList.toggle("primary-btn", !words.addAccount);
      $("#btn-tour-next").classList.toggle("secondary-btn", Boolean(words.addAccount));
      $("#btn-tour-back").classList.toggle("hidden", step === 0);
      $("#btn-tour-close").classList.toggle("hidden", last);
      setText($("#btn-tour-next"), last ? "Bitir" : "İleri");
      place();
    }

    function place() {
      if (step === null || !dialog.open) return;
      const gap = 14, edge = 10, pad = 6;
      const box = currentTarget().element.getBoundingClientRect();
      const left = Math.max(3, box.left - pad), top = Math.max(3, box.top - pad);
      const right = Math.min(innerWidth - 3, box.right + pad), bottom = Math.min(innerHeight - 3, box.bottom + pad);
      Object.assign(ring.style, { left: `${left}px`, top: `${top}px`, width: `${right - left}px`, height: `${bottom - top}px` });

      const w = card.offsetWidth, h = card.offsetHeight;
      const middle = (left + right - w) / 2;
      const spots = [
        { room: innerHeight - bottom - gap - edge - h, x: middle, y: bottom + gap },
        { room: top - gap - edge - h, x: middle, y: top - gap - h },
        { room: innerWidth - right - gap - edge - w, x: right + gap, y: top },
        { room: left - gap - edge - w, x: left - gap - w, y: top },
      ];
      const spot = spots.find((s) => s.room >= 0) || spots.reduce((a, b) => (b.room > a.room ? b : a));
      card.style.left = `${Math.max(edge, Math.min(spot.x, innerWidth - w - edge))}px`;
      card.style.top = `${Math.max(edge, Math.min(spot.y, innerHeight - h - edge))}px`;
    }

    /* Opens, hides or refreshes the card to match what is on the screen. */
    function sync(newState = state) {
      state = newState;
      if (!state) return;
      if (step === null && !seen && state.settings?.tutorial_done === false) step = 0;
      if (step === null) return;
      if (shown && !dialog.open) return end();
      if (otherDialog()) return hide();
      if (addingAccount) {
        addingAccount = false;
        if (hasAccount()) step = 1;
      }
      if (dialog.open) return render();
      showOverview();
      dialog.showModal();
      shown = true;
      show();
      $("#btn-tour-next").focus();
    }

    function show() {
      currentTarget().element.scrollIntoView({ block: "nearest" });
      render();
    }

    function go(to) {
      markSeen();
      if (to >= STEPS.length) return end();
      step = Math.max(0, to);
      show();
      $("#btn-tour-next").focus();
    }

    $("#btn-tour-next").addEventListener("click", () => go(step + 1));
    $("#btn-tour-back").addEventListener("click", () => go(step - 1));
    $("#btn-tour-close").addEventListener("click", end);
    $("#btn-tour-account").addEventListener("click", () => {
      markSeen();
      addingAccount = true;
      openAccount();
    });
    dialog.addEventListener("cancel", end); // Esc
    dialog.addEventListener("close", () => shown && !dialog.open && end()); // a repeated Esc closes without "cancel"
    dialog.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight" && step < STEPS.length - 1) go(step + 1);
      else if (e.key === "ArrowLeft" && step > 0) go(step - 1);
    });
    window.addEventListener("resize", () => step !== null && dialog.open && show()); // keeps the control in view

    return {
      sync,
      /* Call before another dialog opens, so that dialog gets and keeps the focus. */
      giveWay: hide,
      start: () => { step = 0; sync(); },
    };
  };
})();
