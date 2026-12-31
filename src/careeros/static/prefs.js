"use strict";
// Personal interface preferences. Loaded synchronously before core.js so the first paint already uses them.
// Cached in ONE localStorage JSON ("careeros.prefs.v1"; the legacy "theme" key mirrors the resolved light/dark value) and, once
// signed in, synced to the user's account (/api/me/ui-prefs) so they follow the user across devices.
// Preferences never contain secrets and every value is validated against an allow-list or clamp on read, write, import and sync.
const Prefs = (() => {
  const KEY = "careeros.prefs.v1", LEGACY_THEME = "theme";
  const PAGE_IDS = ["home", "guide", "hunt", "inbox", "jobs", "pipeline", "mail", "outreach", "copilot", "status", "github", "linkedin", "profile", "prefs", "resumes",
    "sources", "queue", "integrations", "credentials", "cloud", "ai", "data", "sql", "users", "settings", "audit", "backups", "mysettings", "studio"];
  const ADMIN_PAGES = ["cloud", "ai", "data", "sql", "users", "settings", "audit", "backups"];
  // Pages hidden in Simple mode (UX only: routes and server-side role checks are unchanged).
  const ADVANCED_PAGES = ["mail", "outreach", "copilot", "status", "github", "linkedin", "integrations", "credentials", "queue", "cloud", "ai", "data", "sql", "audit", "backups"];
  const LOCALES = ["auto", "en-US", "en-GB", "en-CA", "en-AU", "en-IN", "de-DE", "fr-FR", "es-ES", "pt-BR", "ja-JP"];
  const CURRENCIES = ["USD", "EUR", "GBP", "INR", "CAD", "AUD", "SGD", "AED", "JPY", "CHF"];
  // Curated accents. `light` is used on the light theme, `dark` on the dark theme; "default" keeps the stylesheet colours.
  const ACCENTS = {
    default: { label: "Indigo", light: "#3e47c9", dark: "#5c64ec", builtin: true },
    blue: { label: "Blue", light: "#1d4ed8", dark: "#60a5fa" },
    teal: { label: "Teal", light: "#0f766e", dark: "#2dd4bf" },
    green: { label: "Green", light: "#15803d", dark: "#4ade80" },
    rose: { label: "Rose", light: "#be123c", dark: "#fb7185" },
    violet: { label: "Violet", light: "#6d28d9", dark: "#a78bfa" },
  };
  // Pages that can never be hidden from the sidebar, so settings stay reachable.
  const NAV_LOCKED = ["home", "mysettings", "guide"];
  const HOME_SECTIONS = ["spotlight", "checklist", "kpis", "funnel", "workbench"];
  const HOME_CARDS = ["spotlight", "checklist", "kpis", "funnel", "matches", "skills", "sync", "autopilot"];
  const JOB_CHIPS = ["strong", "remote", "new", "hide"];
  const JOB_VIEW_IDS = ["best", "new", "remote", "ready", "all"];
  const oneOf = (list) => (v) => (list.includes(v) ? v : undefined);
  const bool = (v) => (typeof v === "boolean" ? v : undefined);
  const num = (list) => (v) => { const n = Number(v); return list.includes(n) ? n : undefined; };
  const str = (max) => (v) => (typeof v === "string" ? v.replace(/[\u0000-\u001f\u007f]/g, "").trim().slice(0, max) : undefined);
  const list = (allowed, max = allowed.length) => (v) => (Array.isArray(v) ? [...new Set(v.filter((x) => allowed.includes(x)))].slice(0, max) : undefined);
  const VIEW_FILTER = {
    q: str(200), verdict: oneOf(["", "strong", "possible", "weak", "review", "excluded"]), provider: str(40), since: num([0, 24, 72, 168]),
    remote: bool, hide: bool, status: oneOf(["", "open", "stale", "closed"]), sort: oneOf(["score", "newest", "company"]), ready: bool,
  };
  // Saved job views: at most 12, each a name plus an allow-listed filter.
  function jobViews(v) {
    if (!v || typeof v !== "object" || Array.isArray(v)) return undefined;
    const out = {};
    for (const [id, view] of Object.entries(v).slice(0, 12)) {
      if (!/^v[a-z0-9]{1,20}$/.test(id) || !view || typeof view !== "object") continue;
      const name = str(40)(view.name); if (!name) continue;
      const f = {};
      for (const [k, check] of Object.entries(VIEW_FILTER)) { if (view.f && Object.prototype.hasOwnProperty.call(view.f, k)) { const c = check(view.f[k]); if (c !== undefined) f[k] = c; } }
      out[id] = { name, f };
    }
    return out;
  }
  const SCHEMA = {
    theme: oneOf(["light", "dark", "system"]),
    mode: oneOf(["simple", "advanced"]),
    density: oneOf(["comfortable", "compact"]),
    fontScale: num([90, 100, 112, 125]),
    motion: oneOf(["auto", "reduce"]),
    contrast: oneOf(["normal", "high"]),
    accent: (v) => (Object.prototype.hasOwnProperty.call(ACCENTS, v) ? v : undefined),
    sidebar: oneOf(["expanded", "collapsed"]),
    landing: (v) => (v === "" || PAGE_IDS.includes(v) ? v : undefined),
    blur: bool,
    locale: oneOf(LOCALES),
    dateFmt: oneOf(["auto", "short", "medium", "long", "iso"]),
    currency: oneOf(CURRENCIES),
    toast: num([3, 5, 8, 0]),
    shortcuts: bool,
    displayName: str(40),
    workspaceName: str(40),
    maskIdentity: bool,
    navHidden: (v) => { const l = list(PAGE_IDS)(v); return l && l.filter((x) => !NAV_LOCKED.includes(x)); },
    navOrder: list(PAGE_IDS),
    navPinned: list(PAGE_IDS, 8),
    homeOrder: list(HOME_SECTIONS),
    homeHidden: list(HOME_CARDS),
    jobsPageSize: num([10, 25, 50, 100]),
    jobsView: oneOf(JOB_VIEW_IDS),
    jobsSort: oneOf(["", "score", "newest", "company"]),
    jobsChips: list(JOB_CHIPS),
    jobViews,
  };
  const DEFAULTS = Object.freeze({
    theme: "system", mode: "advanced", density: "comfortable", fontScale: 100, motion: "auto", contrast: "normal", accent: "default", sidebar: "expanded",
    landing: "", blur: false, locale: "auto", dateFmt: "auto", currency: "USD", toast: 3, shortcuts: true,
    displayName: "", workspaceName: "", maskIdentity: true, navHidden: [], navOrder: [], navPinned: [],
    homeOrder: [...HOME_SECTIONS], homeHidden: [], jobsPageSize: 25, jobsView: "best", jobsSort: "", jobsChips: [...JOB_CHIPS], jobViews: {},
  });
  const KEYS = Object.keys(DEFAULTS);
  // Setting groups (used by "Reset section") and one-click bundles (applied as a plain patch, so they are validated like any other write).
  const GROUPS = {
    look: ["theme", "accent", "density", "fontScale"], work: ["mode", "sidebar", "landing", "toast", "shortcuts"],
    a11y: ["motion", "contrast"], region: ["locale", "dateFmt", "currency"], privacy: ["blur"],
    identity: ["displayName", "workspaceName", "maskIdentity"], nav: ["navHidden", "navOrder", "navPinned"], home: ["homeOrder", "homeHidden"],
    jobs: ["jobsPageSize", "jobsView", "jobsSort", "jobsChips"],
  };
  const PRESETS = [
    { id: "focus", label: "Focus", icon: "target", desc: "Simple mode, compact density, reduced motion.", patch: { mode: "simple", density: "compact", motion: "reduce" } },
    { id: "presentation", label: "Presentation", icon: "mysettings", desc: "Blur sensitive values, larger text, high contrast.", patch: { blur: true, fontScale: 125, contrast: "high" } },
    { id: "power", label: "Power user", icon: "bolt", desc: "Advanced mode, compact density, shortcuts on.", patch: { mode: "advanced", density: "compact", shortcuts: true } },
  ];

  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); return true; } catch { return false; } },
    del(k) { try { localStorage.removeItem(k); } catch { /* storage unavailable */ } },
  };
  // Returns only valid, known keys from an untrusted object.
  function sanitize(obj) {
    const out = {};
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) return out;
    for (const k of KEYS) {
      if (!Object.prototype.hasOwnProperty.call(obj, k)) continue;
      const v = SCHEMA[k](obj[k]);
      if (v !== undefined) out[k] = v;
    }
    return out;
  }
  function read() {
    let saved = {}, raw = store.get(KEY);
    if (raw) { try { saved = sanitize(JSON.parse(raw)); } catch { saved = {}; } }
    else { const legacy = store.get(LEGACY_THEME); if (legacy === "light" || legacy === "dark") saved.theme = legacy; }
    return { ...DEFAULTS, ...saved };
  }

  let prefs = read();
  const listeners = new Set();
  const mq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  const resolvedTheme = () => (prefs.theme === "system" ? (mq && mq.matches ? "dark" : "light") : prefs.theme);

  // WCAG relative luminance / contrast ratio.
  const lum = (hex) => {
    const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((x) => (x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4));
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
  };
  const contrast = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const SURFACE = { light: "#ffffff", dark: "#111114" };
  // Accent foreground = whichever of near-white / near-black reads best. An accent is usable only if that pair, and the accent as text on the surface, both reach 4.5:1.
  function accentFor(id, theme) {
    const a = ACCENTS[id]; if (!a || a.builtin) return null;
    const hex = a[theme], fg = contrast(hex, "#ffffff") >= contrast(hex, "#111114") ? "#ffffff" : "#111114";
    if (contrast(hex, fg) < 4.5 || contrast(hex, SURFACE[theme]) < 4.5) return null;
    return { hex, fg };
  }
  const accentOk = (id) => !!ACCENTS[id] && (ACCENTS[id].builtin || (!!accentFor(id, "light") && !!accentFor(id, "dark")));
  const ACCENT_VARS = ["--accent", "--accent-hover", "--on-accent", "--brand", "--brand2", "--brand-soft", "--brand-ink"];

  function applyPrefs() {
    const root = document.documentElement, theme = resolvedTheme();
    root.dataset.theme = theme;
    root.dataset.mode = prefs.mode; root.dataset.density = prefs.density; root.dataset.fs = String(prefs.fontScale);
    root.dataset.motion = prefs.motion; root.dataset.contrast = prefs.contrast; root.dataset.sidebar = prefs.sidebar;
    root.dataset.blur = prefs.blur ? "on" : "off";
    store.set(LEGACY_THEME, theme);
    const acc = accentFor(prefs.accent, theme);
    if (acc) {
      const s = root.style, dark = theme === "dark";
      s.setProperty("--accent", acc.hex);
      s.setProperty("--accent-hover", dark ? `color-mix(in srgb, ${acc.hex} 82%, #fff)` : `color-mix(in srgb, ${acc.hex} 86%, #000)`);
      s.setProperty("--on-accent", acc.fg);
      s.setProperty("--brand", acc.hex);
      s.setProperty("--brand2", `color-mix(in srgb, ${acc.hex} 80%, ${dark ? "#fff" : "#000"})`);
      s.setProperty("--brand-soft", `color-mix(in srgb, ${acc.hex} ${dark ? 16 : 10}%, ${SURFACE[theme]})`);
      s.setProperty("--brand-ink", `color-mix(in srgb, ${acc.hex} ${dark ? 55 : 78}%, ${dark ? "#fff" : "#000"})`);
    } else ACCENT_VARS.forEach((p) => root.style.removeProperty(p));
  }
  // Account sync. remote = { load(): Promise<{prefs}>, save(prefs): Promise } while signed in; null otherwise (and while viewing as someone).
  let remote = null, pushT = null, lastSynced = "", syncState = "off";
  function schedulePush(ms = 700) {
    if (!remote) return;
    syncState = "pending"; clearTimeout(pushT);
    pushT = setTimeout(() => {
      const body = JSON.stringify(prefs), r = remote;
      if (!r) return;
      if (body === lastSynced) { syncState = "ok"; notify(); return; }
      r.save({ ...prefs }).then(() => { lastSynced = body; syncState = "ok"; notify(); }).catch(() => { syncState = "fail"; notify(); });
    }, ms);
  }
  function attachRemote(r) { remote = r || null; clearTimeout(pushT); lastSynced = ""; syncState = remote ? "pending" : "off"; }
  // Server copy wins (it follows the user across devices); with no server copy yet, this browser's preferences are uploaded.
  async function pull() {
    if (!remote) return "off";
    try {
      const r = await remote.load();
      if (r && r.prefs && typeof r.prefs === "object") {
        const clean = sanitize(r.prefs); if (clean.accent && !accentOk(clean.accent)) delete clean.accent;
        prefs = { ...DEFAULTS, ...clean }; lastSynced = JSON.stringify(prefs); syncState = "ok";
        persist(); applyPrefs(); notify(); return "server";
      }
      schedulePush(0); return "uploaded";
    } catch { syncState = "fail"; notify(); return "fail"; }
  }
  const notify = () => listeners.forEach((fn) => { try { fn(prefs); } catch { /* a bad listener must not break the others */ } });
  function persist() { return store.set(KEY, JSON.stringify(prefs)); }
  function set(patch) {
    const clean = sanitize(patch);
    if (clean.accent && !accentOk(clean.accent)) delete clean.accent;
    prefs = { ...prefs, ...clean };
    const ok = persist(); applyPrefs(); schedulePush(); notify();
    return ok;
  }
  // Saved job views are user content, not a setting: "reset everything" keeps them.
  function reset() { prefs = { ...DEFAULTS, jobViews: prefs.jobViews }; store.del(KEY); persist(); applyPrefs(); schedulePush(); notify(); }
  function resetKeys(keys) { const patch = {}; keys.forEach((k) => { if (k in DEFAULTS) patch[k] = DEFAULTS[k]; }); return set(patch); }
  const same = (a, b) => a === b || JSON.stringify(a) === JSON.stringify(b);
  const atDefaults = (keys) => keys.every((k) => same(prefs[k], DEFAULTS[k]));
  const matches = (patch) => Object.keys(patch).every((k) => same(prefs[k], patch[k]));
  // Bytes this origin keeps in localStorage (UTF-16 keys and values), and how much of that is these preferences.
  function usage() {
    let total = 0, mine = 0;
    try { for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i), n = (k.length + (localStorage.getItem(k) || "").length) * 2; total += n; if (k === KEY) mine = n; } } catch { return null; }
    return { total, mine };
  }
  // Settings travel as plain JSON containing only the allow-listed keys above (no tokens, cookies, or account data).
  function exportJson() { return JSON.stringify({ app: "careeros.prefs", version: 1, prefs: { ...prefs } }, null, 2); }
  function importJson(text) {
    if (typeof text !== "string" || text.length > 16384) throw new Error("That file is too large to be a CareerOS settings export.");
    let data; try { data = JSON.parse(text); } catch { throw new Error("That file is not valid JSON."); }
    if (!data || data.app !== "careeros.prefs" || data.version !== 1) throw new Error("That file is not a CareerOS settings export.");
    const clean = sanitize(data.prefs); if (clean.accent && !accentOk(clean.accent)) delete clean.accent;
    const n = Object.keys(clean).length; if (!n) throw new Error("No valid settings were found in that file.");
    set(clean); return n;
  }
  // Home layout: sections in the saved order, then any section added in a later version.
  const homeOrder = () => [...prefs.homeOrder.filter((x) => HOME_SECTIONS.includes(x)), ...HOME_SECTIONS.filter((x) => !prefs.homeOrder.includes(x))];
  const homeShown = (id) => !prefs.homeHidden.includes(id);
  const navRank = (id) => { const i = prefs.navOrder.indexOf(id); return i < 0 ? 1e3 : i; };
  const canSee = (id, role) => PAGE_IDS.includes(id) && (role === "admin" || !ADMIN_PAGES.includes(id));
  const landingFor = (role) => (prefs.landing && canSee(prefs.landing, role) && !(prefs.mode === "simple" && ADVANCED_PAGES.includes(prefs.landing)) ? prefs.landing : "home");

  if (mq) { const onSys = () => { if (prefs.theme === "system") { applyPrefs(); notify(); } }; mq.addEventListener ? mq.addEventListener("change", onSys) : mq.addListener(onSys); }
  window.addEventListener("storage", (e) => { if (e.key === KEY || e.key === null) { prefs = read(); applyPrefs(); notify(); } });

  // Locale-aware formatting. Invalid input degrades to a plain string instead of throwing.
  const loc = () => (prefs.locale === "auto" ? undefined : prefs.locale);
  const toDate = (v) => { const d = v instanceof Date ? v : new Date(typeof v === "number" && v < 1e11 ? v * 1000 : v); return Number.isNaN(+d) ? null : d; };
  const pad = (n) => String(n).padStart(2, "0");
  const fmt = {
    date(v) {
      const d = toDate(v); if (!d) return "–";
      if (prefs.dateFmt === "iso") return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
      try { return new Intl.DateTimeFormat(loc(), { dateStyle: prefs.dateFmt === "auto" ? "medium" : prefs.dateFmt }).format(d); } catch { return d.toDateString(); }
    },
    time(v) { const d = toDate(v); if (!d) return "–"; try { return new Intl.DateTimeFormat(loc(), { timeStyle: "short" }).format(d); } catch { return d.toTimeString().slice(0, 5); } },
    dateTime(v) { const d = toDate(v); return d ? `${fmt.date(d)}, ${fmt.time(d)}` : "–"; },
    number(n, o) { try { return new Intl.NumberFormat(loc(), o).format(n); } catch { return String(n); } },
    money(n, currency, o) {
      const c = CURRENCIES.includes(currency) ? currency : prefs.currency;
      try { return new Intl.NumberFormat(loc(), { style: "currency", currency: c, maximumFractionDigits: 0, ...o }).format(n); } catch { return `${n} ${c}`; }
    },
  };

  applyPrefs();
  // Sensitive values: tap/click toggles reveal; keyboard users can focus them (tabindex is added as they appear).
  document.addEventListener("click", (e) => { const s = e.target.closest && e.target.closest(".sens"); if (s) s.classList.toggle("reveal"); });
  document.addEventListener("DOMContentLoaded", () => {
    let queued = false;
    const mark = () => { queued = false; document.querySelectorAll(".sens:not([tabindex])").forEach((el) => { el.tabIndex = 0; }); };
    new MutationObserver(() => { if (!queued) { queued = true; requestAnimationFrame(mark); } }).observe(document.body, { childList: true, subtree: true });
  });
  return {
    KEY, DEFAULTS, ACCENTS, LOCALES, CURRENCIES, PAGE_IDS, ADVANCED_PAGES, ADMIN_PAGES,
    GROUPS, PRESETS, resetKeys, atDefaults, matches, usage,
    get: (k) => prefs[k], all: () => ({ ...prefs }), set, reset, apply: applyPrefs, on: (fn) => { listeners.add(fn); return () => listeners.delete(fn); },
    resolvedTheme, accentOk, accentFor, contrast, exportJson, importJson, canSee, landingFor, fmt,
    NAV_LOCKED, HOME_SECTIONS, HOME_CARDS, JOB_CHIPS, JOB_VIEW_IDS, homeOrder, homeShown, navRank, sanitizeViews: (v) => jobViews(v) || {},
    attachRemote, pull, syncState: () => syncState,
    isAdvancedPage: (id) => ADVANCED_PAGES.includes(id),
  };
})();
const applyPrefs = Prefs.apply, fmt = Prefs.fmt;
