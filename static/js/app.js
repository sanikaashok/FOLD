(function () {
  const i18nData = window.KAAMSETU_I18N || {};
  let currentLang = window.KAAMSETU_LANG || localStorage.getItem("kaamsetu_lang") || "en";

  function applyLanguage(lang) {
    const dict = i18nData[lang] || i18nData.en;
    if (!dict) return;

    currentLang = lang;
    localStorage.setItem("kaamsetu_lang", lang);
    document.documentElement.lang = lang === "kn" ? "kn" : "en";

    document.querySelectorAll("[data-i18n]").forEach((el) => {
      const key = el.getAttribute("data-i18n");
      if (dict[key]) {
        el.textContent = dict[key];
      }
    });

    document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
      const key = el.getAttribute("data-i18n-placeholder");
      if (dict[key]) {
        el.setAttribute("placeholder", dict[key]);
      }
    });

    document.querySelectorAll("[data-skill-en]").forEach((el) => {
      const text = lang === "kn" ? el.getAttribute("data-skill-kn") : el.getAttribute("data-skill-en");
      if (text) el.textContent = text;
    });
  }

  function toggleLanguage() {
    const nextLang = currentLang === "en" ? "kn" : "en";
    applyLanguage(nextLang);
    fetch(`/api/lang/${nextLang}`, { method: "POST" }).catch(() => {});
  }

  document.querySelectorAll("[data-lang-switch]").forEach((btn) => {
    btn.addEventListener("click", toggleLanguage);
  });

  // Apply stored language preference on initial load
  if (localStorage.getItem("kaamsetu_lang") && localStorage.getItem("kaamsetu_lang") !== window.KAAMSETU_LANG) {
    applyLanguage(localStorage.getItem("kaamsetu_lang"));
  }

  // Mobile navigation drawer
  const navToggle = document.getElementById("mobileNavToggle");
  const mobileDrawer = document.getElementById("mobileDrawer");
  if (navToggle && mobileDrawer) {
    navToggle.addEventListener("click", () => {
      const isOpen = mobileDrawer.classList.toggle("open");
      navToggle.setAttribute("aria-expanded", String(isOpen));
    });
  }

  // How It Works tabs
  document.querySelectorAll("[data-how-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.getAttribute("data-how-tab");
      document.querySelectorAll("[data-how-tab]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      document.querySelectorAll("[data-how-panel]").forEach((panel) => {
        panel.hidden = panel.getAttribute("data-how-panel") !== target;
      });
    });
  });

  // Password show/hide toggle
  document.querySelectorAll("[data-toggle-password]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const inputId = btn.getAttribute("data-toggle-password");
      const input = document.getElementById(inputId);
      if (!input) return;
      const isHidden = input.type === "password";
      input.type = isHidden ? "text" : "password";
      btn.textContent = isHidden ? "Hide" : "Show";
    });
  });

  // Worker profile photo live preview
  const photoInput = document.getElementById("profile_photo");
  const photoPreview = document.getElementById("photoPreviewBox");
  if (photoInput && photoPreview) {
    photoInput.addEventListener("change", (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = (ev) => {
        photoPreview.innerHTML = `<img src="${ev.target.result}" alt="Profile preview">`;
      };
      reader.readAsDataURL(file);
    });
  }
})();
