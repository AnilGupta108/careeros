"use strict";
const NAV = [
  ["Workspace", [["home", "Command center"], ["guide", "Guide"], ["hunt", "Job hunt"], ["inbox", "Approvals"], ["mail", "Email"], ["outreach", "Outreach"], ["copilot", "AI Copilot"], ["status", "Live status"], ["github", "GitHub"], ["linkedin", "LinkedIn"], ["jobs", "Jobs"], ["pipeline", "Pipeline"]]],
  ["Profile", [["profile", "Profile & facts"], ["prefs", "Preferences"], ["studio", "Resume Studio"], ["resumes", "Resumes"], ["mysettings", "Appearance & device"]]],
  ["Automation", [["sources", "Sources"], ["queue", "Queue & schedules"], ["integrations", "Integrations"], ["credentials", "Vault"]]],
  ["Admin", [["cloud", "Cloud"], ["ai", "AI & APIs"], ["data", "Data browser"], ["sql", "SQL console"], ["users", "Users"], ["settings", "Settings"], ["audit", "Audit log"], ["backups", "Backups"]]],
];
const TITLES = Object.fromEntries(NAV.flatMap(([, i]) => i));
const ATTRIBUTION_SOURCES = {
  remotive: "Remotive", arbeitnow: "Arbeitnow", himalayas: "Himalayas", jobicy: "Jobicy",
  adzuna: "Adzuna", remoteok: "Remote OK", startupjobs: "Startup Jobs",
};
const PAGES = {};
const STATES = ["SHORTLISTED", "DOCS_READY", "AWAITING_APPROVAL", "APPROVED", "SUBMITTED_UNVERIFIED", "SUBMITTED_VERIFIED", "NEEDS_USER", "FAILED"];
const NEXT = {
  DISCOVERED: ["SHORTLISTED", "SKIPPED"], SHORTLISTED: ["DOCS_READY", "SKIPPED", "WITHDRAWN"], DOCS_READY: ["AWAITING_APPROVAL", "SHORTLISTED", "SKIPPED", "WITHDRAWN"],
  AWAITING_APPROVAL: ["APPROVED", "DOCS_READY", "SKIPPED", "WITHDRAWN"], APPROVED: ["AWAITING_APPROVAL", "WITHDRAWN"], SUBMITTED_UNVERIFIED: ["SUBMITTED_VERIFIED", "FAILED"],
  NEEDS_USER: ["AWAITING_APPROVAL", "FAILED", "WITHDRAWN"], FAILED: ["SHORTLISTED", "WITHDRAWN"], SKIPPED: ["SHORTLISTED"],
};

async function boot() {
  const app = $("#app"); app.replaceChildren();
  const health = await fetch("/api/health").then((r) => r.json()).catch(() => ({}));
  state.version = typeof health.version === "string" ? health.version : "";
  state.deployment = health.deployment && typeof health.deployment === "object" ? health.deployment : { mode: "local", label: "Local" };
  if (!state.user) {
    try { const me = await api("/api/me"); state.user = me.user; state.csrf = me.csrf; state.viewAs = me.view_as || null; } catch { return loginView(health.needs_setup); }
  }
  // Personal preferences follow the account; never sync while viewing someone else's workspace (that view is read-only).
  if (state.viewAs) Prefs.attachRemote(null);
  else { Prefs.attachRemote({ load: () => api("/api/me/ui-prefs"), save: (p) => put("/api/me/ui-prefs", p) }); await Prefs.pull(); }
  const [callbackPage, callbackQuery = ""] = location.hash.slice(1).split("?", 2);
  const callbackError = new URLSearchParams(callbackQuery).get("error");
  if (callbackError) {
    history.replaceState(null, "", `${location.pathname}${location.search}#${callbackPage || "home"}`);
    setTimeout(() => toast(callbackError, true), 0);
  }
  shell();
}

function loginView(setup) {
  if (setup) return localLoginView(true);
  fetch("/api/login/options").then((r) => r.json()).catch(() => ({})).then((o) => userLoginView(o || {}));
}

// Admin signs in with the local administrator account; users sign in with email (when enabled) or a local account.
function userLoginView(opts) { return opts.supabase ? supabaseLoginView(opts) : localLoginView(false, null, opts, "user"); }

function loginTabs(active, opts) {
  const tab = (key, label) => h("button", { type: "button", role: "tab", class: active === key ? "on" : "", "aria-selected": String(active === key),
    onclick: () => (key === "admin" ? localLoginView(false, null, opts, "admin") : userLoginView(opts)) }, label);
  return h("div", { class: "seg login-tabs", role: "tablist", "aria-label": "Sign in as" }, tab("admin", "Admin"), tab("user", "User"));
}

function supabaseLoginView(opts) {
  let creating = false;
  const email = h("input", { type: "email", placeholder: "Email", autocomplete: "username" }), pass = h("input", { type: "password", autocomplete: "current-password" });
  const title = h("h2", { style: "margin:0 0 4px" }), sub = h("p", { class: "mute", style: "margin:0 0 12px" }), main = h("button", { class: "btn pri", style: "width:100%;justify-content:center;margin-top:16px" });
  const toggle = h("button", { class: "btn", style: "width:100%;justify-content:center;margin-top:8px" });
  const paint = () => {
    title.textContent = creating ? "Create your account" : "Welcome back";
    sub.textContent = creating ? "New accounts start as Viewer (read-only). An admin can grant more access." : "Sign in with your CareerOS account.";
    pass.placeholder = creating ? "Password (8+ characters)" : "Password"; pass.autocomplete = creating ? "new-password" : "current-password";
    main.textContent = creating ? "Create account" : "Sign in"; toggle.textContent = creating ? "I already have an account" : "Create an account";
  };
  const go = async () => {
    try {
      if (creating) { const r = await post("/api/signup/supabase", { email: email.value, password: pass.value }); toast(r.message); creating = false; pass.value = ""; paint(); return; }
      const r = await post("/api/login/supabase", { email: email.value, password: pass.value });
      if (r.mfa_required) return totpLoginView(() => supabaseLoginView(opts));
      state.user = r.user; state.csrf = r.csrf; shell();
    } catch (e) { toast(e.message, true); }
  };
  main.onclick = go; toggle.onclick = () => { creating = !creating; paint(); }; pass.addEventListener("keydown", (e) => e.key === "Enter" && go());
  paint();
  $("#app").replaceChildren(h("div", { class: "login" }, h("div", { class: "card" },
    h("div", { class: "brand", style: "padding:0 0 18px" }, h("div", { class: "logo" }, icon("bolt")), "CareerOS"),
    loginTabs("user", opts), title, sub, email, h("div", { style: "height:10px" }), pass, main, opts.signup ? toggle : null)));
  email.focus();
}

function localLoginView(setup, back, opts = {}, as = "admin") {
  const isAdmin = as === "admin";
  const user = h("input", { placeholder: "Username", autocomplete: "username", autocapitalize: "off", spellcheck: "false" }), pass = h("input", { type: "password", placeholder: setup ? "Password (12+ characters)" : "Password", autocomplete: setup ? "new-password" : "current-password" });
  const sb = back ? h("button", { class: "btn", style: "width:100%;justify-content:center;margin-top:8px", onclick: back }, "Back") : null;
  const go = async () => {
    try {
      if (setup) await post("/api/setup", { username: user.value, password: pass.value });
      const r = await post("/api/login", { username: user.value, password: pass.value });
      if (r.mfa_required) return totpLoginView(() => localLoginView(false, back, opts, as));
      state.user = r.user; state.csrf = r.csrf; shell();
    } catch (e) { toast(e.message, true); }
  };
  pass.addEventListener("keydown", (e) => e.key === "Enter" && go());
  const sub = setup ? "First run: this account becomes the administrator."
    : isAdmin ? "Sign in with the administrator account to manage cloud services, keys and access."
      : "Sign in with the account your administrator created for you. Email sign-up appears here once an admin enables it under Cloud.";
  $("#app").replaceChildren(h("div", { class: "login" }, h("div", { class: "card" },
    h("div", { class: "brand", style: "padding:0 0 18px" }, h("div", { class: "logo" }, icon("bolt")), "CareerOS"),
    setup ? null : loginTabs(as, opts),
    h("h2", { style: "margin:0 0 4px" }, setup ? "Create the admin account" : isAdmin ? "Admin sign-in" : "Welcome back"),
    h("p", { class: "mute", style: "margin:0 0 12px" }, sub),
    user, h("div", { style: "height:10px" }), pass, h("button", { class: "btn pri", style: "width:100%;justify-content:center;margin-top:16px", onclick: go }, setup ? "Create & sign in" : "Sign in"), sb)));
  user.focus();
}

// Second sign-in step for accounts with two-step verification. The server holds a 5-minute, single-use challenge in an httpOnly cookie.
function totpLoginView(back) {
  let recovery = false, busy = false;
  const input = h("input", { class: "mono", style: "font-size:20px;letter-spacing:.3em;text-align:center", spellcheck: "false", autocapitalize: "off", "aria-describedby": "otp-help" });
  const title = h("h2", { style: "margin:0 0 4px" }), sub = h("p", { class: "mute", id: "otp-help", style: "margin:0 0 12px" });
  const submit = h("button", { class: "btn pri", type: "button", style: "width:100%;justify-content:center;margin-top:16px" }, "Verify");
  const swap = h("button", { class: "btn", type: "button", style: "width:100%;justify-content:center;margin-top:8px" });
  const paint = () => {
    title.textContent = recovery ? "Enter a recovery code" : "Enter your verification code";
    sub.textContent = recovery ? "Type one of your saved recovery codes (XXXXX-XXXXX). Each code works only once."
      : "Open your authenticator app and enter the 6-digit code shown for CareerOS.";
    input.value = ""; input.removeAttribute("aria-invalid");
    input.setAttribute("inputmode", recovery ? "text" : "numeric");
    input.setAttribute("autocomplete", recovery ? "off" : "one-time-code");
    input.setAttribute("maxlength", recovery ? "11" : "6");
    input.setAttribute("aria-label", recovery ? "Recovery code" : "6-digit verification code");
    input.placeholder = recovery ? "XXXXX-XXXXX" : "000000";
    input.style.letterSpacing = recovery ? ".08em" : ".3em";
    swap.textContent = recovery ? "Use the authenticator app instead" : "Use a recovery code";
    input.focus();
  };
  const go = async () => {
    const code = input.value.trim();
    if (busy || !code) return;
    busy = true; submit.disabled = true; submit.classList.add("loading"); submit.setAttribute("aria-busy", "true");
    try {
      const r = await post("/api/login/totp", { code });
      state.user = r.user; state.csrf = r.csrf; shell();
    } catch (e) {
      toast(e.message, true);
      if (/expired/i.test(e.message)) { back(); return; }
      input.value = ""; input.setAttribute("aria-invalid", "true"); input.focus();
    } finally { busy = false; submit.disabled = false; submit.classList.remove("loading"); submit.removeAttribute("aria-busy"); }
  };
  input.addEventListener("input", () => {
    if (recovery) return;
    const digits = input.value.replace(/\D/g, "").slice(0, 6);
    if (digits !== input.value) input.value = digits;
    if (digits.length === 6) go();
  });
  input.addEventListener("keydown", (e) => e.key === "Enter" && go());
  submit.onclick = go; swap.onclick = () => { recovery = !recovery; paint(); };
  $("#app").replaceChildren(h("div", { class: "login" }, h("div", { class: "card" },
    h("div", { class: "brand", style: "padding:0 0 18px" }, h("div", { class: "logo" }, icon("bolt")), "CareerOS"),
    title, sub, input, submit, swap,
    h("button", { class: "btn ghost", type: "button", style: "width:100%;justify-content:center;margin-top:8px", onclick: back }, "Back"))));
  paint();
}

const closeMenu = () => document.body.classList.remove("menu-open");
const fmtDur = (sec) => !sec ? "–" : sec % 86400 === 0 ? `${sec / 86400}d` : sec >= 3600 ? `${+(sec / 3600).toFixed(1)}h` : sec >= 60 ? `${Math.round(sec / 60)}m` : `${sec}s`;
const signOut = async () => { await act(() => post("/api/logout")); Prefs.attachRemote(null); state.user = null; state.viewAs = null; boot(); };
const themeBtn = (cls = "btn icon-btn") => h("button", { class: cls, type: "button", "data-theme-toggle": "", "aria-pressed": String(state.theme === "dark"),
  "aria-label": "Toggle dark mode", title: "Toggle dark mode", onclick: toggleTheme }, icon(state.theme === "dark" ? "sun" : "moon"));

// Deployment mode comes from the server (/api/health -> deployment), never from a hardcoded string.
const isCloud = () => (state.deployment || {}).mode === "cloud";
const workspaceLabel = () => isCloud() ? "cloud workspace" : "local workspace";
function envBadge() {
  const d = state.deployment || { label: "Local" }, v = state.version ? ` · version ${state.version}` : "";
  const host = d.platform && d.platform !== "local" ? " on " + d.platform[0].toUpperCase() + d.platform.slice(1) : "";
  const where = isCloud() ? `Hosted${host}${d.low_resource ? " · low-resource profile" : ""}` : "Running locally on this machine";
  return h("span", { class: "env" + (isCloud() ? " cloud" : ""), title: where + v }, h("i", { class: "env-dot" }), d.label || "Local",
    state.version ? h("span", { class: "env-v" }, "v" + state.version) : null);
}
// Shell chrome never shows a full email address, so screenshots of the app don't leak it.
function maskIdentity(name) {
  const s = String(name || ""), at = s.indexOf("@");
  if (at < 1) return s;
  const local = s.slice(0, at), domain = s.slice(at + 1), dot = domain.lastIndexOf(".");
  return `${local.slice(0, Math.min(2, local.length))}•••@${domain.slice(0, 1)}•••${dot > 0 ? domain.slice(dot) : ""}`;
}

// Name and workspace label shown in the chrome: the user's chosen display name, else the (masked) sign-in name.
const whoName = () => Prefs.get("displayName") || (Prefs.get("maskIdentity") ? maskIdentity(state.user.username) : state.user.username);
const wsLabel = () => Prefs.get("workspaceName") || workspaceLabel();
const userMono = (size) => { const m = monogram(Prefs.get("displayName") || state.user.username, size); m.dataset.mono = size; return m; };

// Sidebar: user-pinned pages first, then each group in the user's order, minus hidden pages.
function navEntries() {
  const hidden = new Set(Prefs.get("navHidden")), pinned = Prefs.get("navPinned").filter((id) => id in TITLES && !hidden.has(id));
  const groups = NAV.map(([g, items]) => [g, items.filter(([id]) => !hidden.has(id) && !pinned.includes(id)).sort((a, b) => Prefs.navRank(a[0]) - Prefs.navRank(b[0]))]);
  if (pinned.length) groups.unshift(["Pinned", pinned.map((id) => [id, TITLES[id]])]);
  return groups.filter(([, items]) => items.length);
}
function buildNav() {
  return h("nav", { class: "nav", "aria-label": "Main" }, navEntries().map(([group, items]) => h("div", { class: "nav-g" + (group === "Pinned" ? " pinned" : "") }, h("div", { class: "nav-h" }, group),
    items.map(([id, label]) => h("a", { "data-p": id, class: Prefs.isAdvancedPage(id) ? "adv" : null, href: "#" + id, role: "link", tabindex: "0", title: label, onclick: (e) => { e.preventDefault(); closeMenu(); go(id); },
      onkeydown: (e) => { if (e.key === " ") { e.preventDefault(); closeMenu(); go(id); } } },
      icon(id), h("span", { class: "nav-l" }, label), id === "inbox" ? h("span", { class: "badge", id: "inbox-badge", hidden: !state.inboxN, "aria-label": "awaiting approval" }, state.inboxN || "") : null)))));
}
function markNav(id) {
  document.querySelectorAll(".nav a").forEach((a) => { const on = a.dataset.p === id; a.classList.toggle("on", on); if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
}
function setInboxBadge(n) { state.inboxN = n; const b = $("#inbox-badge"); if (b) { b.textContent = n; b.hidden = !n; } }
// Re-draw only the chrome that depends on personalisation when those preferences change (from settings, another tab or another device).
let chromeSig = "";
Prefs.on(() => {
  const sig = JSON.stringify(["navHidden", "navOrder", "navPinned", "displayName", "workspaceName", "maskIdentity"].map((k) => Prefs.get(k)));
  if (sig === chromeSig) return;
  chromeSig = sig;
  const nav = $("#side .nav");
  if (!nav || !state.user) return;
  nav.replaceWith(buildNav()); markNav(state.page);
  document.querySelectorAll("[data-who]").forEach((el) => { el.textContent = whoName(); });
  document.querySelectorAll("[data-mono]").forEach((el) => el.replaceWith(userMono(+el.dataset.mono)));
  document.querySelectorAll("[data-ws]").forEach((el) => { el.textContent = `${state.user.role} · ${wsLabel()}`; });
});

function shell() {
  const u = state.user, isAdmin = u.role === "admin", acct = isAdmin ? ["settings", "Settings"] : ["profile", "Profile"];
  const side = h("aside", { class: "side", id: "side", "aria-label": "Primary" },
    h("div", { class: "brand" }, h("div", { class: "logo" }, icon("bolt")), h("div", { class: "brand-x" }, h("span", { class: "brand-n" }, "CareerOS"),
      envBadge())),
    buildNav(),
    h("div", { class: "side-foot" },
      h("div", { class: "ucard" }, userMono(30), h("div", { class: "ucard-x" }, h("b", { "data-who": "" }, whoName()), h("span", { "data-ws": "" }, `${u.role} · ${wsLabel()}`)), themeBtn("btn ghost icon-btn")),
      h("div", { class: "ucard-acts" },
        h("button", { class: "btn ghost sm", type: "button", onclick: () => { closeMenu(); go(acct[0]); } }, icon(acct[0]), acct[1]),
        h("button", { class: "btn ghost sm", type: "button", onclick: signOut }, icon("logout"), "Sign out"))));
  const searchBtn = h("button", { class: "search", type: "button", "aria-haspopup": "dialog", "aria-label": `Search or jump to (${MOD_KEY})`, onclick: palette },
    icon("search"), h("span", { class: "search-l" }, "Search or jump to…"), h("span", { class: "kbd" }, MOD_KEY));
  const chip = h("button", { class: "uchip", type: "button", "aria-haspopup": "menu", "aria-expanded": "false", title: `Signed in as ${maskIdentity(u.username)}`,
    onclick: (e) => { e.stopPropagation(); userMenu(chip, acct); } }, userMono(22), h("span", { class: "uchip-n", "data-who": "" }, whoName()), icon("chevD"));
  const top = h("header", { class: "top" },
    h("button", { class: "btn icon-btn menu-btn", type: "button", "aria-label": "Open navigation menu", "aria-controls": "side", title: "Menu",
      onclick: () => document.body.classList.toggle("menu-open") }, icon("menu")),
    searchBtn, h("div", { class: "spacer" }),
    livePill(), themeBtn(),
    h("button", { class: "btn pri sheen", type: "button", "data-autopilot": "", "aria-label": "Run autopilot", title: "Run autopilot", onclick: runAutopilot }, icon("bolt"), h("span", { class: "btn-l" }, "Run autopilot")),
    chip);
  const skip = h("a", { class: "skip", href: "#page", onclick: (e) => { e.preventDefault(); $("#page").focus(); } }, "Skip to content");
  $("#app").replaceChildren(skip, h("div", { class: "shell" }, side, h("div", { class: "scrim", "aria-hidden": "true", onclick: closeMenu }),
    h("div", { class: "main" }, top, viewAsBanner(), h("main", { class: "page", id: "page", tabindex: "-1" }))));
  const SEQ = { h: "home", j: "jobs", i: "inbox", p: "pipeline", r: "resumes", a: "mysettings" };
  let seqAt = 0;
  document.onkeydown = (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); palette(); return; }
    if (e.key === "Escape" && document.body.classList.contains("menu-open")) { closeMenu(); return; }
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) || e.target.isContentEditable;
    if (!Prefs.get("shortcuts") || typing || e.ctrlKey || e.metaKey || e.altKey || document.querySelector(".ov, .pal")) return;
    if (e.key === "?") { e.preventDefault(); shortcutSheet(); }
    else if (Date.now() - seqAt < 1500 && SEQ[e.key]) { e.preventDefault(); seqAt = 0; go(SEQ[e.key]); }
    else if (e.key === "g") seqAt = Date.now();
  };
  const hashPage = location.hash.slice(1), role = state.user.role;
  go(hashPage in TITLES ? hashPage : Prefs.landingFor(role) in TITLES ? Prefs.landingFor(role) : "home");
  startLive();
}

// ---------- Live sync (polls every 30 s; refreshes the open page when new data lands) ----------
const LIVE_MS = 30000;
const LIVE_PAGES = new Set(["home", "jobs", "inbox", "pipeline", "sources", "queue"]); // "hunt" polls itself every 5 s
const live = { timer: null, last: null, data: null, ai: null };
function livePill() {
  return h("div", { class: "live", id: "live-pill", role: "button", tabindex: "0", title: "Live sync status", onclick: liveDrawer,
    onkeydown: (e) => e.key === "Enter" && liveDrawer() }, h("i", { class: "dot" }), h("span", { id: "live-text" }, "Live"));
}
function renderLivePill() {
  const pill = $("#live-pill"), text = $("#live-text"), d = live.data;
  if (!pill || !d) return;
  const off = !d.enabled || !d.worker.alive || d.worker.paused;
  pill.className = "live" + (off ? " off" : d.running ? " busy" : "") + (live.ai && live.ai.enabled && !live.ai.ready ? " aiwarn" : "");
  const when = d.last ? ago(d.last.finished_at) : "never";
  text.textContent = off ? (d.worker.paused ? "Sync paused (worker)" : "Sync off") : d.running ? "Syncing…" : `Live · ${when}`;
  pill.title = `Auto-sync every ${fmtDur(d.interval_seconds)} · ${d.sources.enabled} sources on` + (d.last ? ` · ${d.last.new_today || 0} new today` : "")
    + (live.ai && live.ai.enabled ? ` · AI ${live.ai.ready ? "ready" : "paused"}` : "");
}
async function pollLive() {
  if (!state.user || document.hidden) return;
  try {
    const [d, ai, o] = await Promise.all([api("/api/sync"), api("/api/ai/status"), api("/api/overview")]);
    live.data = d; live.ai = ai; renderLivePill();
    setInboxBadge(o.awaiting_approval);
    const sweep = d.last && d.last.finished_at;
    if (live.last && sweep && sweep !== live.last) {
      const n = d.last, changed = n.new + n.updated + n.closed;
      if (n.new) toast(`${n.new} new job${n.new > 1 ? "s" : ""} found${n.prepared ? ` · ${n.prepared} pack${n.prepared > 1 ? "s" : ""} ready for approval` : ""}`);
      if (changed && LIVE_PAGES.has(state.page)) softRefresh();
    }
    live.last = sweep || live.last || "none";
  } catch { /* the api() helper already handles sign-out; transient failures retry next tick */ }
}
function softRefresh() {
  const busy = document.querySelector(".ov") || ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName);
  if (busy) return;
  if (state.onLive) { state.onLive(); return; }
  const id = state.page, y = window.scrollY;
  PAGES[id]().then((view) => {
    if (state.page !== id || document.querySelector(".ov")) return;
    $("#page").replaceChildren(view); window.scrollTo(0, y);
  }).catch(() => {});
}
function startLive() {
  clearInterval(live.timer); live.last = null; pollLive();
  live.timer = setInterval(pollLive, LIVE_MS);
  document.onvisibilitychange = () => { if (!document.hidden) pollLive(); };
}
function liveDrawer() {
  const d = live.data, ai = live.ai;
  if (!d) return;
  drawer((box, close) => {
    const isAdmin = state.user.role === "admin";
    let enabled = d.enabled;
    const opts = [[900, "Every 15 minutes"], [3600, "Every hour"], [10800, "Every 3 hours"], [21600, "Every 6 hours (recommended)"], [43200, "Every 12 hours"], [86400, "Daily"]];
    if (!opts.some(([v]) => v === d.interval_seconds)) opts.unshift([d.interval_seconds, `Every ${fmtDur(d.interval_seconds)} (current)`]);
    const every = h("select", {}, opts.map(([v, l]) => h("option", { value: v, selected: v === d.interval_seconds }, l)));
    const save = async (run_now) => { const r = await act(() => post("/api/sync", { enabled, interval_seconds: +every.value, run_now }), run_now ? "Sync started" : "Sync settings saved");
      if (r) { close(); setTimeout(pollLive, run_now ? 1500 : 0); } };
    const L = d.last;
    box.append(h("h2", { style: "margin:0" }, "Live sync"),
      h("p", { class: "mute" }, "CareerOS re-checks your enabled job sources in the background and refreshes this window when jobs change. ",
        "Company job boards (Greenhouse, Lever, Ashby…) are fetched through their public JSON APIs at the interval below; keyword-search sites keep their own published limits (1–6 hours). ",
        "Failing sources back off automatically, so a long interval keeps hosting costs low."),
      h("div", { class: "grid g2", style: "margin:12px 0" },
        h("div", { class: "card kpi" }, h("div", { class: "l" }, "Last sweep"), h("div", { class: "v", style: "font-size:20px" }, L ? ago(L.finished_at) : "never")),
        h("div", { class: "card kpi" }, h("div", { class: "l" }, "New jobs today"), h("div", { class: "v", style: "font-size:20px" }, L ? L.new_today ?? L.new : 0)),
        h("div", { class: "card kpi" }, h("div", { class: "l" }, "Sources on"), h("div", { class: "v", style: "font-size:20px" }, `${d.sources.enabled}/${d.sources.total}`)),
        h("div", { class: "card kpi" }, h("div", { class: "l" }, "Failing sources"), h("div", { class: "v", style: "font-size:20px;color:" + (d.sources.failing ? "var(--bad)" : "inherit") }, d.sources.failing))),
      L ? h("p", { class: "mute" }, `Last sweep: ${L.checked} checked, ${L.synced} refreshed, ${L.new} new, ${L.updated} updated, ${L.closed} closed, ${L.errors} errors`
        + (L.deferred ? `, ${L.deferred} deferred to the next sweep` : "") + (L.sweeps_today ? ` · ${L.sweeps_today} sweeps today` : "") + ".") : null,
      L && L.errors_detail && Object.keys(L.errors_detail).length ? h("div", { class: "warnbox" }, Object.entries(L.errors_detail).map(([k, v]) => h("div", {}, `${k}: ${v}`))) : null,
      !d.worker.alive ? h("div", { class: "warnbox" }, "No worker heartbeat in the last 90 seconds. Restart CareerOS.")
        : d.worker.paused ? h("div", { class: "warnbox" }, `The background worker was paused${d.worker.pause && d.worker.pause.by ? " by " + maskIdentity(d.worker.pause.by) : ""}${d.worker.pause && d.worker.pause.at ? " " + ago(d.worker.pause.at) : ""}. Resume it on Live status.`) : null,
      h("div", { class: "card", style: "margin-top:12px" }, h("h3", {}, "Settings"),
        h("div", { class: "row sp" }, "Auto-sync", isAdmin ? toggle(enabled, (v) => (enabled = v)) : tag(d.enabled ? "on" : "off", d.enabled ? "good" : "")),
        field("Check company job boards", every),
        isAdmin ? h("div", { class: "row", style: "margin-top:12px" }, h("button", { class: "btn", onclick: () => save(false) }, "Save"), h("button", { class: "btn pri", onclick: () => save(true) }, "Sync now"))
          : h("p", { class: "mute" }, "Only an administrator can change sync settings.")),
      ai ? h("div", { class: "card", style: "margin-top:12px" }, h("h3", {}, icon("ai"), "AI status"),
        !ai.enabled ? h("p", { class: "mute" }, "AI is off. CareerOS still finds and scores jobs without it.")
          : h("div", {}, ai.chain.filter((e) => e.enabled).map((e) => h("div", { class: "row sp", style: "margin:4px 0" }, h("span", {}, `${e.id} · ${e.provider} · ${e.model}`),
            e.paused ? tag(`paused (${e.paused})`, "warn") : tag("ready", "good"))),
          h("p", { class: "mute", style: "margin:8px 0 0" }, ai.last_ok ? `Last answer ${ago(ai.last_ok.at)} from ${ai.last_ok.provider_id} (${ai.last_ok.model}).` : "No successful AI answer yet.",
            ` Last hour: ${ai.last_hour.ok}/${ai.last_hour.calls} calls succeeded.`)),
        isAdmin ? h("button", { class: "btn", style: "margin-top:10px", onclick: () => { close(); go("ai"); } }, "Open AI settings") : null) : null);
  });
}

async function go(id) {
  state.page = id; state.onLive = null; location.hash = id; document.title = `${TITLES[id] || "CareerOS"} · CareerOS`;
  markNav(id);
  const page = $("#page"); page.replaceChildren(skeleton());
  api("/api/overview").then((o) => setInboxBadge(o.awaiting_approval)).catch(() => {});
  try { const view = await PAGES[id](); if (state.page === id) page.replaceChildren(view); }
  catch (e) { page.replaceChildren(empty("Something went wrong", e.message)); }
}
const refresh = () => go(state.page);

let autopilotBusy = false;
async function runAutopilot() {
  if (autopilotBusy) return;
  autopilotBusy = true;
  const mark = (on) => document.querySelectorAll("[data-autopilot]").forEach((b) => {
    b.disabled = on; b.classList.toggle("loading", on); if (on) b.setAttribute("aria-busy", "true"); else b.removeAttribute("aria-busy");
  });
  mark(true);
  try {
    const r = await act(() => post("/api/autopilot/run"), "Autopilot queued — discovery, scoring and pack preparation are running");
    if (r) setTimeout(refresh, 4000);
  } finally { autopilotBusy = false; mark(false); }
}

function userMenu(anchor, acct) {
  const open = document.querySelector(".umenu"); if (open) { open._done(); return; }
  const item = (ico, label, f) => h("button", { class: "umenu-i", type: "button", role: "menuitem", tabindex: "-1", onclick: () => { done(); f(); } }, icon(ico), label);
  const menu = h("div", { class: "umenu", role: "menu", "aria-label": "Account" },
    h("div", { class: "umenu-h" }, h("b", {}, state.user.username), h("span", {}, state.user.role)),
    item(state.theme === "dark" ? "sun" : "moon", state.theme === "dark" ? "Light mode" : "Dark mode", toggleTheme),
    item(acct[0], acct[1], () => go(acct[0])),
    item("mysettings", "Appearance & device", () => go("mysettings")),
    h("div", { class: "umenu-sep", role: "separator" }),
    item("logout", "Sign out", signOut));
  const items = () => [...menu.querySelectorAll(".umenu-i")];
  const outside = (e) => { if (!menu.contains(e.target) && !anchor.contains(e.target)) done(); };
  const key = (e) => {
    const list = items(), i = list.indexOf(document.activeElement);
    if (e.key === "Escape") { e.preventDefault(); done(); anchor.focus(); }
    else if (e.key === "ArrowDown") { e.preventDefault(); list[(i + 1) % list.length].focus(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); list[(i - 1 + list.length) % list.length].focus(); }
    else if (e.key === "Tab") done();
  };
  function done() { menu.remove(); anchor.setAttribute("aria-expanded", "false"); document.removeEventListener("click", outside, true); menu.removeEventListener("keydown", key); }
  menu._done = done;
  const r = anchor.getBoundingClientRect();
  menu.style.top = `${Math.round(r.bottom + 6)}px`; menu.style.right = `${Math.max(8, Math.round(window.innerWidth - r.right))}px`;
  document.body.append(menu); anchor.setAttribute("aria-expanded", "true");
  menu.addEventListener("keydown", key); setTimeout(() => document.addEventListener("click", outside, true), 0);
  items()[0].focus();
}

function palette() {
  if (document.querySelector(".pal")) return;
  const groupOf = Object.fromEntries(NAV.flatMap(([g, items]) => items.map(([id]) => [id, g])));
  const entries = [
    ...Object.entries(TITLES).filter(([id]) => !(Prefs.get("mode") === "simple" && Prefs.isAdvancedPage(id))).map(([id, t]) => ({ g: "Navigate", t, i: id, hint: groupOf[id], f: () => go(id) })),
    { g: "Actions", t: "Run autopilot", i: "bolt", hint: "Find · score · prepare", f: runAutopilot },
    { g: "Actions", t: "Approve top matches…", i: "check", hint: "Review deck · you confirm each", f: approveTopN },
    { g: "Actions", t: "Pause autopilot & worker", i: "pause", hint: "Stops background work", f: () => act(() => post("/api/worker/pause", { reason: "user" }), "Worker paused").then(pollLive) },
    { g: "Actions", t: "Resume worker", i: "play", f: () => act(() => post("/api/worker/resume"), "Worker resumed").then(pollLive) },
    { g: "Actions", t: "Add job from URL…", i: "plus", hint: "Greenhouse, Lever, Ashby…", f: addJobFromUrl },
    { g: "Actions", t: "Switch profile / view as…", i: "user", hint: state.user.role === "admin" ? "Admin" : "Profile", f: () => go(state.user.role === "admin" ? "users" : "profile") },
    { g: "Actions", t: "Review approvals", i: "inbox", hint: "Manual", f: () => go("inbox") },
    { g: "Actions", t: "Start a job hunt", i: "hunt", f: () => go("hunt") },
    { g: "Actions", t: "Live sync details", i: "activity", f: liveDrawer },
    { g: "Actions", t: state.theme === "dark" ? "Switch to light mode" : "Switch to dark mode", i: state.theme === "dark" ? "sun" : "moon", f: toggleTheme },
    { g: "Actions", t: "Sign out", i: "logout", f: signOut },
  ];
  // Fuzzy-ish: contiguous substring ranks highest, then word-start matches, then in-order subsequence.
  const rank = (text, q) => {
    const t = text.toLowerCase(); if (!q) return 1;
    const at = t.indexOf(q); if (at === 0) return 100; if (at > 0) return (t[at - 1] === " " ? 80 : 60) - at / 100;
    let k = 0, gaps = 0, last = -1;
    for (let n = 0; n < t.length && k < q.length; n++) if (t[n] === q[k]) { if (last >= 0) gaps += n - last - 1; last = n; k++; }
    return k === q.length ? Math.max(1, 40 - gaps) : 0;
  };
  const input = h("input", { class: "pal-in", type: "text", role: "combobox", "aria-expanded": "true", "aria-controls": "pal-list", "aria-autocomplete": "list",
    "aria-label": "Search pages and actions", placeholder: "Search pages and actions…", autocomplete: "off", spellcheck: "false" });
  const list = h("div", { class: "pal-list", id: "pal-list", role: "listbox", "aria-label": "Results" });
  let close, sel = 0, shown = entries;
  const pick = (a) => { close(); a.f(); };
  const draw = () => {
    const kids = []; let last = "";
    shown.forEach((a, n) => {
      if (a.g !== last) { kids.push(h("div", { class: "pal-g", role: "presentation" }, a.g)); last = a.g; }
      kids.push(h("div", { class: "pal-o" + (n === sel ? " on" : ""), id: `pal-o-${n}`, role: "option", "aria-selected": String(n === sel),
        onclick: () => pick(a), onmousemove: () => { if (sel !== n) { sel = n; draw(); } } },
        h("span", { class: "pal-ico" }, icon(a.i)), h("span", { class: "pal-t" }, a.t), a.hint ? h("span", { class: "pal-hint" }, a.hint) : null,
        n === sel ? h("span", { class: "kbd" }, "↵") : null));
    });
    list.replaceChildren(...(kids.length ? kids : [h("div", { class: "pal-empty" }, h("b", {}, "No matches"), `Nothing matches “${input.value}”. Try a page name like “jobs” or “vault”.`)]));
    if (shown[sel]) { input.setAttribute("aria-activedescendant", `pal-o-${sel}`); $(`#pal-o-${sel}`, list)?.scrollIntoView({ block: "nearest" }); }
    else input.removeAttribute("aria-activedescendant");
  };
  input.addEventListener("input", () => {
    const q = input.value.trim().toLowerCase();
    shown = entries.map((a, o) => ({ a, o, s: Math.max(rank(a.t, q), rank(a.hint || "", q) * 0.5) })).filter((x) => x.s > 0)
      .sort((x, y) => (x.a.g === y.a.g ? y.s - x.s || x.o - y.o : x.a.g === "Navigate" ? -1 : 1)).map((x) => x.a);
    sel = 0; draw();
  });
  input.addEventListener("keydown", (e) => {
    if (!shown.length) return;
    if (e.key === "ArrowDown") sel = (sel + 1) % shown.length; else if (e.key === "ArrowUp") sel = (sel - 1 + shown.length) % shown.length;
    else if (e.key === "Home" && e.ctrlKey) sel = 0; else if (e.key === "End" && e.ctrlKey) sel = shown.length - 1;
    else if (e.key === "Enter") { e.preventDefault(); pick(shown[sel]); return; } else return;
    e.preventDefault(); draw();
  });
  const foot = h("div", { class: "pal-foot", "aria-hidden": "true" }, h("span", {}, h("span", { class: "kbd" }, "↑"), h("span", { class: "kbd" }, "↓"), " navigate"),
    h("span", {}, h("span", { class: "kbd" }, "↵"), " open"), h("span", {}, h("span", { class: "kbd" }, "Esc"), " close"));
  close = overlay(h("div", { class: "pal", role: "dialog", "aria-modal": "true", "aria-label": "Command palette" },
    h("div", { class: "pal-bar" }, icon("search"), input, h("span", { class: "kbd" }, "Esc")), list, foot), "c pal-ov");
  draw(); input.focus();
}

// ---------- Command center ----------
const plural = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;

function peekApprovals() {
  drawer((box, close) => {
    const list = h("div", { class: "peek-list", "aria-busy": "true" }, skeleton());
    box.setAttribute("aria-label", "Top applications awaiting approval");
    box.append(
      h("div", { class: "dr-head" }, h("div", {}, h("div", { class: "eyebrow" }, "Approvals"), h("h2", {}, "Top 5 awaiting approval"),
        h("p", { class: "mute" }, "Highest fit score first. Nothing is approved here — each application still needs your explicit approval in Approvals.")),
        h("button", { class: "btn ghost icon-btn", type: "button", "aria-label": "Close", onclick: close }, icon("x"))),
      list,
      h("div", { class: "dr-foot" }, h("span", { class: "mute" }, "Approval is always one application at a time."),
        h("button", { class: "btn pri", type: "button", onclick: () => { close(); go("inbox"); } }, "Open Approvals", icon("arrowR"))));
    api("/api/applications?state=AWAITING_APPROVAL").then((rows) => {
      const best = [...rows].sort((a, b) => (b.score ?? -1) - (a.score ?? -1)).slice(0, 5);
      list.removeAttribute("aria-busy");
      list.replaceChildren(...(best.length ? best.map((a) => h("div", { class: "peek" }, ring(a.score, 40),
        h("div", { class: "peek-x" }, h("b", {}, a.title), h("span", { class: "mute" }, [a.company, a.updated_at ? `updated ${ago(a.updated_at)}` : null].filter(Boolean).join(" · "))),
        verdictTag(a.verdict),
        h("button", { class: "btn sm", type: "button", onclick: () => { close(); jobDrawer(a.job_id); } }, "Details")))
        : [empty("Nothing waiting", "Every prepared application has been handled.")]));
    }).catch((e) => { list.removeAttribute("aria-busy"); list.replaceChildren(empty("Couldn't load approvals", e.message)); });
  });
}

PAGES.home = async () => {
  const [o, ins, ap, facts, prefs, sy, ai, mailSt] = await Promise.all([api("/api/overview"), api("/api/insights"), api("/api/autopilot"), api("/api/facts"), api("/api/prefs"),
    api("/api/sync").catch(() => null), api("/api/ai/status").catch(() => null), api("/api/mail/status").catch(() => [])]);
  const top = await api("/api/jobs?limit=6&status=open&hide_excluded=true&sort=score");
  const apps = Object.fromEntries(o.applications.map((a) => [a.state, a.n]));
  const F = o.funnel || { discovered: o.jobs.open, matched: 0, ready: o.awaiting_approval, approved: 0, submitted: 0, interview: 0 };
  const cfg = { ...ap.config, interval: ap.schedule ? ap.schedule.interval_minutes : 0 };
  const last = ap.last && ap.last.result ? (() => { try { return JSON.parse(ap.last.result); } catch { return null; } })() : null;
  const sel = h("select", { "aria-label": "Autopilot schedule" }, [[0, "Off"], [60, "Every hour"], [360, "Every 6 hours"], [1440, "Daily"]].map(([v, l]) => h("option", { value: v, selected: v === cfg.interval }, l)));
  const min = h("input", { type: "number", min: 40, max: 100, value: cfg.min_score }), max = h("input", { type: "number", min: 1, max: 50, value: cfg.max_per_run });
  let auto = cfg.auto_prepare;
  const submittedV = apps.SUBMITTED_VERIFIED || 0, submittedU = apps.SUBMITTED_UNVERIFIED || 0;

  // Activation: what a new user must do before the numbers mean anything.
  const mailOn = (mailSt || []).some((m) => m.connected);
  const targetSet = (prefs.target_titles || []).length > 0 && ((prefs.locations || []).length > 0 || prefs.remote_ok) && prefs.salary_floor != null;
  const activation = [
    { t: "Upload & verify resume facts", d: o.facts.verified > 0, page: "profile", why: o.facts.verified ? `${o.facts.verified} verified` : o.facts.proposed ? `${o.facts.proposed} waiting for review` : "Import a resume to propose facts" },
    { t: "Set target role, location & salary", d: targetSet, page: "hunt", why: targetSet ? `${(prefs.target_titles || []).slice(-1)[0]} · ${(prefs.locations || []).join(", ") || "Remote"}` : "Hard filters stop off-target matches" },
    { t: "Connect AI or mailbox", d: !!(ai && ai.enabled) || mailOn, page: ai && ai.enabled ? "mail" : "ai", optional: true, why: [ai && ai.enabled ? "AI on" : null, mailOn ? "Mailbox connected" : null].filter(Boolean).join(" · ") || "Optional — CareerOS works without both" },
    { t: "Approve your first 3 tailored applications", d: F.approved >= 3, page: "inbox", why: `${Math.min(F.approved, 3)} of 3 approved` },
  ];
  const doneN = activation.filter((a) => a.d).length;
  const checklist = doneN < activation.length ? h("section", { class: "card activation", "aria-label": "Setup checklist" },
    h("div", { class: "card-h" }, h("div", {}, h("div", { class: "eyebrow" }, "Get set up"), h("h3", {}, `${doneN} of ${activation.length} done`)),
      h("div", { class: "meter good act-meter", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": String(activation.length), "aria-valuenow": String(doneN) }, h("i", { style: `width:${(doneN / activation.length) * 100}%` }))),
    h("ol", { class: "act-list" }, activation.map((a, i) => h("li", { class: "act-item" + (a.d ? " done" : "") },
      h("span", { class: "act-n" }, a.d ? icon("check") : String(i + 1)),
      h("div", { class: "act-x" }, h("b", {}, a.t, a.optional ? h("span", { class: "tag" }, "optional") : null), h("span", { class: "mute small" }, a.why)),
      a.d ? null : h("button", { class: "btn sm" + (activation.findIndex((x) => !x.d) === i ? " pri" : ""), type: "button", onclick: () => go(a.page) }, "Start", icon("arrowR")))))) : null;

  // Real /api/insights series only (days with data, oldest first).
  const days = ins.new_jobs || [], series = days.map((d) => +d.n || 0);
  let delta = null;
  if (series.length >= 3) {
    const prev = series.slice(0, -1), avg = prev.reduce((a, b) => a + b, 0) / prev.length;
    if (avg > 0) delta = { pct: Math.round(((series[series.length - 1] - avg) / avg) * 100), n: prev.length };
  }
  const lastDay = days[days.length - 1];
  const deltaChip = delta ? h("span", { class: "delta " + (delta.pct > 0 ? "up" : delta.pct < 0 ? "down" : "flat"),
    title: `New jobs on ${lastDay.day} compared with the average of the previous ${delta.n} days that had new jobs` },
    delta.pct ? icon(delta.pct > 0 ? "trendUp" : "trendDown") : null, `${delta.pct > 0 ? "+" : ""}${delta.pct}%`) : null;
  const pct = (a, b) => b ? `${Math.round((a / b) * 100)}%` : "–";
  const n = (v) => (+v || 0).toLocaleString();

  const kpis = h("div", { class: "grid g4 kpis" },
    kpiCard({ label: "Discovered", value: n(F.discovered), iconName: "jobs", extra: deltaChip, hint: "Open postings from all sources (raw, before your filters)",
      chart: spark(series, { label: series.length > 1 ? `New jobs per day over the last ${series.length} days with activity` : "Not enough history for a trend" }),
      foot: lastDay ? `${n(lastDay.n)} new on ${lastDay.day}` : "No discovery history yet", onClick: () => go("jobs") }),
    kpiCard({ label: "Matched", value: n(F.matched), iconName: "target", hint: "Strong or possible fit after your hard location/remote/salary filters",
      foot: F.discovered ? `${pct(F.matched, F.discovered)} of discovered pass your filters` : "Waiting for jobs", onClick: () => { state.jobsView = "best"; go("jobs"); } }),
    kpiCard({ label: "Ready to approve", value: n(F.ready), iconName: "inbox", tone: F.ready ? "warn" : "",
      onClick: () => go("inbox"), hint: "Tailored packs waiting for your decision",
      foot: F.ready ? h("span", { class: "row tight" }, h("i", { class: "dot warn-pulse" }), "Review in Approvals", icon("arrowR")) : "Nothing waiting" }),
    kpiCard({ label: "Submitted", value: n(F.submitted), iconName: "send", tone: F.submitted ? "" : "ghost",
      hint: "You record submissions yourself; CareerOS never submits on your behalf.",
      foot: F.submitted ? `${submittedV} confirmed · ${submittedU} unconfirmed · ${F.interview} interview${F.interview === 1 ? "" : "s"}` : "None recorded yet" }));

  const spotlight = F.ready ? h("section", { class: "spot", "aria-label": "Applications awaiting approval" },
    h("div", { class: "spot-ico" }, icon("inbox")),
    h("div", { class: "spot-x" },
      h("div", { class: "eyebrow" }, "Priority · manual approval"),
      h("h2", { class: "spot-t" }, `${plural(F.ready, "application")} ready for approval`),
      h("div", { class: "chips spot-chips" },
        h("span", { class: "chip" }, icon("file"), "Tailored resume"),
        h("span", { class: "chip", title: "Cover letters are shown only when they pass evidence checks" }, icon("file"), "Cover letter draft"),
        h("span", { class: "chip" }, icon("out"), "Apply link"),
        h("span", { class: "spot-note" }, "Prepared from your verified facts"))),
    h("div", { class: "spot-acts" },
      h("button", { class: "btn", type: "button", onclick: peekApprovals }, icon("eye"), "Peek top 5"),
      h("button", { class: "btn pri", type: "button", onclick: () => go("inbox") }, "Review now", h("span", { class: "kbd" }, "A")))) : null;

  const syncState = !sy ? null : !sy.worker.alive ? ["Worker offline", "bad"] : sy.worker.paused ? ["Paused", "warn"] : !sy.enabled ? ["Off", ""] : sy.running ? ["Syncing", "info"] : ["Live", "good"];
  const L = sy && sy.last;
  const syncCard = sy ? h("div", { class: "card tele" },
    h("div", { class: "card-h" }, h("h3", {}, h("i", { class: "dot " + (sy.enabled && sy.worker.alive && !sy.worker.paused ? "on" : "") }), "Live sync"),
      tag(syncState[0], syncState[1]), h("button", { class: "btn sm ghost", type: "button", onclick: () => go("status") }, "Console")),
    h("p", { class: "tele-line" }, sy.enabled ? `Every ${fmtDur(sy.interval_seconds)} · ${n(sy.sources.enabled)} sources on` : "Auto-sync is off.",
      sy.sources.failing ? h("span", { class: "bad-t" }, ` · ${sy.sources.failing} failing`) : null),
    L ? h("p", { class: "tele-line" }, h("b", { class: "num" }, n(L.new_today ?? L.new)), " new today · last sweep ", ago(L.finished_at)) : h("p", { class: "tele-line mute" }, "No sweep has completed yet."),
    h("dl", { class: "tele-grid" },
      h("div", {}, h("dt", {}, "Checked"), h("dd", { class: "num" }, L ? n(L.checked) : "–")),
      h("div", {}, h("dt", {}, "New"), h("dd", { class: "num" }, L ? n(L.new) : "–")),
      h("div", {}, h("dt", {}, "Updated"), h("dd", { class: "num" }, L ? n(L.updated) : "–")),
      h("div", {}, h("dt", {}, "Errors"), h("dd", { class: "num " + (L && L.errors ? "bad-t" : "") }, L ? n(L.errors) : "–"))),
    ai ? h("div", { class: "tele-row" }, h("span", { class: "row tight" }, icon("ai"), "AI engine"),
      !ai.enabled ? tag("off") : ai.ready ? tag("ready", "good") : tag("paused", "warn")) : null) : null;

  const funnelStrip = h("div", { class: "card funnel-strip", "aria-label": "Application funnel" },
    [["Discovered", F.discovered, "jobs"], ["Matched", F.matched, "jobs"], ["Ready to approve", F.ready, "inbox"], ["Submitted", F.submitted, "pipeline"], ["Interview", F.interview, "pipeline"]]
      .map(([l, v, page], i, arr) => h("button", { class: "fs-step", type: "button", onclick: () => go(page) },
        h("span", { class: "fs-l" }, l), h("b", { class: "num" }, n(v)), i ? h("span", { class: "fs-p mute num" }, pct(v, arr[i - 1][1])) : h("span", { class: "fs-p mute" }, "raw"))));

  const matchesCard = h("div", { class: "card matches" }, h("div", { class: "card-h" }, h("h3", {}, "Top matches"), h("span", { class: "mute small num" }, `${n(top.total)} within your filters`),
          h("button", { class: "btn ghost sm", type: "button", onclick: () => { state.jobsView = "best"; go("jobs"); } }, "View all", icon("arrowR"))),
          top.rows.length ? h("div", { class: "job-list" }, top.rows.map((j) => jobRow(j))) : empty("No matches within your filters yet",
            F.discovered ? "Jobs were found but none pass your location, remote and salary filters. Widen them on Job hunt." : "Add sources or start a hunt to discover jobs.",
            h("button", { class: "btn pri", onclick: () => go(F.discovered ? "hunt" : "sources") }, F.discovered ? "Adjust filters" : "Add sources")));
  const skillsCard = h("div", { class: "grid g2" },
          h("div", { class: "card" }, h("h3", {}, "In-demand skills"), ins.demand.length ? bars(ins.demand.slice(0, 8).map((d) => ({ label: d.skill + (d.have ? " ✓" : ""), value: d.jobs })), ins.demand[0].jobs) : empty("No demand data yet", "Appears once jobs are discovered.")),
          h("div", { class: "card" }, h("h3", {}, "Skill gaps to close"), ins.gaps.length ? bars(ins.gaps.map((d) => ({ label: d.skill, value: d.jobs })), ins.gaps[0].jobs, "gap") : empty("No gaps detected", "Your verified skills cover what matching jobs ask for.")));
  const autopilotCard = h("div", { class: "card" }, h("h3", {}, icon("bolt"), "Autopilot"),
          h("div", { class: "row sp" }, "Prepare packs automatically", toggle(auto, (v) => (auto = v))),
          field("Minimum fit score", min), field("Max packs per run", max), field("Schedule", sel),
          h("div", { class: "row", style: "margin-top:14px" },
            h("button", { class: "btn", onclick: () => act(() => put("/api/autopilot", { min_score: +min.value, max_per_run: +max.value, auto_prepare: auto, interval_minutes: +sel.value }), "Autopilot settings saved") }, "Save"),
            h("button", { class: "btn pri", "data-autopilot": "", onclick: runAutopilot }, "Run now")),
          last ? h("p", { class: "mute" }, `Last run ${ago(ap.last.finished_at)}: ${last.prepared?.length || 0} prepared, ${last.failed?.length || 0} need attention`
            + (last.skipped_company_cap ? `, ${last.skipped_company_cap} skipped (one active application per company)` : "") + ".") : null,
          h("p", { class: "mute small" }, "Autopilot never approves, sends or submits. At most one active application per company."));

  // Personal layout: sections in the user's order; hidden cards are simply not rendered.
  const show = (id, node) => (Prefs.homeShown(id) ? node : null);
  const col = (...nodes) => { const kids = nodes.filter(Boolean); return kids.length ? h("div", { class: "grid", style: "align-content:start" }, kids) : null; };
  const left = col(show("matches", matchesCard), show("skills", skillsCard)), right = col(show("sync", syncCard), show("autopilot", autopilotCard));
  const sections = {
    spotlight: show("spotlight", spotlight), checklist: show("checklist", checklist), kpis: show("kpis", kpis), funnel: show("funnel", funnelStrip),
    workbench: left && right ? h("div", { class: "grid g21", style: "margin-top:16px" }, left, right) : left || right ? h("div", { style: "margin-top:16px" }, left || right) : null,
  };
  const body = Prefs.homeOrder().map((id) => sections[id]).filter(Boolean);
  return h("div", { class: "home" },
    pageHead("Command center", `Welcome back, ${whoName()}. Autopilot finds, scores and prepares — you approve.`,
      h("button", { class: "btn ghost sm", type: "button", onclick: customizeHome, title: "Show, hide and reorder these cards" }, icon("layers"), "Customize")),
    ...(body.length ? body : [empty("Every card is hidden", "Choose what to show on your Command center.", h("button", { class: "btn pri", type: "button", onclick: customizeHome }, "Customize layout"))]));
};

const HOME_LABELS = { spotlight: "Priority banner", checklist: "Setup checklist", kpis: "KPI cards", funnel: "Funnel strip", workbench: "Workbench (two columns)",
  matches: "Top matches", skills: "Skills in demand & gaps", sync: "Live sync telemetry", autopilot: "Autopilot controls" };
const HOME_WORKBENCH = ["matches", "skills", "sync", "autopilot"];
// Show/hide and reorder Command center sections. Used in the Customize drawer and on Appearance & device.
function homeLayoutEditor() {
  const box = h("div", { class: "lay-ed" });
  let focusK = null;
  const tog = (id) => {
    const hidden = Prefs.get("homeHidden");
    const sw = toggle(!hidden.includes(id), (on) => { focusK = `${id}:sw`; Prefs.set({ homeHidden: on ? Prefs.get("homeHidden").filter((x) => x !== id) : [...Prefs.get("homeHidden"), id] }); });
    sw.setAttribute("aria-label", `Show ${HOME_LABELS[id]}`); sw.dataset.k = `${id}:sw`;
    return sw;
  };
  const paint = () => {
    const order = Prefs.homeOrder();
    const move = (i, d) => { const o = [...order], j = i + d; [o[i], o[j]] = [o[j], o[i]]; focusK = `${order[i]}:${d}`; Prefs.set({ homeOrder: o }); };
    box.replaceChildren(h("ol", { class: "lay-list" }, order.map((id, i) => h("li", { class: "lay-item" + (id !== "workbench" && !Prefs.homeShown(id) ? " off" : "") },
      h("div", { class: "lay-move" },
        h("button", { class: "btn ghost sm icon-btn", type: "button", "data-k": `${id}:-1`, disabled: i === 0, "aria-label": `Move ${HOME_LABELS[id]} up`, onclick: () => move(i, -1) }, icon("arrowUp")),
        h("button", { class: "btn ghost sm icon-btn", type: "button", "data-k": `${id}:1`, disabled: i === order.length - 1, "aria-label": `Move ${HOME_LABELS[id]} down`, onclick: () => move(i, 1) }, icon("arrowDown"))),
      h("div", { class: "lay-x" }, h("b", {}, HOME_LABELS[id]),
        id === "workbench" ? h("div", { class: "lay-sub" }, HOME_WORKBENCH.map((c) => { const sw = tog(c); return h("label", { class: "lay-c" + (Prefs.homeShown(c) ? "" : " off"), onclick: (e) => { if (!e.target.closest(".sw")) sw.click(); } }, sw, h("span", {}, HOME_LABELS[c])); })) : null),
      id === "workbench" ? null : tog(id)))),
      Prefs.atDefaults(Prefs.GROUPS.home) ? null : h("button", { class: "btn ghost sm", type: "button", style: "margin-top:8px", onclick: () => Prefs.resetKeys(Prefs.GROUPS.home) }, icon("reset"), "Restore default layout"));
    if (focusK) { const k = focusK; focusK = null; const [id, d] = k.split(":"); const b = box.querySelector(`[data-k="${k}"]`) || box.querySelector(`[data-k="${id}:${-d}"]`); if (b && !b.disabled) b.focus(); }
  };
  paint();
  const off = Prefs.on(() => { if (!box.isConnected) { off(); return; } paint(); });
  return box;
}
function customizeHome() {
  drawer((box, close) => box.append(h("h2", { style: "margin:0 0 4px" }, "Customize Command center"),
    h("p", { class: "mute" }, "Show, hide and reorder sections. Changes apply instantly and sync to your account."), homeLayoutEditor(),
    h("p", { class: "mute small", style: "margin-top:12px" }, "More personalisation (navigation, identity, jobs list, matching weights) lives in ", h("a", { href: "#mysettings", onclick: (e) => { e.preventDefault(); close(); go("mysettings"); } }, "Appearance & device"), ".")));
}
// Re-render the Command center when its layout changes (from the drawer, settings or another device).
let homeSig = "", homeT = null;
Prefs.on(() => {
  const sig = JSON.stringify([Prefs.get("homeOrder"), Prefs.get("homeHidden"), Prefs.get("displayName"), Prefs.get("maskIdentity")]);
  if (sig === homeSig) return;
  homeSig = sig;
  if (state.page !== "home" || !$("#page")) return;
  clearTimeout(homeT);
  homeT = setTimeout(() => PAGES.home().then((v) => { if (state.page === "home") $("#page").replaceChildren(v); }).catch(() => {}), 250);
});

// ---------- Match breakdown (shared by rows, inspector and approvals) ----------
const MATCH_PARTS = [["skills", "Skills"], ["experience", "Experience"], ["location", "Location"], ["salary", "Salary"], ["freshness", "Freshness"], ["title", "Title"]];
function matchTooltip(m) {
  if (!m) return "Not scored yet";
  const parts = MATCH_PARTS.filter(([k]) => m[k] != null).map(([k, l]) => `${l} ${m[k]}%`);
  const miss = (m.missing_skills || []).slice(0, 6);
  return [parts.join(" · "), miss.length ? `Missing: ${miss.join(", ")}` : "", (m.hard_fail || []).length ? `Blocked: ${m.hard_fail.join("; ")}` : "",
    (m.needs_check || []).length ? `Check: ${m.needs_check.join("; ")}` : ""].filter(Boolean).join("\n");
}
function matchBars(m) {
  if (!m) return h("p", { class: "mute" }, "This job has not been scored yet.");
  return h("div", { class: "mbars" }, MATCH_PARTS.map(([k, l]) => h("div", { class: "mbar" + (m[k] == null ? " na" : "") },
    h("span", { class: "mbar-l" }, l),
    h("div", { class: "meter " + (m[k] == null ? "" : m[k] >= 70 ? "good" : m[k] >= 40 ? "warn" : "bad") }, h("i", { style: `width:${m[k] == null ? 0 : Math.max(2, m[k])}%` })),
    h("span", { class: "mbar-v num" }, m[k] == null ? "n/a" : `${m[k]}%`))));
}
function salaryText(j) {
  const v = j.salary_max || j.salary_min;
  if (!v) return null;
  try { return new Intl.NumberFormat(undefined, { style: "currency", currency: j.salary_currency || "USD", notation: "compact", maximumFractionDigits: 1 }).format(v); } catch { return `${v} ${j.salary_currency || ""}`; }
}
async function approveApp(appId, label) {
  if (!(await confirmBox(`Approve the tailored application for ${label}? You still apply on the employer's page yourself.`, "Approve"))) return false;
  return !!(await act(() => post(`/api/applications/${appId}/transition`, { to: "APPROVED", note: "approved by user" }), "Approved"));
}
async function approveTopN() {
  const v = await modal("Review top matches", [{ label: "How many applications to review now?", type: "number", value: "3" }], "Open review deck");
  if (!v) return;
  state.reviewDeck = Math.max(1, Math.min(20, +v[0] || 3));
  go("inbox");
}
async function addJobFromUrl() {
  const v = await modal("Add a job from its link", [{ label: "Job posting URL", placeholder: "https://job-boards.greenhouse.io/company/jobs/123" }], "Import");
  if (!v || !v[0]) return;
  const r = await act(() => post("/api/jobs/import", { url: v[0] }));
  if (r) { toast(`Added "${r.title}" — fit ${r.score ?? "–"} (${r.verdict || "unscored"})`); jobDrawer(r.job_id); }
}

function jobRow(j, opts = {}) {
  const title = ATTRIBUTION_SOURCES[j.provider] && j.url && !opts.compact
    ? h("a", { href: j.url, target: "_blank", rel: "noopener noreferrer", class: "job-link", onclick: (e) => e.stopPropagation() }, j.title)
    : h("span", {}, j.title);
  const fresh = j.first_seen_at && Date.now() - new Date(j.first_seen_at) < 86400000;
  const remote = j.remote === 1 || j.remote === true, sal = salaryText(j), m = j.match_summary;
  const open = opts.onOpen || (() => jobDrawer(j.id));
  const acts = [];
  if (j.app_state === "AWAITING_APPROVAL" && j.app_id && canWrite()) acts.push(h("button", { class: "btn sm good", type: "button", "aria-label": `Approve ${j.title}`,
    onclick: async (e) => { e.stopPropagation(); if (await approveApp(j.app_id, `${j.title} at ${j.company}`)) (opts.onChange || refresh)(); } }, icon("check"), "Approve"));
  acts.push(h("button", { class: "btn sm", type: "button", "aria-label": `Review ${j.title}`, onclick: (e) => { e.stopPropagation(); open(); } }, icon("eye"), "Review"));
  if (!j.app_state && canWrite()) acts.push(h("button", { class: "btn sm", type: "button", title: "Prepare a tailored resume pack. It waits for your approval.",
    onclick: async (e) => { e.stopPropagation(); const r = await act(() => post(`/api/jobs/${j.id}/prepare`), "Application pack prepared"); if (r) (opts.onChange || (() => go("inbox")))(); } }, icon("spark"), "Tailor"));
  return h("div", { class: "job" + (opts.selected ? " sel" : ""), tabindex: opts.compact ? "0" : null, "data-id": j.id, onclick: open,
    onkeydown: opts.compact ? (e) => { if (e.key === "Enter") open(); } : null },
    monogram(j.company, 34), h("span", { class: "ring-tip", title: matchTooltip(m) }, ring(j.score, 42)),
    h("div", { class: "x" }, h("div", { class: "t" }, title, fresh ? h("span", { class: "tag brand new" }, "new") : null),
      h("div", { class: "m" }, [j.company, ATTRIBUTION_SOURCES[j.provider] || j.provider, j.first_seen_at ? `seen ${ago(j.first_seen_at)}` : null].filter(Boolean).join(" · ")),
      h("div", { class: "chips job-chips" }, j.location ? h("span", { class: "chip loc" }, icon("pin"), j.location) : null, remote ? tag("remote", "info") : null,
        sal ? h("span", { class: "chip num" }, icon("coin"), sal) : null, m && (m.hard_fail || []).length ? tag("filtered out", "bad") : null)),
    h("div", { class: "job-side" }, verdictTag(j.verdict), j.app_state ? tag(j.app_state.replaceAll("_", " ").toLowerCase(), stateKind(j.app_state)) : null),
    opts.compact ? null : h("div", { class: "job-acts" }, acts));
}

// Line diff (LCS) between the base resume and the tailored one; both are real stored resumes.
function lineDiff(a, b) {
  const A = a.split("\n"), B = b.split("\n");
  if (A.length * B.length > 250000) return B.map((t) => ({ t, k: "same" }));
  const dp = Array.from({ length: A.length + 1 }, () => new Uint16Array(B.length + 1));
  for (let i = A.length - 1; i >= 0; i--) for (let k = B.length - 1; k >= 0; k--) dp[i][k] = A[i] === B[k] ? dp[i + 1][k + 1] + 1 : Math.max(dp[i + 1][k], dp[i][k + 1]);
  const out = []; let i = 0, k = 0;
  while (i < A.length && k < B.length) {
    if (A[i] === B[k]) { out.push({ t: A[i], k: "same" }); i++; k++; }
    else if (dp[i + 1][k] >= dp[i][k + 1]) out.push({ t: A[i++], k: "del" });
    else out.push({ t: B[k++], k: "add" });
  }
  while (i < A.length) out.push({ t: A[i++], k: "del" });
  while (k < B.length) out.push({ t: B[k++], k: "add" });
  return out;
}

// Job inspector: used both by the Jobs master-detail pane and by the slide-over drawer.
async function jobDetail(id, opts = {}) {
  const [d, cov, facts] = await Promise.all([api(`/api/jobs/${id}`), api(`/api/jobs/${id}/coverage`), api("/api/facts?status=verified").catch(() => [])]);
  const j = d.job, bd = d.score ? d.score.breakdown : null, m = bd && bd.summary, app = d.application;
  const reload = opts.onChange || (() => {});
  const factBy = Object.fromEntries(facts.filter((f) => f.kind === "skill").map((f) => [String(f.subject).toLowerCase(), f]));
  const tabs = ["Overview", "Match", "Resume", "Cover letter", "Description"];
  const panes = {}, tabBtns = [];
  const body = h("div", { class: "insp-body" });
  const show = (name) => { tabBtns.forEach((b) => { const on = b.dataset.t === name; b.classList.toggle("on", on); b.setAttribute("aria-selected", String(on)); }); body.replaceChildren(panes[name]()); };
  const transition = async (to, msg) => { if (await act(() => post(`/api/applications/${app.id}/transition`, { to, note: `${msg} in job inspector` }), msg)) reload(); };
  const actions = h("div", { class: "insp-acts" },
    app && app.state === "AWAITING_APPROVAL" && canWrite() ? [
      h("button", { class: "btn good", type: "button", onclick: async () => { if (await approveApp(app.id, `${j.title} at ${j.company}`)) reload(); } }, icon("check"), "Approve", h("span", { class: "kbd" }, "A")),
      h("button", { class: "btn", type: "button", onclick: () => transition("WITHDRAWN", "Rejected") }, icon("x"), "Reject"),
      h("button", { class: "btn ghost", type: "button", onclick: () => transition("SKIPPED", "Skipped") }, "Skip")]
      : app ? tag(app.state.replaceAll("_", " ").toLowerCase(), stateKind(app.state))
        : canWrite() ? h("button", { class: "btn pri", type: "button", onclick: async () => { if (await act(() => post(`/api/jobs/${id}/prepare`), "Application pack prepared — waiting for your approval")) reload(); } }, icon("bolt"), "Prepare tailored pack") : null,
    safeUrl(j.apply_url || j.url) ? h("a", { class: "btn", href: j.apply_url || j.url, target: "_blank", rel: "noopener noreferrer" }, icon("out"), "Apply link") : null,
    h("button", { class: "btn ghost", type: "button", onclick: () => { state.studioJob = { id: j.id, title: j.title, company: j.company }; go("studio"); } }, icon("studio"), "Edit in Studio"));
  panes.Overview = () => h("div", {},
    h("div", { class: "chips" }, verdictTag(d.score?.verdict), j.location ? h("span", { class: "chip" }, icon("pin"), j.location) : null,
      j.remote ? tag("remote", "info") : null, salaryText(j) ? h("span", { class: "chip num" }, icon("coin"), salaryText(j)) : null, tag(j.provider), tag(j.status, j.status === "open" ? "good" : "warn")),
    m && (m.hard_fail || []).length ? h("div", { class: "warnbox" }, h("b", {}, "Filtered out by your hard constraints: "), m.hard_fail.join("; ")) : null,
    m && (m.needs_check || []).length ? h("div", { class: "notebox" }, h("b", {}, "Check before applying: "), m.needs_check.join("; ")) : null,
    j.injection_flags && j.injection_flags !== "[]" ? h("div", { class: "warnbox" }, "This posting contains text that looks like instructions to an AI. It is ignored.") : null,
    h("h4", {}, "Match breakdown"), matchBars(m),
    h("h4", {}, "Verified-fact citations"),
    cov.covered.length ? h("ul", { class: "cites" }, cov.covered.map((s) => { const f = factBy[String(s).toLowerCase()];
      return h("li", {}, icon("shield"), h("b", {}, s), h("span", { class: "mute" }, f ? ` · verified fact #${f.id}${f.evidence_count ? ` · ${plural(f.evidence_count, "evidence quote")}` : ""}` : " · verified skill")); }))
      : empty("No verified skills cited", "Verify facts on Profile so CareerOS can cite them.", h("button", { class: "btn sm", onclick: () => go("profile") }, "Verify facts")),
    cov.missing.length ? h("div", { style: "margin-top:8px" }, h("span", { class: "mute small" }, "Asked for but not in your verified facts: "), h("div", { class: "chips" }, cov.missing.map((s) => tag(s, "warn")))) : null);
  panes.Match = () => h("div", {}, matchBars(m),
    bd ? h("div", { class: "mreasons" }, bd.parts.map((p) => h("div", { class: "row sp" }, h("span", {}, p.component), h("span", { class: "mute" }, p.reason))),
      bd.gates.length ? h("div", { class: "chips", style: "margin-top:8px" }, bd.gates.map((g) => tag(`${g.gate}: ${g.state}`, g.state === "fail" ? "bad" : "warn"))) : null) : null,
    canWrite() ? h("button", { class: "btn sm", style: "margin-top:10px", onclick: async () => { if (await act(() => post(`/api/jobs/${id}/analyze`), "AI analysis updated")) reload(); } }, icon("ai"), "Analyze with AI") : null,
    d.analysis ? h("p", { class: "mute" }, d.analysis.analysis.summary || "") : null);
  let pack = null;
  const loadPack = async () => pack || (pack = app ? await api(`/api/applications/${app.id}/pack`).catch(() => null) : null);
  panes.Resume = () => {
    const box = h("div", {}, skeleton());
    (async () => {
      const p = await loadPack();
      if (!p || !p.resume_text) return box.replaceChildren(empty("No tailored resume yet", "Prepare a pack to build a resume from your verified facts.", canWrite() && !app ? h("button", { class: "btn pri sm", onclick: async () => { if (await act(() => post(`/api/jobs/${id}/prepare`), "Application pack prepared")) reload(); } }, "Prepare pack") : null));
      const list = await api("/api/resumes").catch(() => []);
      const base = list.find((r) => !r.job_id && r.id !== p.resume_id);
      const baseText = base ? (await api(`/api/resumes/${base.id}`).catch(() => null))?.text : null;
      const rows = baseText ? lineDiff(baseText, p.resume_text) : p.resume_text.split("\n").map((t) => ({ t, k: "same" }));
      const adds = rows.filter((r) => r.k === "add").length, dels = rows.filter((r) => r.k === "del").length;
      box.replaceChildren(h("div", {}, h("div", { class: "row sp" }, h("span", { class: "mute small" }, baseText ? `Compared with “${base.title}”` : "No base resume saved — showing the tailored version"),
        baseText ? h("span", { class: "num small" }, h("span", { class: "good-t" }, `+${adds}`), " ", h("span", { class: "bad-t" }, `−${dels}`)) : null),
        h("pre", { class: "diff" }, rows.map((r) => h("div", { class: "dl " + r.k }, h("span", { class: "dm", "aria-hidden": "true" }, r.k === "add" ? "+" : r.k === "del" ? "−" : " "), r.t || " "))),
        p.resume_valid ? null : h("div", { class: "warnbox" }, "This resume no longer passes evidence validation. Re-prepare it before approving.")));
    })();
    return box;
  };
  panes["Cover letter"] = () => {
    const box = h("div", {}, skeleton());
    loadPack().then((p) => box.replaceChildren(p && p.cover_letter_text
      ? h("div", {}, h("pre", { class: "rt" }, p.cover_letter_text), h("div", { class: "row" }, h("button", { class: "btn sm", onclick: () => copy(p.cover_letter_text) }, icon("copy"), "Copy")))
      : empty("No cover letter draft", app ? "Only drafts that pass evidence checks are shown." : "Prepare a pack to draft one from your verified facts.")));
    return box;
  };
  panes.Description = () => h("pre", { class: "rt" }, (j.description || "").slice(0, 8000));
  const root = h("div", { class: "insp" },
    h("div", { class: "insp-head" }, monogram(j.company, 40), h("div", { class: "insp-t" }, h("h2", {}, j.title), h("div", { class: "mute" }, [j.company, j.location].filter(Boolean).join(" · "))),
      h("span", { title: matchTooltip(m) }, ring(d.score ? d.score.score : null, 56)), opts.close ? h("button", { class: "btn ghost icon-btn", "aria-label": "Close", onclick: opts.close }, icon("x")) : null),
    actions,
    h("div", { class: "seg tabs", role: "tablist" }, tabs.map((t) => { const b = h("button", { type: "button", role: "tab", "data-t": t, onclick: () => show(t) }, t); tabBtns.push(b); return b; })),
    body);
  show("Overview");
  root.approve = app && app.state === "AWAITING_APPROVAL" ? () => approveApp(app.id, `${j.title} at ${j.company}`).then((ok) => ok && reload()) : null;
  return root;
}

async function jobDrawer(id) {
  drawer((box, close) => {
    box.classList.add("wide"); box.append(skeleton());
    jobDetail(id, { close, onChange: () => { close(); refresh(); } }).then((el) => box.replaceChildren(el)).catch((e) => box.replaceChildren(empty("Couldn't load this job", e.message)));
  });
}

// ---------- Jobs ----------
const JOB_VIEWS = {
  best: { name: "Best matches", f: { status: "open", hide: true, sort: "score" } },
  new: { name: "New · 24h", f: { status: "open", hide: true, since: 24, sort: "newest" } },
  remote: { name: "Remote", f: { status: "open", hide: true, remote: true, sort: "score" } },
  ready: { name: "Ready to approve", f: { status: "open", verdict: "", ready: true, sort: "score" } },
  all: { name: "All discovered", f: { status: "", hide: false, sort: "newest" } },
};
PAGES.jobs = async () => {
  let PAGE = Prefs.get("jobsPageSize");
  // Saved views live in personal preferences (synced). Views saved by older versions in this browser are carried over once.
  if (!Object.keys(Prefs.get("jobViews")).length) {
    try { const legacy = Prefs.sanitizeViews(JSON.parse(localStorage.getItem("careeros.jobViews") || "{}")); if (Object.keys(legacy).length) Prefs.set({ jobViews: legacy }); } catch { /* unreadable legacy views are ignored, not deleted */ }
  }
  const saved = { ...Prefs.get("jobViews") }, saveViews = () => Prefs.set({ jobViews: saved });
  const views = { ...JOB_VIEWS, ...saved };
  let viewId = state.jobsView && views[state.jobsView] ? state.jobsView : views[Prefs.get("jobsView")] ? Prefs.get("jobsView") : "best"; state.jobsView = null;
  let f = { q: "", verdict: "", provider: "", since: 0, remote: false, hide: true, status: "open", sort: "score", ...views[viewId].f };
  if (Prefs.get("jobsSort")) f.sort = Prefs.get("jobsSort");
  let off = 0, rows = [], selId = null, detail = null;
  const provs = await api("/api/jobs/providers").catch(() => []);
  const q = h("input", { class: "fb-q", type: "search", placeholder: "Search title, company, skill…", "aria-label": "Search jobs", value: f.q || "" });
  const sel = (opts, key, label) => { const el = h("select", { class: "fb-sel", "aria-label": label }, opts.map(([v, l]) => h("option", { value: v, selected: String(f[key] ?? "") === String(v) }, l)));
    el.onchange = () => { f[key] = el.value; viewId = null; load(true); }; return el; };
  const chip = (label, key, val = true) => { const b = h("button", { class: "fchip", type: "button", "aria-pressed": "false" }, label);
    const paint = () => { const on = f[key] === val || (val === true && f[key] === true); b.classList.toggle("on", !!on); b.setAttribute("aria-pressed", String(!!on)); };
    b.onclick = () => { f[key] = f[key] === val ? (val === true ? false : "") : val; viewId = null; paint(); load(true); }; b.paint = paint; paint(); return b; };
  const CHIP_DEFS = { strong: ["Strong fit", "verdict", "strong"], remote: ["Remote", "remote"], new: ["New 24h", "since", 24], hide: ["Hide filtered-out", "hide"] };
  const chips = Prefs.get("jobsChips").map((id) => chip(...CHIP_DEFS[id]));
  const more = h("div", { class: "fb-more" },
    sel([["open", "Open"], ["", "Any status"], ["stale", "Stale"], ["closed", "Closed / archived"]], "status", "Status"),
    sel([["", "Any source"], ...provs.map((p) => [p.provider, `${ATTRIBUTION_SOURCES[p.provider] || p.provider} (${(+p.n).toLocaleString()})`])], "provider", "Source"),
    sel([["score", "Best fit"], ["newest", "Newest"], ["company", "Company A–Z"]], "sort", "Sort"));
  const viewBar = h("div", { class: "views", role: "tablist", "aria-label": "Saved views" });
  const paintViews = () => viewBar.replaceChildren(...Object.entries(views).map(([id, v]) => h("button", { type: "button", role: "tab", class: "view" + (id === viewId ? " on" : ""), "aria-selected": String(id === viewId),
    onclick: () => { viewId = id; f = { q: "", verdict: "", provider: "", since: 0, remote: false, hide: false, status: "open", sort: "score", ...v.f }; q.value = f.q || ""; chips.forEach((c) => c.paint()); load(true); } },
    v.name, saved[id] ? h("span", { class: "view-x", role: "button", "aria-label": `Delete view ${v.name}`, onclick: (e) => { e.stopPropagation(); delete saved[id]; delete views[id]; saveViews(); if (viewId === id) viewId = null; paintViews(); } }, "×") : null)),
    h("button", { class: "view add", type: "button", onclick: async () => { const v = await modal("Save current filters as a view", [{ label: "View name", value: "" }], "Save view"); if (!v || !v[0].trim()) return;
      const id = "v" + Date.now().toString(36); saved[id] = views[id] = { name: v[0].trim().slice(0, 40), f: { ...f } }; saveViews(); viewId = id; paintViews(); } }, icon("plus"), "Save view"));
  const list = h("div", { class: "md-list", role: "listbox", "aria-label": "Jobs" }), pane = h("div", { class: "md-pane", "aria-live": "polite" });
  const count = h("span", { class: "mute small num" }), pager = h("div", { class: "pager" });
  const qs = () => new URLSearchParams({ q: f.q || "", verdict: f.verdict || "", status: f.status || "", provider: f.provider || "", since_hours: f.since || 0, sort: f.sort || "score",
    remote: f.remote ? "1" : "", hide_excluded: f.hide ? "true" : "false" }).toString();
  const open = async (id) => {
    selId = id; list.querySelectorAll(".job").forEach((el) => el.classList.toggle("sel", +el.dataset.id === id));
    if (window.matchMedia("(max-width: 1024px)").matches) return jobDrawer(id);
    pane.replaceChildren(skeleton());
    try { detail = await jobDetail(id, { onChange: () => load(false, true) }); if (selId === id) pane.replaceChildren(detail); }
    catch (e) { pane.replaceChildren(empty("Couldn't load this job", e.message)); }
  };
  const load = async (reset, keepSel) => {
    if (reset) off = 0;
    paintViews();
    const r = await api(`/api/jobs?limit=${PAGE}&offset=${off}&${qs()}`);
    rows = f.ready ? r.rows.filter((j) => j.app_state === "AWAITING_APPROVAL") : r.rows;
    list.replaceChildren(...(rows.length ? rows.map((j) => jobRow(j, { compact: true, selected: j.id === selId, onOpen: () => open(j.id), onChange: () => load(false, true) }))
      : [empty("No jobs match these filters", f.hide ? "Your hard filters (location, remote, salary) hide some jobs. Try “All discovered”." : "Try a broader search or add sources.",
        h("button", { class: "btn sm", onclick: () => { viewId = "all"; f = { ...f, ...JOB_VIEWS.all.f, q: "", verdict: "", remote: false, since: 0 }; q.value = ""; chips.forEach((c) => c.paint()); load(true); } }, "Show all discovered"))]));
    const from = r.total ? off + 1 : 0, to = Math.min(off + PAGE, r.total);
    count.textContent = `${from.toLocaleString()}–${to.toLocaleString()} of ${r.total.toLocaleString()}`;
    pager.replaceChildren(h("button", { class: "btn sm", disabled: off === 0, onclick: () => { off = Math.max(0, off - PAGE); load(false); list.scrollTop = 0; } }, "Previous"),
      h("span", { class: "mute small num" }, `Page ${Math.floor(off / PAGE) + 1} of ${Math.max(1, Math.ceil(r.total / PAGE)).toLocaleString()}`),
      h("button", { class: "btn sm", disabled: off + PAGE >= r.total, onclick: () => { off += PAGE; load(false); list.scrollTop = 0; } }, "Next"));
    if (keepSel && selId) open(selId);
    else if (rows.length && !window.matchMedia("(max-width: 1024px)").matches) open(rows[0].id);
    else if (!rows.length) pane.replaceChildren(empty("Select a job", "Details, match breakdown and tailored documents appear here."));
  };
  let t; q.addEventListener("input", () => { clearTimeout(t); t = setTimeout(() => { f.q = q.value; viewId = null; load(true); }, 250); });
  list.addEventListener("keydown", (e) => {
    if (!/^[jkJK]$/.test(e.key) && e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const i = rows.findIndex((r) => r.id === selId), next = rows[Math.max(0, Math.min(rows.length - 1, i + (/[jJ]|ArrowDown/.test(e.key) ? 1 : -1)))];
    if (next) { open(next.id); list.querySelector(`[data-id="${next.id}"]`)?.focus(); }
  });
  await load(true);
  state.onLive = () => { if (off === 0) load(false, true).catch(() => {}); };
  const fromText = async () => {
    const v = await modal("Paste a job description", [{ label: "Job title" }, { label: "Company" }, { label: "Location (optional)" },
      { label: "Link to apply (optional)", placeholder: "https://…" }, { label: "Full job description", type: "textarea" }], "Add job");
    if (!v) return;
    const r = await act(() => post("/api/jobs/import", { title: v[0], company: v[1], location: v[2], url: v[3], description: v[4] }));
    if (r) { toast(`Added "${r.title}" — fit ${r.score ?? "–"}`); await load(true); open(r.job_id); }
  };
  return h("div", { class: "jobs-page" }, pageHead("Jobs", "Every discovered posting, scored against your verified facts and filtered by your hard constraints.",
    h("button", { class: "btn pri", onclick: addJobFromUrl }, icon("plus"), "Add from link"), h("button", { class: "btn", onclick: fromText }, "Paste description"),
    h("button", { class: "btn ghost", onclick: () => download("/api/export/jobs.csv", "jobs.csv") }, icon("download"), "CSV"),
    canWrite() ? h("button", { class: "btn ghost", onclick: () => act(() => post("/api/jobs/rescore"), "Rescored").then(() => load(true)) }, icon("refresh"), "Rescore") : null),
    viewBar,
    h("div", { class: "filterbar" }, h("div", { class: "inp-ic fb-search" }, icon("search"), q), h("div", { class: "fchips" }, chips), more),
    h("div", { class: "md" }, h("div", { class: "md-left card" }, h("div", { class: "md-head" }, count,
      h("select", { class: "fb-sel sm", "aria-label": "Jobs per page", onchange: (e) => { PAGE = +e.target.value; Prefs.set({ jobsPageSize: PAGE }); load(true); } },
        [10, 25, 50, 100].map((n) => h("option", { value: n, selected: n === PAGE }, `${n} / page`))),
      h("span", { class: "mute small" }, h("span", { class: "kbd" }, "J"), h("span", { class: "kbd" }, "K"), " navigate")), list, pager), pane));
};

// ---------- Job hunt ----------
PAGES.hunt = async () => {
  const st = await api("/api/hunt"), p = st.prefs || {};
  const f = {
    companies: h("textarea", { id: "hunt-companies", class: "raw-ta", style: "min-height:110px", "aria-label": "Companies, one per line", placeholder: "One per line or comma-separated: names or careers URLs\nAirbnb\nGitLab\nhttps://www.figma.com/careers/" }),
    role: h("input", { id: "hunt-role", placeholder: "e.g. Generative AI Engineer", value: (p.target_titles || []).slice(-1)[0] || "" }),
    location: h("input", { id: "hunt-location", placeholder: "e.g. India (blank = anywhere)", value: (p.locations || []).slice(-1)[0] || "" }),
    years: h("input", { id: "hunt-years", type: "number", min: 0, max: 60, step: 0.5, placeholder: "e.g. 1.5", value: p.experience_years ?? "", inputmode: "decimal", "aria-describedby": "hunt-years-msg" }),
    salary: h("input", { id: "hunt-salary", type: "number", min: 0, placeholder: "Minimum per year, e.g. 1200000", value: p.salary_floor ?? "", inputmode: "numeric", "aria-describedby": "hunt-salary-msg" }),
    ccy: h("select", { id: "hunt-ccy" }, ["INR", "USD", "EUR", "GBP", "CAD", "AUD", "SGD", "AED", "JPY", "CHF"].map((c) => h("option", { value: c, selected: c === (p.salary_currency || "INR") }, c))),
  };

  // Companies: chip mode and raw mode both serialise into f.companies.value, which is exactly what is POSTed.
  let chips = [], raw = false;
  const chipList = h("span", { class: "chipin-list" }), count = h("span", { class: "mute small num" });
  const entry = h("input", { class: "chipin-in", type: "text", "aria-label": "Add a company name or careers URL", placeholder: "Type a company or careers URL, then Enter" });
  const chipBox = h("div", { class: "chipin", onclick: (e) => { if (e.target === chipBox || e.target === chipList) entry.focus(); } }, chipList, entry);
  const split = (text) => String(text).split(/[\n,;]+/).map((s) => s.trim()).filter(Boolean);
  const paintChips = () => {
    chipList.replaceChildren(...chips.map((c, i) => h("span", { class: "cchip", title: c }, h("span", { class: "cchip-t" }, c),
      h("button", { class: "cchip-x", type: "button", "aria-label": `Remove ${c}`, onclick: (e) => { e.stopPropagation(); chips.splice(i, 1); paintChips(); entry.focus(); } }, icon("x")))));
    if (!raw) f.companies.value = chips.join("\n");
    const n = raw ? split(f.companies.value).length : chips.length;
    count.textContent = n ? plural(n, "company", "companies") : "Optional";
  };
  const addChips = (text) => { split(text).forEach((v) => { if (!chips.some((c) => c.toLowerCase() === v.toLowerCase())) chips.push(v); }); paintChips(); };
  const commitEntry = () => { if (entry.value.trim()) { addChips(entry.value); entry.value = ""; } };
  entry.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === ",") { e.preventDefault(); commitEntry(); }
    else if (e.key === "Backspace" && !entry.value && chips.length) { chips.pop(); paintChips(); }
  });
  entry.addEventListener("paste", (e) => { const t = e.clipboardData && e.clipboardData.getData("text"); if (t && /[\n,]/.test(t)) { e.preventDefault(); addChips(entry.value + t); entry.value = ""; } });
  entry.addEventListener("blur", commitEntry);
  f.companies.addEventListener("input", paintChips);
  const modeBtns = [["chips", "tags", "Chips"], ["raw", "list", "Raw text"]].map(([m, i, l]) => h("button", { type: "button", "aria-pressed": String((m === "raw") === raw),
    class: (m === "raw") === raw ? "on" : "", onclick: () => setMode(m === "raw") }, icon(i), l));
  const setMode = (toRaw) => {
    if (toRaw === raw) return;
    if (toRaw) { commitEntry(); f.companies.value = chips.join("\n"); } else { chips = []; addChips(f.companies.value); }
    raw = toRaw; chipBox.hidden = raw; f.companies.hidden = !raw;
    modeBtns.forEach((b, n) => { const on = (n === 1) === raw; b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); });
    paintChips(); (raw ? f.companies : entry).focus();
  };
  f.companies.hidden = true;
  const suggest = [["Airbnb", "Airbnb"], ["GitLab", "GitLab"], ["Figma careers URL", "https://www.figma.com/careers/"]].map(([l, v]) =>
    h("button", { class: "sugg-chip", type: "button", title: `Add ${v}`, onclick: () => {
      if (raw) { f.companies.value = [f.companies.value.trim(), v].filter(Boolean).join("\n"); paintChips(); } else addChips(v);
    } }, icon("plus"), l));
  paintChips();

  const withIcon = (name, input) => h("div", { class: "inp-ic" }, icon(name), input);
  // Quick chips set an explicit location mode so "Anywhere" clears older place filters instead of silently keeping them.
  let locMode = "replace";
  const QUICK = [["India", "India", "replace"], ["Remote", "Remote", "replace"], ["India or Remote", "India", "replace+remote"], ["Anywhere", "", "anywhere"]];
  const quick = QUICK.map(([l, v, mode]) => h("button", { class: "qchip", type: "button", "aria-pressed": "false",
    onclick: () => { f.location.value = v; locMode = mode; paintQuick(); f.location.focus(); } }, l));
  const paintQuick = () => quick.forEach((b, n) => {
    const v = f.location.value.trim().toLowerCase(), [, qv, mode] = QUICK[n];
    const on = mode === "anywhere" ? !v : v === qv.toLowerCase() && mode === locMode;
    b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on));
  });
  f.location.addEventListener("input", () => { locMode = f.location.value.trim() ? "replace" : "anywhere"; });
  f.location.addEventListener("input", paintQuick); paintQuick();

  const yearsMsg = h("div", { class: "f-msg", id: "hunt-years-msg" }), salaryMsg = h("div", { class: "f-msg", id: "hunt-salary-msg" });
  const prefix = h("span", { class: "prefix", "aria-hidden": "true" });
  const go_ = h("button", { class: "btn pri lg sheen", type: "button" }, icon("hunt"), h("span", { class: "btn-l" }, "Start hunting"));
  const symbol = (c) => { try { return new Intl.NumberFormat("en", { style: "currency", currency: c, currencyDisplay: "narrowSymbol" }).formatToParts(0).find((x) => x.type === "currency").value; } catch { return c; } };
  const validate = () => {
    const y = f.years.value, s = f.salary.value;
    const yBad = f.years.validity.badInput || (y !== "" && (!(+y >= 0) || +y > 60));
    const sBad = f.salary.validity.badInput || (s !== "" && !(+s >= 0));
    f.years.setAttribute("aria-invalid", String(yBad)); f.salary.setAttribute("aria-invalid", String(sBad));
    yearsMsg.className = "f-msg" + (yBad ? " err" : ""); yearsMsg.textContent = yBad ? "Enter a number of years between 0 and 60." : "Total professional experience.";
    prefix.textContent = symbol(f.ccy.value);
    salaryMsg.className = "f-msg sens" + (sBad ? " err" : "");
    if (sBad) salaryMsg.textContent = "Salary can't be negative.";
    else if (!(+s > 0)) salaryMsg.textContent = "Minimum per year. Leave blank for no floor.";
    else if (f.ccy.value === "INR") {
      const v = +s, short = v >= 1e7 ? `≈ ${(v / 1e7).toFixed(1)}Cr` : v >= 1e5 ? `≈ ${(v / 1e5).toFixed(1)}L` : "";
      salaryMsg.textContent = `₹${new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 }).format(v)} per year${short ? ` · ${short}` : ""}`;
    } else {
      let txt; try { txt = new Intl.NumberFormat(undefined, { style: "currency", currency: f.ccy.value, maximumFractionDigits: 0 }).format(+s); } catch { txt = `${s} ${f.ccy.value}`; }
      salaryMsg.textContent = `${txt} per year`;
    }
    go_.disabled = yBad || sBad;
    return !(yBad || sBad);
  };
  [f.years, f.salary].forEach((i) => i.addEventListener("input", validate)); f.ccy.addEventListener("change", validate); validate();

  const scan = h("span", { class: "scan", role: "status" });
  const status = h("div");
  const tile = (label, value, opts = {}) => h("div", { class: "pstat" + (opts.tone ? " tone-" + opts.tone : "") + (opts.onClick ? " click" : ""),
    role: opts.onClick ? "button" : null, tabindex: opts.onClick ? "0" : null, onclick: opts.onClick || null,
    onkeydown: opts.onClick ? (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); opts.onClick(); } } : null },
    h("div", { class: "l" }, opts.dot != null ? h("i", { class: "dot" + (opts.dot ? " on" : "") }) : null, label), h("div", { class: "v" }, value));
  const funnel = (s) => {
    const open = +s.open_jobs || 0, stages = [["Open", open, "brand"], ["Matched", +s.good_matches || 0, "info"], ["Ready", +s.awaiting_approval || 0, "warn"]];
    return h("div", { class: "funnel", role: "img", "aria-label": `Pipeline: ${stages.map(([l, n]) => `${l} ${n}`).join(", ")}` },
      stages.map(([l, n, k]) => {
        const pct = open > 0 ? Math.min(100, (n / open) * 100) : 0;
        return h("div", { class: "fn-row" }, h("span", { class: "fn-l" }, l), h("div", { class: "fn-bar " + k }, h("i", { style: `width:${n > 0 ? Math.max(1.5, pct) : 0}%` })),
          h("span", { class: "fn-n" }, String(n)), h("span", { class: "fn-p" }, open > 0 ? `${Math.round(pct)}%` : "–"));
      }));
  };
  const draw = (s) => {
    scan.className = "scan" + (s.pending_work ? " on" : "");
    scan.replaceChildren(...(s.pending_work ? [h("i", { class: "dot on" }), `Scanning · ${plural(s.pending_work, "task")} queued`] : []));
    status.replaceChildren(...[
      h("div", { class: "card pipe" }, h("div", { class: "card-h" }, h("h3", {}, icon("layers"), "Pipeline"), h("span", { class: "mute small" }, "Updates every 5 seconds")),
        h("div", { class: "pstats" }, [
          tile("Searching", s.pending_work ? `${s.pending_work} tasks` : "idle", { dot: !!s.pending_work }),
          tile("Open jobs", s.open_jobs), tile("Good matches", s.good_matches),
          tile("Ready to approve", s.awaiting_approval, { tone: s.awaiting_approval ? "warn" : "", onClick: () => go("inbox") })]),
        funnel(s)),
      s.verified_facts ? null : h("div", { class: "card notice", style: "margin-top:12px" }, icon("shield"), h("div", {}, h("b", {}, "Resumes can't be prepared yet. "), "Verify your facts on ",
        h("a", { href: "#profile", onclick: (e) => { e.preventDefault(); go("profile"); } }, "Profile & facts"), " — CareerOS only uses claims you've confirmed.")),
      s.companies.length ? h("div", { class: "card", style: "margin-top:12px" }, h("h3", {}, "Companies"), table([
        { label: "Company", key: "name" },
        { label: "Status", render: (c) => tag(c.status === "done" ? (c.found.length ? "found" : "not found") : c.status, c.status === "done" ? (c.found.length ? "good" : "warn") : c.status === "dead" || c.status === "failed" ? "bad" : "") },
        { label: "Job boards", render: (c) => c.found.join(", ") || (c.status === "done" ? "Not on Greenhouse, Lever or Ashby under this name — try its careers URL" : c.error || "") },
      ], s.companies)) : null].filter(Boolean));
  };
  draw(st);
  const timer = setInterval(async () => {
    if (state.page !== "hunt") { clearInterval(timer); return; }
    try { draw(await api("/api/hunt")); } catch { clearInterval(timer); }
  }, 5000);
  let busy = false;
  const start = async () => {
    if (busy) return;
    if (!raw) commitEntry();
    if (!validate()) return;
    busy = true; go_.disabled = true; go_.classList.add("loading"); go_.setAttribute("aria-busy", "true"); go_.querySelector(".btn-l").textContent = "Starting…";
    try {
      const loc = f.location.value.trim(), remoteOnly = loc.toLowerCase() === "remote";
      const r = await act(() => post("/api/hunt", { companies: f.companies.value, role: f.role.value, location: loc,
        location_mode: !loc ? "anywhere" : "replace", ...(locMode === "replace+remote" || remoteOnly ? { remote_ok: true } : locMode === "replace" && loc ? { remote_ok: false } : {}),
        experience_years: f.years.value, salary_min: f.salary.value, salary_currency: f.ccy.value }));
      if (r) { toast(`Hunting: ${r.companies_queued} companies, ${r.searches.length} job searches. Matches will appear in Approvals.`); f.companies.value = ""; chips = []; paintChips(); draw(await api("/api/hunt")); }
    } finally {
      busy = false; go_.classList.remove("loading"); go_.removeAttribute("aria-busy"); go_.querySelector(".btn-l").textContent = "Start hunting"; validate();
    }
  };
  go_.onclick = start;
  const lab = (text, forId, extra) => h("div", { class: "lab-row" }, h("label", { class: "f", for: forId }, text), extra || null);
  return h("div", { class: "hunt" }, pageHead("Job hunt", "Tell CareerOS what you want. It finds the companies' job boards, searches job sites, scores every role against your verified facts, and prepares resumes for your approval."),
    h("div", { class: "card builder" },
      h("div", { class: "builder-grid" },
        h("div", { class: "b-col" },
          h("div", { class: "lab-row" }, h("label", { class: "f", for: "hunt-companies" }, "Companies"), count,
            h("div", { class: "seg sm", role: "group", "aria-label": "Company input mode" }, modeBtns)),
          chipBox, f.companies,
          h("div", { class: "sugg-row" }, h("span", { class: "mute small" }, "Try"), suggest)),
        h("div", { class: "b-col" },
          lab("Role or sector", "hunt-role"), withIcon("briefcase", f.role),
          lab("Location", "hunt-location", h("div", { class: "qchips" }, quick)), withIcon("pin", f.location))),
      h("div", { class: "comp" },
        h("div", {}, lab("Experience (years)", "hunt-years"), f.years, yearsMsg),
        h("div", {}, lab("Expected salary (yearly)", "hunt-salary"), h("div", { class: "inp-pre" }, prefix, f.salary), salaryMsg),
        h("div", {}, lab("Currency", "hunt-ccy"), f.ccy,
          h("div", { class: "f-msg", title: "Salaries in other currencies are converted with daily central-bank rates." }, "Converted with daily central-bank rates"))),
      h("div", { class: "actbar" },
        h("div", { class: "actbar-x trust" }, h("span", { class: "row tight" }, icon("shield"), h("b", {}, "Manual approval required before any submission.")),
          h("span", { class: "mute small" }, "Location, remote and salary are hard filters · one active application per company · nothing is sent without you."), scan),
        go_)),
    h("div", { style: "margin-top:16px" }, status));
};

// ---------- Approvals ----------
PAGES.inbox = async () => {
  const apps = await api("/api/applications");
  const of = (...s) => apps.filter((a) => s.includes(a.state));
  const section = (title, items, render) => h("div", { style: "margin-bottom:22px" }, h("h3", { style: "font-size:16px" }, title, tag(items.length)), items.length ? h("div", { class: "grid" }, items.map(render)) : h("div", { class: "card mute" }, "Nothing here."));
  const card = (a, body) => h("div", { class: "card" }, h("div", { class: "row sp" }, h("div", { class: "row" }, ring(a.score), h("div", {}, h("div", { style: "font-weight:700;font-size:15px" }, a.title), h("div", { class: "mute" }, a.company))), h("div", { class: "row" }, verdictTag(a.verdict), tag(a.state.replaceAll("_", " ").toLowerCase(), stateKind(a.state)))), body);
  const waiting = (a) => { const body = h("div", { style: "margin-top:12px" }, skeleton()); api(`/api/applications/${a.id}/pack`).then((p) => body.replaceChildren(
    h("div", { class: "chips" }, p.coverage.covered.map((s) => tag(s, "good")), p.coverage.missing.map((s) => tag(s, "warn"))),
    p.resume_valid ? h("details", { style: "margin:10px 0" }, h("summary", { style: "cursor:pointer;font-weight:600" }, "Preview tailored resume (every line backed by verified facts)"), h("pre", { class: "rt" }, p.resume_text))
      : h("p", { class: "mute" }, "This resume no longer passes evidence validation. Re-prepare it before approving."),
    p.cover_letter_id ? h("details", { style: "margin:0 0 10px" }, h("summary", { style: "cursor:pointer;font-weight:600" }, "Preview cover letter (built only from verified facts)"),
      h("pre", { class: "rt" }, p.cover_letter_text),
      h("div", { class: "row" }, h("button", { class: "btn sm", onclick: () => copy(p.cover_letter_text) }, "Copy"),
        h("button", { class: "btn sm", onclick: () => download(`/api/cover-letters/${p.cover_letter_id}/docx`, "cover-letter.docx") }, "Cover letter DOCX"),
        p.ai_enabled ? h("button", { class: "btn sm", onclick: async () => {
          const r = await act(() => post(`/api/cover-letters/${p.cover_letter_id}/polish`));
          if (r) { toast(`AI polished ${r.changed} sentence(s); kept ${r.kept_original} original(s) that failed evidence checks. Review before sending.`); refresh(); }
        } }, "Polish with AI") : null)) : null,
    h("div", { class: "row" }, h("button", { class: "btn good", onclick: async () => { if (await act(() => post(`/api/applications/${a.id}/transition`, { to: "APPROVED", note: "approved in inbox" }), "Approved")) refresh(); } }, icon("check"), "Approve"),
      p.resume_id ? h("button", { class: "btn", onclick: () => download(`/api/resumes/${p.resume_id}/docx`, "resume.docx") }, "Download DOCX") : null,
      h("button", { class: "btn", onclick: () => jobDrawer(a.job_id) }, "Job details"), h("button", { class: "btn ghost bad", onclick: async () => { if (await act(() => post(`/api/applications/${a.id}/transition`, { to: "SKIPPED" }), "Skipped")) refresh(); } }, "Skip")))).catch((e) => body.replaceChildren(h("span", { class: "mute" }, e.message))); return card(a, body); };
  const ready = (a) => { const body = h("div", { style: "margin-top:12px" }); api(`/api/applications/${a.id}/pack`).then((p) => body.replaceChildren(
    h("div", { class: "row" }, h("a", { class: "btn pri", href: a.apply_url || a.url, target: "_blank", rel: "noopener noreferrer" }, icon("out"), "Open application page"),
      p.resume_valid ? h("button", { class: "btn", onclick: () => copy(p.resume_text) }, "Copy resume text") : null, p.resume_id ? h("button", { class: "btn", onclick: () => download(`/api/resumes/${p.resume_id}/docx`, "resume.docx") }, "DOCX") : null,
      p.cover_letter_id ? h("button", { class: "btn", onclick: () => copy(p.cover_letter_text) }, "Copy cover letter") : null,
      p.contacts[0] ? h("button", { class: "btn", onclick: () => copy(p.contacts[0]) }, "Copy " + p.contacts[0]) : null,
      h("button", { class: "btn good", onclick: async () => { const v = await modal("Mark as submitted", [{ label: "Confirmation (optional)", placeholder: "Confirmation email, ID, or note", type: "text" }], "I submitted this"); if (v && await act(() => post(`/api/applications/${a.id}/mark-submitted`, { evidence: v[0] }), "Recorded as submitted (unverified)")) refresh(); } }, "I submitted"))));
    return card(a, body); };
  const sent = (a) => card(a, h("div", { class: "row", style: "margin-top:10px" }, a.state === "SUBMITTED_UNVERIFIED" ? h("button", { class: "btn", onclick: async () => { const v = await modal("Verify submission", [{ label: "Evidence", placeholder: "Confirmation email subject, ID, screenshot path…" }], "Verify"); if (v && v[0] && await act(() => post(`/api/applications/${a.id}/transition`, { to: "SUBMITTED_VERIFIED", evidence: v[0] }), "Verified")) refresh(); } }, "Add verification evidence") : tag("verified", "good")));
  const queue = of("AWAITING_APPROVAL").sort((x, y) => (y.score ?? -1) - (x.score ?? -1)).slice(0, state.reviewDeck || 999);
  const deckOn = !!state.reviewDeck; state.reviewDeck = null;
  const deck = queue.length ? reviewDeck(queue, deckOn) : null;
  return h("div", {}, pageHead("Approvals", "Nothing is sent without you. Approve, apply on the employer's page, then record it.",
    queue.length ? h("span", { class: "mute small" }, ...["A approve", "E edit", "R reject", "S skip", "J/K move"].map((k) => h("span", { class: "kbd-hint" }, h("span", { class: "kbd" }, k.split(" ")[0]), " " + k.split(" ").slice(1).join(" ")))) : null),
    deck || h("div", { style: "margin-bottom:22px" }, empty("Nothing waiting for approval", "Run autopilot or prepare a pack from a job to fill this queue.",
      h("div", { class: "row" }, h("button", { class: "btn pri", onclick: runAutopilot }, icon("bolt"), "Run autopilot"), h("button", { class: "btn", onclick: () => go("jobs") }, "Browse matches")))),
    section("Approved — ready to apply", of("APPROVED", "SUBMITTING"), ready), section("Submitted", of("SUBMITTED_UNVERIFIED", "SUBMITTED_VERIFIED"), sent));
};

// Review deck: one application at a time with the job inspector; keyboard A/E/R/S/J/K. Approval is still a confirmed, single action.
function reviewDeck(queue, focus) {
  let i = 0, view = null;
  const pos = h("span", { class: "mute small num" }), stage = h("div", { class: "deck-stage" });
  const list = h("div", { class: "deck-list" });
  const paintList = () => list.replaceChildren(...queue.map((a, n) => h("button", { type: "button", class: "deck-item" + (n === i ? " on" : ""), onclick: () => { i = n; show(); } },
    ring(a.score, 28), h("span", { class: "deck-t" }, h("b", {}, a.title), h("span", { class: "mute small" }, a.company)))));
  const next = () => { queue.splice(i, 1); if (!queue.length) return refresh(); i = Math.min(i, queue.length - 1); show(); };
  const move = (d) => { i = (i + d + queue.length) % queue.length; show(); };
  const show = async () => {
    const a = queue[i]; pos.textContent = `${i + 1} of ${queue.length}`; paintList(); stage.replaceChildren(skeleton());
    try { view = await jobDetail(a.job_id, { onChange: next }); if (queue[i] === a) stage.replaceChildren(view); } catch (e) { stage.replaceChildren(empty("Couldn't load", e.message)); }
  };
  const act_ = async (key) => {
    const a = queue[i]; if (!a) return;
    if (key === "a" && canWrite()) { if (await approveApp(a.id, `${a.title} at ${a.company}`)) next(); }
    else if (key === "r" && canWrite()) { if (await act(() => post(`/api/applications/${a.id}/transition`, { to: "WITHDRAWN", note: "rejected in review deck" }), "Rejected")) next(); }
    else if (key === "s") { toast("Skipped for now — it stays in the queue"); move(1); }
    else if (key === "e") { state.studioJob = { id: a.job_id, title: a.title, company: a.company }; go("studio"); }
    else if (key === "j") move(1); else if (key === "k") move(-1);
  };
  const onKey = (e) => {
    if (state.page !== "inbox" || !root.isConnected) { document.removeEventListener("keydown", onKey); return; }
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) || e.target.isContentEditable;
    if (typing || e.ctrlKey || e.metaKey || e.altKey || document.querySelector(".ov, .pal")) return;
    const k = e.key.toLowerCase();
    if ("aersjk".includes(k) && k.length === 1) { e.preventDefault(); act_(k); }
  };
  document.addEventListener("keydown", onKey);
  const btn = (k, label, cls = "") => h("button", { class: "btn sm " + cls, type: "button", onclick: () => act_(k) }, label, h("span", { class: "kbd" }, k.toUpperCase()));
  const root = h("section", { class: "card deck", "aria-label": "Review deck" },
    h("div", { class: "card-h" }, h("h3", {}, "Review deck"), pos,
      h("div", { class: "row" }, btn("k", "Prev", "ghost"), btn("j", "Next", "ghost"), btn("s", "Skip", "ghost"), btn("e", "Edit"), btn("r", "Reject"), btn("a", "Approve", "good"))),
    h("div", { class: "deck-grid" }, list, stage));
  show();
  if (focus) setTimeout(() => root.scrollIntoView({ block: "start" }), 0);
  return root;
}

// OAuth redirect health, computed by the server from CAREEROS_PUBLIC_URL / CAREEROS_MAIL_REDIRECT_BASE and proxy headers.
// Only warns when the redirect really differs from the host serving this page, and names the env var to fix.
function redirectNotice(diag, uri) {
  let mismatch, fix = null, base = uri;
  if (diag) { mismatch = diag.host_match === false || !!diag.fix; fix = diag.fix; base = diag.redirect_base || uri; }
  else { try { mismatch = new URL(uri).host !== location.host; } catch { mismatch = false; } }
  if (!mismatch) return null;
  return h("div", { class: "warnbox redirect-note", role: "status" },
    h("b", {}, "OAuth redirect needs attention. "),
    h("span", {}, diag && diag.host_match !== false ? `The redirect base ${base} is not https. ` : `Redirects go to ${base || "an unknown host"} but this page is served from ${location.host}. OAuth cookies are host-specific. `),
    fix ? h("span", {}, h("code", { class: "mono" }, fix), " ", h("button", { class: "btn sm ghost", type: "button", onclick: () => copy(fix) }, icon("copy"), "Copy"))
      : h("span", {}, "Open CareerOS at the redirect host, or set CAREEROS_PUBLIC_URL to the address you use."));
}

// ---------- Shared: review, warnings, assistant ----------
const safeUrl = (u) => typeof u === "string" && /^https:\/\//i.test(u) ? u : null;
const extLink = (u, label) => safeUrl(u) ? h("a", { href: u, target: "_blank", rel: "noopener noreferrer" }, label, " ↗") : null;
const warnList = (w) => w && w.length ? h("div", { class: "warnbox" }, h("b", {}, "Check before using — not backed by your verified facts:"), h("ul", {}, w.map((x) => h("li", {}, x)))) : null;
const counter = (input, max) => { const c = h("span", { class: "mute", style: "font-size:12px" }); const upd = () => { c.textContent = `${input.value.length}/${max}`; c.style.color = input.value.length > max ? "var(--bad)" : ""; }; input.addEventListener("input", upd); upd(); return c; };
const canWrite = () => state.user.role !== "viewer";

// Natural-language instruction → AI-proposed actions → user approves each one.
function assistantCard(platform, placeholder, getBody, run, examples = []) {
  const input = h("textarea", { placeholder, rows: 2 });
  const out = h("div");
  const plan = async (btn) => {
    if (!input.value.trim()) return toast("Tell the assistant what to do", true);
    btn.disabled = true; out.replaceChildren(h("span", { class: "mute" }, "Thinking…"));
    const r = await act(() => post("/api/assistant/plan", { platform, instruction: input.value, ...getBody() }));
    btn.disabled = false;
    if (!r) return out.replaceChildren();
    if (!r.actions.length) return out.replaceChildren(empty("Nothing to do", r.summary || "The assistant found no matching actions."));
    const rows = r.actions.map((a) => {
      const status = h("span");
      const row = h("div", { class: "act-row" },
        h("div", {}, h("b", {}, a.type.replaceAll("_", " ")), " ", h("span", { class: "mute" }, a.message_label || a.repo || a.message_id?.slice(0, 18) || ""),
          a.value ? h("div", {}, a.value) : null, a.topics ? h("div", {}, a.topics.map((t) => tag(t))) : null,
          a.topic ? h("div", {}, a.topic) : null, a.instruction ? h("div", { class: "mute" }, "Reply: " + a.instruction) : null,
          h("div", { class: "mute", style: "font-size:12px" }, a.reason || ""), warnList(a.warnings)),
        h("div", { class: "row" }, status,
          h("button", { class: "btn sm pri", onclick: async (e) => { e.target.disabled = true; const ok = await run(a); status.replaceChildren(ok ? tag("done", "good") : tag("not done", "warn")); if (ok) row.classList.add("done"); e.target.disabled = false; } }, "Approve"),
          h("button", { class: "btn sm ghost", onclick: () => row.remove() }, "Skip")));
      return row;
    });
    out.replaceChildren(h("div", { class: "mute", style: "margin:8px 0" }, `${r.summary || ""} · ${r.model}`), ...rows);
  };
  const btn = h("button", { class: "btn pri", onclick: (e) => plan(e.currentTarget) }, icon("spark"), "Plan with AI");
  return h("div", { class: "card ai-card" }, h("div", { class: "row sp" }, h("h3", { style: "margin:0" }, icon("spark"), " AI assistant"), h("span", { class: "mute" }, "Proposes actions — nothing happens until you approve")),
    h("div", { style: "margin-top:8px" }, input),
    examples.length ? h("div", { class: "row", style: "flex-wrap:wrap;margin-top:6px" }, examples.map((x) => h("button", { class: "btn sm ghost", onclick: () => { input.value = x; } }, x))) : null,
    h("div", { class: "row", style: "margin-top:8px" }, btn), out);
}

// ---------- Guided OAuth setup (shared by Email, GitHub, LinkedIn) ----------
const isAdmin = () => state.user.role === "admin";

// Local icon set for the Email and Cloud pages (static path data only; page_cloud.js reuses mcIcon at runtime).
const MC_ICONS = {
  lock: "M6 11h12v10H6zM8.5 11V7.5a3.5 3.5 0 0 1 7 0V11",
  eye: "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
  eyeOff: "M3 3l18 18M10.6 5.1A10.8 10.8 0 0 1 12 5c6.5 0 10 7 10 7a17.6 17.6 0 0 1-3.2 4.1M6.6 6.6C3.9 8.3 2 12 2 12s3.5 7 10 7a10 10 0 0 0 5.4-1.6M9.9 9.9a3 3 0 0 0 4.2 4.2",
  shield: "M12 3l8 3v6c0 4.8-3.4 8.2-8 9-4.6-.8-8-4.2-8-9V6zM9 12l2 2 4-4",
  cloud: "M7 18a5 5 0 0 1-.6-10A6 6 0 0 1 18 9a4.5 4.5 0 0 1-.5 9z",
  database: "M4 6c0-2 4-3 8-3s8 1 8 3-4 3-8 3-8-1-8-3zM4 6v12c0 2 4 3 8 3s8-1 8-3V6M4 12c0 2 4 3 8 3s8-1 8-3",
  external: "M14 4h6v6M20 4l-9 9M18 14v6H4V6h6",
  chevron: "M9 6l6 6-6 6",
  info: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20zM12 16v-5M12 8h.01",
  alert: "M12 3L2 21h20zM12 10v5M12 18h.01",
  checkCircle: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20zM8 12.5l2.5 2.5L16 9.5",
  power: "M12 3v9M6.3 6.3a8 8 0 1 0 11.4 0",
  copy: "M9 9h11v11H9zM5 15H4V4h11v1",
  key: "M15 3a6 6 0 1 1-5.6 8.2L3 17.6V21h3.4v-2.4h2.4v-2.4l2.6-2.6A6 6 0 0 1 15 3zM16.5 7.5h.01",
  mail: "M3 5h18v14H3zM3 6l9 7 9-7",
  refresh: "M20 11A8 8 0 0 0 5.3 6.3L3 9M3 3v6h6M4 13a8 8 0 0 0 14.7 4.7L21 15M21 21v-6h-6",
  search: "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.3-4.3",
  star: "M12 3l2.8 5.7 6.2.9-4.5 4.4 1 6.2L12 17.3l-5.5 2.9 1-6.2L3 9.6l6.2-.9z",
  archive: "M3 4h18v4H3zM5 8v12h14V8M10 12h4",
  trash: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13",
  pen: "M4 20h4L19 9l-4-4L4 16zM13.5 6.5l4 4",
  reply: "M10 8L4 13l6 5M4 13h11a5 5 0 0 1 5 5v1",
  envelopeOpen: "M3 10l9-6 9 6v10H3zM3 10l9 6 9-6",
  server: "M4 4h16v6H4zM4 14h16v6H4zM8 7h.01M8 17h.01",
  activity: "M3 12h4l3-8 4 16 3-8h4",
  send: "M22 2L11 13M22 2l-7 20-4-9-9-4z",
};
const MC_BRANDS = {
  google: ["0 0 48 48", [
    ["path", { fill: "#EA4335", d: "M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" }],
    ["path", { fill: "#4285F4", d: "M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" }],
    ["path", { fill: "#FBBC05", d: "M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" }],
    ["path", { fill: "#34A853", d: "M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" }]]],
  microsoft: ["0 0 23 23", [
    ["rect", { x: 1, y: 1, width: 10, height: 10, fill: "#F25022" }], ["rect", { x: 12, y: 1, width: 10, height: 10, fill: "#7FBA00" }],
    ["rect", { x: 1, y: 12, width: 10, height: 10, fill: "#00A4EF" }], ["rect", { x: 12, y: 12, width: 10, height: 10, fill: "#FFB900" }]]],
};
const MC_SVG_NS = "http://www.w3.org/2000/svg";
function mcIcon(name, cls = "") {
  const s = document.createElementNS(MC_SVG_NS, "svg");
  s.setAttribute("aria-hidden", "true"); s.setAttribute("focusable", "false");
  const brand = MC_BRANDS[name];
  if (brand) {
    s.setAttribute("viewBox", brand[0]); s.setAttribute("class", `mc-brand ${cls}`.trim());
    for (const [kind, attrs] of brand[1]) { const el = document.createElementNS(MC_SVG_NS, kind); for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v); s.append(el); }
    return s;
  }
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("class", `ico mc-ico ${cls}`.trim());
  const p = document.createElementNS(MC_SVG_NS, "path"); p.setAttribute("d", MC_ICONS[name] || (typeof ICONS === "object" && ICONS[name]) || MC_ICONS.info); s.append(p);
  return s;
}
let mcUid = 0;
const mcId = (prefix) => `${prefix}-${++mcUid}`;
// Accessible hover/focus tooltip; text is inserted as a text node only.
function mcTip(text, label = "More information") {
  const id = mcId("mc-tip");
  const pop = h("span", { class: "mc-tip-pop", role: "tooltip", id }, text);
  const wrap = h("span", { class: "mc-tip" });
  const place = () => {
    wrap.classList.remove("mc-tip-off");
    pop.style.setProperty("--mc-tip-dx", "0px");
    requestAnimationFrame(() => {
      const r = pop.getBoundingClientRect();
      if (!r.width) return;
      const vw = document.documentElement.clientWidth, pad = 8;
      const dx = r.left < pad ? pad - r.left : (r.right > vw - pad ? vw - pad - r.right : 0);
      pop.style.setProperty("--mc-tip-dx", `${Math.round(dx)}px`);
    });
  };
  wrap.addEventListener("mouseenter", place);
  wrap.addEventListener("focusin", place);
  wrap.addEventListener("keydown", (e) => { if (e.key === "Escape") { wrap.classList.add("mc-tip-off"); e.stopPropagation(); } });
  wrap.append(h("button", { type: "button", class: "mc-tip-b", "aria-label": label, "aria-describedby": id }, mcIcon("info")), pop);
  return wrap;
}
const mcSteps = (steps) => h("ol", { class: "mc-steps" }, steps.map((s, i) => h("li", {}, h("span", { class: "mc-step-n", "aria-hidden": "true" }, String(i + 1)), h("div", { class: "mc-step-t" }, s))));

function copyRow(label, text) {
  return h("div", { class: "mc-copy" }, label ? h("span", { class: "mc-copy-l" }, label) : null,
    h("code", { class: "mc-copy-v" }, text),
    h("button", { class: "btn sm mc-copy-b", type: "button", "aria-label": `Copy ${label || "value"}`, onclick: () => copy(text) }, mcIcon("copy"), "Copy"));
}
function setupCard({ title, intro, steps, copies = [], fields = [], onSave, saveLabel = "Save and continue", open = true }) {
  return h("details", { class: "card mc-setup", open }, h("summary", { class: "mc-setup-sum" }, mcIcon("chevron", "mc-chev"), h("b", {}, title)),
    h("div", { class: "mc-setup-body" },
      intro ? h("p", { class: "mute mc-setup-intro" }, intro) : null,
      mcSteps(steps),
      copies.length ? h("div", { class: "mc-copies" }, copies.map(([l, t]) => copyRow(l, t))) : null,
      isAdmin() ? h("div", { class: "mc-setup-form" }, h("div", { class: "grid g2" }, fields.map(([l, i]) => field(l, i))),
        h("button", { class: "btn pri", onclick: onSave }, saveLabel))
        : h("p", { class: "mc-note warn" }, mcIcon("lock"), h("span", {}, "Only the administrator account can save these settings. Sign in as the admin (the first account created on this computer) or ask the admin to complete this step."))));
}

// ---------- Email ----------
const MAIL_LABEL = { gmail: "Gmail", microsoft: "Outlook / Microsoft 365", imap: "Other IMAP mailbox" };
const FOLDERS = [["inbox", "Inbox"], ["starred", "Starred"], ["sent", "Sent"], ["drafts", "Drafts"], ["archive", "Archive"], ["trash", "Trash"], ["all", "All mail"]];
const TRIAGE_KIND = { interview: "good", offer: "good", recruiter: "info", application_update: "info", rejection: "bad", job_alert: "", networking: "brand", newsletter: "", personal: "", other: "" };

function composeDrawer(provider, init = {}, onDone) {
  drawer((box, close) => {
    const to = h("input", { value: (init.to || []).join(", "), placeholder: "name@example.com, …" });
    const cc = h("input", { value: (init.cc || []).join(", "), placeholder: "Optional" });
    const subject = h("input", { value: init.subject || "" });
    const body = h("textarea", { rows: 14 }); body.value = init.body || "";
    const ask = h("input", { placeholder: init.reply_to_id ? "e.g. accept the interview, propose Tue or Wed afternoon" : "e.g. follow up on my application for the Data Engineer role" });
    const tone = h("select", {}, ["professional", "friendly", "concise", "enthusiastic", "formal"].map((t) => h("option", { value: t }, t)));
    const warn = h("div"); let aiUsed = !!init.ai_assisted;
    if (init.warnings) warn.replaceChildren(warnList(init.warnings) || "");
    const write = async (btn) => {
      btn.disabled = true; btn.textContent = "Writing…";
      const r = init.reply_to_id
        ? await act(() => post(`/api/mail/${provider}/ai/reply`, { id: init.reply_to_id, instruction: ask.value, tone: tone.value }))
        : await act(() => post("/api/mail/ai/compose", { instruction: ask.value, to: to.value, tone: tone.value }));
      btn.disabled = false; btn.replaceChildren(icon("spark"), "Write with AI");
      if (!r) return;
      if (r.subject) subject.value = r.subject; body.value = r.body; aiUsed = true;
      warn.replaceChildren(warnList(r.warnings) || h("div", { class: "mute" }, `Drafted by ${r.model}. Review before sending.`));
    };
    const payload = () => ({ to: to.value, cc: cc.value, subject: subject.value, body: body.value, reply_to_id: init.reply_to_id || null, ai_assisted: aiUsed });
    const send = async () => {
      if (!to.value.trim()) return toast("Add at least one recipient", true);
      if (!(await confirmBox(`Send this email to ${to.value}?`, "Send now"))) return;
      if (await act(() => post(`/api/mail/${provider}/send`, { ...payload(), confirm: true }), "Email sent")) { close(); onDone && onDone(); }
    };
    const draft = async () => { if (await act(() => post(`/api/mail/${provider}/draft`, payload()), "Saved to Drafts")) { close(); onDone && onDone(); } };
    box.classList.add("mc-drawer");
    box.append(h("div", { class: "mc-dr-head" }, h("div", {}, h("div", { class: "mc-eyebrow" }, MAIL_LABEL[provider]), h("h2", {}, init.reply_to_id ? "Reply" : "New email")),
        h("button", { class: "btn ghost sm", type: "button", "aria-label": "Close", onclick: close }, "Esc")),
      h("div", { class: "mc-compose-fields" }, field("To", to), field("Cc", cc), field("Subject", subject)),
      h("div", { class: "mc-ai-box" }, h("label", { class: "f" }, mcIcon("pen"), "Ask AI to write it"), h("div", { class: "mc-ai-row" }, ask, tone,
        h("button", { class: "btn", onclick: (e) => write(e.currentTarget) }, icon("spark"), "Write with AI")),
        h("div", { class: "mc-hint" }, "Uses only your verified profile facts; unknown details become [placeholders].")),
      warn, field("Message", body),
      h("div", { class: "mc-dr-foot" }, h("button", { class: "btn ghost", onclick: close }, "Cancel"),
        h("button", { class: "btn", onclick: draft }, "Save draft"), h("button", { class: "btn pri", onclick: send }, mcIcon("send"), "Send…")));
    (init.reply_to_id ? body : to).focus();
  });
}

function readDrawer(provider, id, onChange) {
  drawer(async (box, close) => {
    box.classList.add("mc-drawer");
    box.append(h("div", { class: "mc-read-sk", "aria-busy": "true", "aria-label": "Loading message" }, h("div", { class: "mc-sk", style: "width:60%;height:22px" }), h("div", { class: "mc-sk", style: "width:40%" }), h("div", { class: "mc-sk", style: "width:35%" }), h("div", { class: "mc-sk", style: "height:180px;margin-top:16px" })));
    let m;
    try { m = await api(`/api/mail/${provider}/message?id=${encodeURIComponent(id)}`); } catch (e) { box.replaceChildren(mcEmpty("alert", "Could not open message", e.message)); return; }
    if (!m.is_read && canWrite()) post(`/api/mail/${provider}/modify`, { id, action: "mark_read" }).catch(() => {});
    const doAct = async (action, msg) => { if (await act(() => post(`/api/mail/${provider}/modify`, { id, action }), msg)) { close(); onChange(); } };
    const meta = (k, v) => v ? [h("dt", {}, k), h("dd", {}, v)] : null;
    box.replaceChildren(
      h("div", { class: "mc-dr-head" }, h("div", { class: "mc-read-title" }, h("div", { class: "mc-eyebrow" }, MAIL_LABEL[provider]), h("h2", {}, m.subject || "(no subject)")),
        h("button", { class: "btn ghost sm", type: "button", "aria-label": "Close", onclick: close }, "Esc")),
      h("dl", { class: "mc-meta" }, meta("From", m.sender), meta("To", m.to || ""), meta("Cc", m.cc), meta("Date", m.received_at)),
      canWrite() ? h("div", { class: "mc-read-actions" },
        h("button", { class: "btn pri", onclick: () => { close(); composeDrawer(provider, { to: [m.sender_email || m.sender], subject: m.subject?.startsWith("Re:") ? m.subject : `Re: ${m.subject || ""}`, reply_to_id: m.id }, onChange); } }, mcIcon("reply"), "Reply"),
        h("button", { class: "btn", onclick: async (e) => {
          e.currentTarget.disabled = true;
          const r = await act(() => post(`/api/mail/${provider}/ai/reply`, { id: m.id }));
          e.currentTarget.disabled = false;
          if (r) { close(); composeDrawer(provider, { to: r.to, subject: r.subject, body: r.body, reply_to_id: r.reply_to_id, warnings: r.warnings, ai_assisted: true }, onChange); }
        } }, icon("spark"), "AI reply"),
        h("span", { class: "mc-vsep", "aria-hidden": "true" }),
        h("button", { class: "btn sm", onclick: () => doAct("archive", "Archived") }, mcIcon("archive"), "Archive"),
        h("button", { class: "btn sm", onclick: () => doAct("star", "Starred") }, mcIcon("star"), "Star"),
        h("button", { class: "btn sm", onclick: () => doAct("mark_unread", "Marked unread") }, mcIcon("envelopeOpen"), "Mark unread"),
        h("button", { class: "btn sm ghost bad", onclick: async () => { if (await confirmBox("Move this message to Trash?", "Move to Trash", true)) doAct("trash", "Moved to Trash"); } }, mcIcon("trash"), "Trash"),
        extLink(m.web_link, "Open in " + (provider === "gmail" ? "Gmail" : "Outlook"))) : null,
      h("div", { class: "msg-body mc-msg" }, m.body_text || "(no text content)"),
      h("p", { class: "mc-hint" }, mcIcon("shield"), "Email content is untrusted and shown as plain text; links and images are not loaded."));
  });
}
const mcEmpty = (ic, title, sub, action) => h("div", { class: "mc-empty" }, h("span", { class: "mc-empty-i" }, mcIcon(ic)), h("b", {}, title), sub ? h("p", {}, sub) : null, action || null);
const mcListSkeleton = (n = 6) => h("div", { class: "mc-list", "aria-busy": "true", "aria-label": "Loading messages" }, Array.from({ length: n }, () => h("div", { class: "mc-row mc-row-sk" },
  h("span", { class: "mc-sk", style: "width:14px;height:14px" }), h("span", { class: "mc-sk", style: "width:70%" }), h("span", { class: "mc-sk" }), h("span", { class: "mc-sk", style: "width:36px" }))));

function appPasswordCard() {
  const kind = h("select", { id: mcId("mc-ap-kind") }, [["gmail", "Gmail"], ["microsoft", "Outlook / Microsoft 365"], ["imap", "Other IMAP provider"]].map(([v, l]) => h("option", { value: v }, l)));
  const email = h("input", { type: "email", autocomplete: "off", placeholder: "you@example.com" });
  const pw = h("input", { type: "password", class: "mc-mono", "aria-label": "App password", autocomplete: "new-password", placeholder: "App password", spellcheck: "false", autocapitalize: "off" });
  const pwHint = h("span", { class: "mc-hint" });
  const eye = h("button", { type: "button", class: "mc-pw-eye", "aria-pressed": "false", "aria-label": "Show app password", onclick: () => {
    const show = pw.type === "password"; pw.type = show ? "text" : "password";
    eye.setAttribute("aria-pressed", String(show)); eye.setAttribute("aria-label", show ? "Hide app password" : "Show app password");
    eye.replaceChildren(mcIcon(show ? "eyeOff" : "eye")); pw.focus();
  } }, mcIcon("eye"));
  const host = h("input", { placeholder: "imap.example.com" }), port = h("input", { placeholder: "993", inputmode: "numeric" });
  const smtpHost = h("input", { placeholder: "smtp.example.com (optional)" }), smtpPort = h("input", { placeholder: "465 or 587", inputmode: "numeric" });
  const custom = h("div", { class: "grid g2 mc-ap-custom" }, field("IMAP host", host), field("IMAP port", port), field("SMTP host", smtpHost), field("SMTP port", smtpPort));
  const help = h("div", { class: "mc-note" });
  const servers = (imap, smtp) => h("span", { class: "mc-servers" }, "Uses ", h("code", {}, imap), " and ", h("code", {}, smtp), ".");
  const update = () => {
    custom.style.display = kind.value === "imap" ? "" : "none";
    pw.placeholder = kind.value === "gmail" ? "xxxx xxxx xxxx xxxx" : "App password";
    pwHint.textContent = kind.value === "gmail" ? "16-character code from Google, not your normal Google password." : "Use an app-specific password if your provider offers one.";
    if (kind.value === "gmail") help.replaceChildren(mcIcon("info"), h("div", {}, "Needs 2-Step Verification turned on for your Google account. ", extLink("https://myaccount.google.com/apppasswords", "Create a Google app password"), ", then paste the 16-character code here (not your normal Google password). ", servers("imap.gmail.com:993", "smtp.gmail.com:465")));
    else if (kind.value === "microsoft") { help.className = "mc-note warn"; help.replaceChildren(mcIcon("alert"), h("div", {}, servers("outlook.office365.com:993", "smtp.office365.com:587"), " Heads-up: Microsoft has turned off password sign-in (basic auth) for most personal and work accounts, so this often fails for Outlook. If it does, use the OAuth sign-in tab. ", extLink("https://support.microsoft.com/account-billing/manage-app-passwords-for-two-step-verification-d6dc8c6d-4bf7-4851-ad95-6d07799387e9", "App passwords"), " only work where your account still allows them.")); return; }
    else help.replaceChildren(mcIcon("info"), h("div", {}, "Enter your provider's IMAP server. Only TLS connections are used, certificates are verified, and servers on private or local network addresses are refused. Use an app-specific password if your provider offers one."));
    help.className = "mc-note";
  };
  kind.addEventListener("change", update); update();
  const btn = h("button", { class: "btn pri", type: "submit" }, "Connect mailbox");
  const submit = async (e) => {
    e.preventDefault();
    btn.disabled = true; btn.textContent = "Checking login…";
    const body = { email: email.value.trim(), password: pw.value };
    if (kind.value === "imap") Object.assign(body, { host: host.value.trim(), port: port.value.trim() || null, smtp_host: smtpHost.value.trim() || null, smtp_port: smtpPort.value.trim() || null });
    const r = await act(() => post(`/api/mail/${kind.value}/imap/connect`, body), "Mailbox connected");
    btn.disabled = false; btn.textContent = "Connect mailbox";
    if (r) { pw.value = ""; refresh(); }
  };
  return h("form", { class: "mc-ap", novalidate: true, onsubmit: submit },
    h("div", { class: "mc-ap-head" }, h("div", {}, h("h3", {}, "Sign in with an app password"),
      h("p", { class: "mc-sub" }, "Works without registering any app. Read, search, reply, draft, send and organise mail."))),
    h("div", { class: "grid g2" }, field("Mailbox provider", kind), field("Email address", email)),
    help, custom,
    h("div", {}, h("label", { class: "f" }, "App password"), h("div", { class: "mc-pw" }, pw, eye), pwHint),
    h("div", { class: "mc-ap-foot" }, h("span", { class: "mc-hint" }, mcIcon("lock"), "Sent only to your mail server and checked with a real login before saving."), btn));
}

PAGES.mail = async () => {
  const [providers, info] = await Promise.all([api("/api/mail/status"), api("/api/mail/setup-info").catch(() => ({ redirect: {}, has_secret: {} }))]);
  const connected = providers.filter((p) => p.connected);
  const ui = state.mailUi = state.mailUi || { folder: "inbox", q: "" };
  if (!connected.some((p) => p.provider === ui.provider)) ui.provider = connected[0]?.provider;
  const cur = connected.find((p) => p.provider === ui.provider);
  const isImap = (p) => p?.method === "imap";

  const connectOAuth = async (p, access) => { const r = await act(() => post(`/api/mail/${p.provider}/connect?access=${access}`)); if (r?.authorization_url) location.assign(r.authorization_url); };
  const MC_BRAND_OF = { gmail: "google", microsoft: "microsoft" };
  const connectedCard = (p) => h("div", { class: "mc-conn" + (p.needs_reconnect ? " warn" : "") },
    h("span", { class: "mc-prov-mark" }, mcIcon(MC_BRAND_OF[p.provider] || "server")),
    h("div", { class: "mc-conn-main" },
      h("div", { class: "mc-conn-title" }, h("b", {}, MAIL_LABEL[p.provider]), tag(isImap(p) ? "app password" : p.can_write ? "full access" : "read-only", p.can_write ? "good" : "warn")),
      h("div", { class: "mc-conn-sub" }, p.account ? [h("span", { class: "mc-mono" }, p.account), " · "] : null, p.can_write ? "Read, reply, send, organize. Sending always asks you first." : "Metadata only. Upgrade to read, reply and organize."),
      p.needs_reconnect ? h("div", { class: "mc-note warn" }, mcIcon("alert"), h("span", {}, isImap(p) ? "The mailbox login failed or expired. Disconnect and connect again with a new app password." : "Google/Microsoft rejected or revoked the saved sign-in. Reconnect to continue.")) : null),
    canWrite() ? h("div", { class: "mc-conn-actions" },
      p.needs_reconnect && !isImap(p) ? h("button", { class: "btn pri sm", onclick: () => connectOAuth(p, p.can_write ? "full" : "metadata") }, mcIcon("refresh"), "Reconnect") : null,
      !p.can_write ? h("button", { class: "btn pri sm", onclick: () => connectOAuth(p, "full") }, "Upgrade to full access") : null,
      h("button", { class: "btn ghost sm", onclick: async () => { if (await confirmBox(`Disconnect ${MAIL_LABEL[p.provider]}?`, "Disconnect", true) && await act(() => del(`/api/mail/${p.provider}/connection`), "Disconnected")) refresh(); } }, "Disconnect")) : null);

  const isAdmin = state.user?.role === "admin";
  const oauthCard = (p) => {
    const label = MAIL_LABEL[p.provider];
    const collapsible = p.provider === "microsoft";
    const header = h("div", { class: "mc-prov-head" },
      h("span", { class: "mc-prov-mark" }, mcIcon(MC_BRAND_OF[p.provider] || "mail")),
      h("div", { class: "mc-prov-title" }, h("b", {}, label), h("span", { class: "mc-sub" }, p.configured ? (p.provider === "gmail" ? "1-click official sign-in" : "Official sign-in page; the app is registered and ready.") : "One-time OAuth app registration needed")),
      p.configured ? tag("Ready", "good") : tag("Setup needed", ""),
      collapsible ? mcIcon("chevron", "mc-chev") : null);
    let body;
    if (p.configured) {
      body = canWrite() ? h("div", { class: "mc-prov-actions" },
        h("button", { class: "btn pri", onclick: () => connectOAuth(p, "full") }, `Sign in with ${label}`),
        h("button", { class: "btn", title: "Only sender, subject and date; no reading, sending or changes", onclick: () => connectOAuth(p, "metadata") }, mcIcon("eye"), "Read-only"),
        mcTip("Read-only grants only sender, subject and date; no reading, sending or changes.", "About read-only access")) : null;
    } else if (!isAdmin) {
      body = h("p", { class: "mc-note" }, mcIcon("lock"), h("span", {}, "An administrator must add the provider app's client ID before this mailbox can be connected."));
    } else {
      const id = h("input", { placeholder: p.provider === "gmail" ? "xxxx.apps.googleusercontent.com" : "Application (client) ID", autocomplete: "off", class: "mc-mono" });
      const secret = h("input", { type: "password", class: "mc-mono", autocomplete: "new-password", placeholder: info.has_secret?.[p.provider] ? "•••••••• saved — type to replace" : "Client secret (Google asks for it even with PKCE)" });
      const save = async () => {
        if (!id.value.trim()) return toast("Paste the client ID first", true);
        if (p.provider === "gmail" && !info.has_secret?.gmail && !secret.value.trim()) return toast("Google requires the OAuth client secret. Enter it before saving.", true);
        const body = { [p.provider]: id.value.trim() };
        if (secret.value.trim()) body[`${p.provider}_secret`] = secret.value.trim();
        if (await act(() => put("/api/admin/mail-oauth", body), "Sign-in saved")) refresh();
      };
      const steps = p.provider === "gmail" ? [
        ["Create a project in ", extLink("https://console.cloud.google.com/projectcreate", "Google Cloud Console"), "."],
        ["Enable the ", extLink("https://console.cloud.google.com/apis/library/gmail.googleapis.com", "Gmail API"), "."],
        ["Open the ", extLink("https://console.cloud.google.com/auth/overview", "OAuth consent screen"), ", choose External, and add your own Gmail address as a test user."],
        ["Open ", extLink("https://console.cloud.google.com/apis/credentials", "Credentials"), " → Create credentials → OAuth client ID. Choose Web application and add the redirect URI below (Desktop app also works)."],
        "Paste the client ID and client secret here."]
        : [["Open ", extLink("https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade", "Microsoft Entra → App registrations"), " → New registration."],
          "Supported account types: choose “Accounts in any organizational directory and personal Microsoft accounts”.",
          "Redirect URI: platform “Mobile and desktop applications” (public client) with the URI below.",
          "API permissions → Microsoft Graph → delegated: Mail.ReadWrite, Mail.Send, offline_access.",
          "Copy the Application (client ID) and paste it here. No secret is needed."];
      const fields = p.provider === "gmail" ? [["Client ID", id], ["Client secret", secret]] : [["Client ID", id]];
      const setup = [mcSteps(steps), h("div", { class: "mc-copies" }, copyRow("Redirect URI", info.redirect?.[p.provider] || "")),
        h("div", { class: "mc-setup-form" }, h("div", { class: "grid g2" }, fields.map(([l, i]) => field(l, i))), h("button", { class: "btn pri", onclick: save }, "Save and continue"))];
      body = collapsible ? h("div", { class: "mc-setup-inline" }, h("div", { class: "mc-eyebrow" }, "Set up OAuth app (one-time, admin)"), setup)
        : h("details", { class: "mc-disclosure" }, h("summary", {}, mcIcon("chevron", "mc-chev"), mcIcon("key"), "Set up OAuth app (one-time, admin)"), h("div", { class: "mc-setup-inline" }, setup));
    }
    if (collapsible) return h("details", { class: "mc-prov mc-prov-c", open: !!p.configured }, h("summary", {}, header), h("div", { class: "mc-prov-body" }, body));
    return h("div", { class: "mc-prov" }, header, body ? h("div", { class: "mc-prov-body" }, body) : null);
  };

  const hostNotice = redirectNotice(info.diagnostics, Object.values(info.redirect || {})[0]);
  const missing = providers.filter((p) => !p.connected);
  const trustStrip = () => h("div", { class: "mc-trust" }, mcIcon("lock"),
    h("span", {}, "Stored encrypted in local Vault"), h("span", { class: "mc-dotsep", "aria-hidden": "true" }, "·"),
    h("span", {}, "App-password login verified before saving"), h("span", { class: "mc-dotsep", "aria-hidden": "true" }, "·"),
    h("span", {}, "Disconnect anytime"),
    mcTip("OAuth sign-in uses each provider's official API with your consent; app-password sign-in uses standard IMAP/SMTP over TLS. Credentials are encrypted in the Vault; disconnect removes them. Revoke access in your Google or Microsoft account to invalidate an OAuth grant.", "How mailbox credentials are handled"));
  const connectPanel = () => {
    const oauthMissing = missing.filter((p) => p.provider !== "imap");
    const order = ["oauth", "app"];
    if (!order.includes(ui.connectTab)) ui.connectTab = oauthMissing.some((p) => p.configured) || isAdmin || !oauthMissing.length ? "oauth" : "app";
    const base = mcId("mc-conn");
    const tabs = {}, panels = {};
    const select = (key, focus) => {
      ui.connectTab = key;
      for (const k of order) {
        const on = k === key;
        tabs[k].setAttribute("aria-selected", String(on)); tabs[k].tabIndex = on ? 0 : -1; tabs[k].classList.toggle("on", on); panels[k].hidden = !on;
      }
      if (focus) tabs[key].focus();
    };
    const onKey = (e) => {
      let i = order.indexOf(ui.connectTab);
      if (e.key === "ArrowRight" || e.key === "ArrowDown") i = (i + 1) % order.length;
      else if (e.key === "ArrowLeft" || e.key === "ArrowUp") i = (i - 1 + order.length) % order.length;
      else if (e.key === "Home") i = 0;
      else if (e.key === "End") i = order.length - 1;
      else return;
      e.preventDefault(); select(order[i], true);
    };
    const mkTab = (key, ...kids) => (tabs[key] = h("button", { type: "button", role: "tab", id: `${base}-t-${key}`, "aria-controls": `${base}-p-${key}`, class: "mc-tab", onclick: () => select(key), onkeydown: onKey }, ...kids));
    const list = h("div", { class: "mc-tabs", role: "tablist", "aria-label": "Mailbox connection method" },
      mkTab("oauth", mcIcon("shield"), "OAuth", h("span", { class: "mc-badge" }, "Recommended")),
      mkTab("app", mcIcon("key"), "App password", h("span", { class: "mc-tab-sub" }, "IMAP/SMTP")));
    panels.oauth = h("div", { role: "tabpanel", id: `${base}-p-oauth`, "aria-labelledby": `${base}-t-oauth`, tabindex: "0", class: "mc-panel" },
      oauthMissing.length ? [h("p", { class: "mc-sub mc-panel-intro" }, "Sign in on the provider's official page. OAuth needs a one-time app registration with Google or Microsoft."),
        h("div", { class: "mc-prov-list" }, oauthMissing.map(oauthCard))]
        : mcEmpty("checkCircle", "All OAuth mailboxes are connected", "Use the App password tab to add another IMAP mailbox."));
    panels.app = h("div", { role: "tabpanel", id: `${base}-p-app`, "aria-labelledby": `${base}-t-app`, tabindex: "0", class: "mc-panel" }, appPasswordCard());
    select(ui.connectTab, false);
    return h("section", { class: "mc-connect", "aria-label": "Connect a mailbox" },
      h("div", { class: "mc-connect-head" }, h("div", {}, h("h2", {}, "Connect a mailbox"), h("p", { class: "mc-sub" }, "Choose how CareerOS signs in to your mail.")), list),
      panels.oauth, panels.app, trustStrip());
  };
  const manage = () => {
    const roleHint = state.user?.role === "viewer" ? "Viewer access is read-only. Ask an operator to connect a mailbox; an administrator must configure new OAuth apps." : "Only administrators can configure OAuth apps. Ask your admin to add the client ID; operators can then connect mailboxes.";
    return h("div", { class: "mc-manage" }, hostNotice, connected.length ? h("div", { class: "mc-conn-list" }, connected.map(connectedCard)) : null,
      canWrite() && missing.length ? connectPanel()
        : !canWrite() ? h("p", { class: "mc-note" }, mcIcon("lock"), h("span", {}, roleHint)) : null);
  };

  const head = pageHead("Email", "Your Gmail, Outlook and other IMAP mailboxes with AI drafting, triage and an assistant. Nothing is sent without your confirmation.",
    cur?.can_write && canWrite() ? h("button", { class: "btn pri", onclick: () => composeDrawer(cur.provider, {}, refresh) }, mcIcon("pen"), "Compose") : null);
  if (!cur) return h("div", { class: "mc-page" }, head, manage(), canWrite() && missing.length ? null : trustStrip());

  if (!cur.can_write) {
    const list = h("div", {}, mcListSkeleton());
    api(`/api/mail/${cur.provider}/inbox?limit=25`).then((rows) => list.replaceChildren(rows.length ? h("div", { class: "mc-list", role: "list" }, rows.map((r) => h("div", { class: "mc-row mc-row-ro" + (r.is_read ? "" : " unread"), role: "listitem" },
      h("span", { class: "mc-unread-dot", title: r.is_read ? "Read" : "Unread" }, h("span", { class: "mc-sr" }, r.is_read ? "Read" : "Unread")),
      h("div", { class: "mc-from" }, r.sender || ""), h("div", { class: "mc-subj" }, h("b", {}, r.subject || "(no subject)")),
      h("div", { class: "mc-when" }, r.received_at || ""))))
      : mcEmpty("mail", "Inbox is empty", ""))).catch((e) => list.replaceChildren(mcEmpty("alert", "Could not load inbox", e.message)));
    return h("div", { class: "mc-page" }, head, manage(), h("div", { class: "card mc-mailcard" }, h("div", { class: "mc-mail-toolbar" }, h("b", {}, "Inbox"), tag("metadata only", "warn")), list));
  }

  const listBox = h("div", { class: "mc-listbox", "aria-live": "polite" }, mcListSkeleton());
  const selected = new Set();
  const selCount = h("span", { class: "mc-selcount", "aria-live": "polite" });
  const paintSel = () => { selCount.textContent = selected.size ? `${selected.size} selected` : ""; };
  let triage = state.mailTriage || {}, rows = [];
  const search = h("input", { type: "search", class: "mc-search-in", "aria-label": "Search mail", value: ui.q, placeholder: cur.provider === "gmail" && !isImap(cur) ? "Search: from:recruiter subject:interview …" : "Search mail…", onkeydown: (e) => { if (e.key === "Enter") { ui.q = search.value; load(); } } });
  const bulk = (action, label, ic) => h("button", { class: "btn sm" + (action === "trash" ? " ghost bad" : ""), onclick: async () => {
    if (!selected.size) return toast("Select messages first", true);
    if (action === "trash" && !(await confirmBox(`Move ${selected.size} message(s) to Trash?`, "Move to Trash", true))) return;
    const r = await act(() => post(`/api/mail/${cur.provider}/modify`, { ids: [...selected], action }));
    if (r) { toast(`${label}: ${r.done}`); load(); }
  } }, ic ? mcIcon(ic) : null, label);
  const render = () => {
    paintSel();
    if (!rows.length) return listBox.replaceChildren(mcEmpty(ui.q ? "search" : "mail", "No messages", ui.q ? "Nothing matches this search." : "This folder is empty."));
    listBox.replaceChildren(h("div", { class: "mc-list" }, rows.map((m) => {
      const t = triage[m.id];
      const open = () => readDrawer(cur.provider, m.id, load);
      const cb = h("input", { type: "checkbox", class: "mc-cb", "aria-label": `Select message: ${m.subject || "(no subject)"}`, checked: selected.has(m.id), onclick: (e) => { e.stopPropagation(); e.target.checked ? selected.add(m.id) : selected.delete(m.id); paintSel(); } });
      return h("div", { class: "mc-row" + (m.is_read ? "" : " unread"), tabindex: "0", onclick: open, onkeydown: (e) => { if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); open(); } } },
        h("span", { class: "mc-unread-dot", title: m.is_read ? "Read" : "Unread" }, h("span", { class: "mc-sr" }, m.is_read ? "Read" : "Unread")), cb,
        h("div", { class: "mc-from" }, ui.folder === "sent" || ui.folder === "drafts" ? (m.to || "") : m.sender),
        h("div", { class: "mc-subj" }, h("div", { class: "mc-subj-line" }, t ? [tag(t.category.replace("_", " "), TRIAGE_KIND[t.category]), t.priority === "high" ? tag("high", "warn") : null] : null,
          h("b", {}, m.subject || "(no subject)"), h("span", { class: "mc-snip" }, m.snippet || "")), t?.reason ? h("div", { class: "mc-ai-reason" }, icon("spark"), `AI: ${t.action} · ${t.reason}`) : null),
        h("div", { class: "mc-when", title: m.received_at || "" }, m.received_at ? ago(m.received_at) : ""));
    })), ui.next ? h("div", { class: "mc-more" }, h("button", { class: "btn ghost sm", onclick: () => load(true) }, "Load more")) : null);
  };
  async function load(more) {
    if (!more) { listBox.replaceChildren(mcListSkeleton()); selected.clear(); ui.next = null; }
    try {
      const r = await api(`/api/mail/${cur.provider}/messages?folder=${ui.folder}&limit=25&q=${encodeURIComponent(ui.q)}${more && ui.next ? "&page=" + encodeURIComponent(ui.next) : ""}`);
      rows = more ? rows.concat(r.messages) : r.messages; ui.next = r.next; render();
    } catch (e) { listBox.replaceChildren(mcEmpty("alert", "Could not load mail", e.message, h("button", { class: "btn sm", onclick: () => load() }, mcIcon("refresh"), "Try again"))); }
  }
  const runTriage = async (btn) => {
    btn.disabled = true; btn.textContent = "Triaging…";
    const r = await act(() => post(`/api/mail/${cur.provider}/ai/triage`, { folder: ui.folder }));
    btn.disabled = false; btn.replaceChildren(icon("spark"), "AI triage");
    if (r) { triage = state.mailTriage = Object.fromEntries(r.items.map((i) => [i.id, i])); render(); toast(`Triaged ${r.items.length} messages with ${r.model}`); }
  };
  const runAction = async (a) => {
    if (a.type === "reply") {
      const r = await act(() => post(`/api/mail/${cur.provider}/ai/reply`, { id: a.message_id, instruction: a.instruction || "" }));
      if (r) composeDrawer(cur.provider, { to: r.to, subject: r.subject, body: r.body, reply_to_id: r.reply_to_id, warnings: r.warnings, ai_assisted: true }, load);
      return !!r;
    }
    if (a.type === "trash" && !(await confirmBox("Move this message to Trash?", "Move to Trash", true))) return false;
    const ok = await act(() => post(`/api/mail/${cur.provider}/modify`, { id: a.message_id, action: a.type }), "Done");
    if (ok) load();
    return !!ok;
  };
  load();
  const folderSeg = h("div", { class: "mc-seg", role: "group", "aria-label": "Mail folder" }, FOLDERS.map(([id, label]) => h("button", { type: "button", class: ui.folder === id ? "on" : "", "aria-pressed": String(ui.folder === id), onclick: () => { ui.folder = id; state.mailTriage = {}; refresh(); } }, label)));
  return h("div", { class: "mc-page" }, head,
    h("div", { class: "mc-mail-bar" },
      connected.length > 1 ? h("label", { class: "mc-acct" }, h("span", { class: "mc-sr" }, "Mailbox"), mcIcon(MC_BRAND_OF[cur.provider] || "server"),
        h("select", { onchange: (e) => { ui.provider = e.target.value; state.mailTriage = {}; refresh(); } }, connected.map((p) => h("option", { value: p.provider, selected: p.provider === cur.provider }, MAIL_LABEL[p.provider]))))
        : h("span", { class: "mc-acct" }, mcIcon(MC_BRAND_OF[cur.provider] || "server"), h("span", {}, MAIL_LABEL[cur.provider]), cur.account ? h("span", { class: "mc-mono mc-acct-id" }, cur.account) : null),
      folderSeg),
    h("div", { class: "mc-mail-grid" },
      h("div", { class: "card mc-mailcard" },
        h("div", { class: "mc-mail-toolbar" },
          h("div", { class: "mc-search" }, mcIcon("search"), search, h("button", { class: "btn sm", "aria-label": "Search", onclick: () => { ui.q = search.value; load(); } }, "Search")),
          h("button", { class: "btn sm ghost", title: "Refresh", "aria-label": "Refresh", onclick: () => load() }, mcIcon("refresh"), h("span", { class: "mc-hide-sm" }, "Refresh")),
          canWrite() ? h("div", { class: "mc-bulk" }, selCount, bulk("mark_read", "Mark read", "envelopeOpen"), bulk("archive", "Archive", "archive"), bulk("trash", "Trash", "trash"),
            h("button", { class: "btn sm", onclick: (e) => runTriage(e.currentTarget) }, icon("spark"), "AI triage")) : null),
        listBox),
      h("div", { class: "mc-mail-side" },
        canWrite() ? assistantCard("mail", "e.g. Draft replies to recruiters and archive job alerts", () => ({ provider: cur.provider, folder: ui.folder }), runAction,
          ["Reply to interview invites", "Archive newsletters and job alerts", "Mark everything from recruiters as read"]) : null,
        h("details", { class: "card mc-disclosure mc-side-manage" }, h("summary", {}, mcIcon("chevron", "mc-chev"), h("b", {}, "Mailboxes & sign-in")), h("div", { class: "mc-side-body" }, manage())))));
};

// ---------- GitHub ----------
PAGES.github = async () => {
  const st = await api("/api/github/status");
  const head = (...a) => pageHead("GitHub", "Sign in, edit your profile, README and repositories, and let AI optimise them for recruiters. Every change asks you first.", ...a);
  if (!st.connected || st.needs_reconnect) {
    const token = h("input", { type: "password", autocomplete: "off", placeholder: "github_pat_ or ghp_ token" });
    const deviceBox = h("div");
    const deviceKey = "careeros.github.device-flow";
    const showDevice = (record) => {
      deviceBox.replaceChildren(h("div", { class: "card", style: "margin-top:12px" }, h("div", {}, "1. Open ", extLink(record.verification_uri, record.verification_uri)),
        h("div", { style: "margin-top:6px" }, "2. Enter this code: ", h("b", { class: "mono", style: "font-size:20px;letter-spacing:2px" }, record.user_code), " ", h("button", { class: "btn sm", onclick: () => copy(record.user_code) }, "Copy")),
        h("div", { class: "mute", style: "margin-top:6px" }, "Waiting for approval on GitHub. This sign-in resumes if you return or reload.")));
    };
    const pollDevice = async (record) => {
      showDevice(record);
      let interval = (record.interval || 5) * 1000;
      const tick = async () => {
        if (Date.now() >= record.expires_at) { sessionStorage.removeItem(deviceKey); return deviceBox.replaceChildren(empty("Sign-in expired", "Start again to get a new code.")); }
        if (state.page !== "github") return;
        try {
          const result = await post("/api/github/device/poll", { handle: record.handle });
          if (result.status === "connected") { sessionStorage.removeItem(deviceKey); toast("GitHub connected"); return refresh(); }
          if (result.status === "denied" || result.status === "expired") { sessionStorage.removeItem(deviceKey); return deviceBox.replaceChildren(empty(`Sign-in ${result.status}`, "Start again to get a new code.")); }
          interval = (result.interval || interval / 1000) * 1000;
        } catch (e) { return deviceBox.replaceChildren(empty("Sign-in failed", e.message)); }
        setTimeout(tick, interval);
      };
      setTimeout(tick, interval);
    };
    const startDevice = async () => {
      const result = await act(() => post("/api/github/device/start", { private_repos: priv.checked }));
      if (!result) return;
      const record = { handle: result.handle, user_code: result.user_code, verification_uri: result.verification_uri,
        interval: result.interval || 5, expires_at: Date.now() + (result.expires_in || 900) * 1000 };
      sessionStorage.setItem(deviceKey, JSON.stringify(record));
      pollDevice(record);
    };
    const priv = h("input", { type: "checkbox" });
    const ghId = h("input", { placeholder: "Ov23… or Iv1… client ID", autocomplete: "off" });
    const deviceSetup = state.user?.role === "admin" ? setupCard({ title: "One-time setup: register a GitHub OAuth App", open: !st.configured, saveLabel: "Save client ID",
      steps: [["Open ", extLink("https://github.com/settings/applications/new", "GitHub → New OAuth App"), "."],
        "Application name: CareerOS. Homepage URL and callback URL: any valid URL, for example http://127.0.0.1 (they are not used).",
        "After creating it, tick “Enable Device Flow” on the app page and save.",
        "Copy the Client ID (no secret is needed) and paste it below."],
      fields: [["Client ID", ghId]],
      onSave: async () => { if (!ghId.value.trim()) return toast("Paste the client ID first", true); if (await act(() => put("/api/admin/github-oauth", { client_id: ghId.value.trim() }), "GitHub app saved")) refresh(); } })
      : h("div", { class: "card" }, h("h3", {}, "GitHub OAuth app setup"), h("p", { class: "mute" }, state.user?.role === "viewer" ? "Viewer access is read-only. Ask an operator to connect GitHub; an administrator must configure the OAuth app." : "An administrator must configure the GitHub OAuth app. Ask your admin to add its client ID."));
    const tokenCard = h("div", { class: "card ai-card" }, h("h3", { style: "margin:0 0 6px" }, "Connect with a personal access token"), h("div", { class: "mute", style: "margin-bottom:6px" }, "Fastest way — no app registration needed."),
      h("ol", { style: "margin:6px 0 6px 20px;padding:0" },
        h("li", {}, extLink("https://github.com/settings/personal-access-tokens/new", "Create a fine-grained token"), " (pick an expiry; “All repositories” or the ones you want)."),
        h("li", {}, "Permissions: Account → Profile: read & write; Repository → Contents, Metadata and Administration: read & write."),
        h("li", {}, "Paste it below. Classic tokens (", extLink("https://github.com/settings/tokens/new?scopes=read:user,user,public_repo&description=CareerOS", "create one"), ") also work.")),
      field("Token", token), h("div", { class: "mute", style: "font-size:12px;margin-top:4px" }, "Stored encrypted in the Vault and never shown again. Don't paste tokens into chat."),
      canWrite() ? h("button", { class: "btn pri", style: "margin-top:10px", onclick: async () => { if (await act(() => post("/api/github/token", { token: token.value }), "GitHub connected")) { token.value = ""; refresh(); } } }, "Connect") : h("p", { class: "mute" }, "Your account is read-only; ask an operator or admin to connect."));
    const savedDevice = sessionStorage.getItem(deviceKey);
    if (savedDevice) { try { const record = JSON.parse(savedDevice); if (record.expires_at > Date.now()) setTimeout(() => pollDevice(record), 0); else sessionStorage.removeItem(deviceKey); } catch { sessionStorage.removeItem(deviceKey); } }
    return h("div", {}, head(), h("div", { class: "grid g2", style: "align-items:start" }, tokenCard,
      h("div", { class: "grid" },
        h("div", { class: "card" }, st.needs_reconnect ? h("div", { class: "warnbox" }, "GitHub rejected the saved token. Reconnect with a new token or device authorization.") : null,
          h("h3", { style: "margin:0 0 6px" }, "Or sign in with GitHub (device code)"),
          st.configured ? [h("p", { class: "mute" }, "Approve CareerOS on github.com with a one-time code. Grants profile edit and public repository access."),
            h("label", { class: "row" }, priv, "Also allow private repositories"), canWrite() ? h("button", { class: "btn pri", style: "margin-top:10px", onclick: startDevice }, icon("github"), "Sign in with GitHub") : null, deviceBox]
            : h("p", { class: "mute", style: "margin:0" }, "Needs a one-time OAuth App registration — follow the steps below, or just use a token.")),
        deviceSetup)));
  }

  let profile, repos;
  try { [profile, repos] = await Promise.all([api("/api/github/profile"), api("/api/github/repos?limit=500")]); }
  catch (e) {
    if (/rejected the token/i.test(e.message)) return h("div", {}, head(), h("div", { class: "card" }, h("h3", {}, "GitHub token rejected - reconnect required"),
      h("p", { class: "mute" }, "GitHub rejected the saved credential. Connect a replacement token or use device authorization."),
      canWrite() ? h("button", { class: "btn pri", onclick: refresh }, "Reconnect GitHub") : h("p", { class: "mute" }, "Ask an operator to reconnect GitHub.")));
    return h("div", {}, head(h("button", { class: "btn ghost", onclick: async () => { if (await act(() => del("/api/github/connection"))) refresh(); } }, "Disconnect")), empty("Could not load GitHub", e.message));
  }

  const f = {}; const inp = (k, ph) => (f[k] = h("input", { value: profile[k] ?? "", placeholder: ph || "" }));
  const bio = f.bio = h("textarea", { rows: 2 }); bio.value = profile.bio || "";
  const hire = f.hireable = h("input", { type: "checkbox", checked: !!profile.hireable });
  const saveProfile = async () => {
    const body = { name: f.name.value, bio: bio.value, company: f.company.value, location: f.location.value, blog: f.blog.value, twitter_username: f.twitter_username.value, hireable: hire.checked };
    if (!(await confirmBox("Update your public GitHub profile?", "Update profile"))) return;
    if (await act(() => patch("/api/github/profile", { ...body, confirm: true }), "Profile updated")) refresh();
  };
  const profileCard = h("div", { class: "card" }, h("div", { class: "row sp" }, h("div", {}, h("h3", { style: "margin:0" }, profile.name || profile.login), h("div", { class: "mute" }, "@", profile.login, " · ", profile.public_repos, " public repos · ", profile.followers, " followers")),
    h("div", { class: "row" }, extLink(profile.html_url, "View on GitHub"), canWrite() ? h("button", { class: "btn ghost sm", onclick: async () => { if (await confirmBox("Disconnect GitHub? The token is removed from the Vault.", "Disconnect", true) && await act(() => del("/api/github/connection"))) refresh(); } }, "Disconnect") : null)),
    h("div", { class: "grid g2", style: "margin-top:12px" }, field("Name", inp("name")), field("Company", inp("company")), field("Location", inp("location")), field("Website", inp("blog", "https://…")), field("X / Twitter username", inp("twitter_username"))),
    h("div", { style: "margin-top:10px" }, field("Bio", bio), counter(bio, 160)),
    h("label", { class: "row", style: "margin-top:8px" }, hire, "Available for hire"),
    canWrite() && st.can_write_profile ? h("button", { class: "btn pri", style: "margin-top:12px", onclick: saveProfile }, "Save profile…") : h("p", { class: "mute" }, "Read-only: the token lacks the 'user' permission."));

  const readmeEditor = h("textarea", { rows: 14, class: "mono", placeholder: "Loading profile README…" });
  const readmeState = h("span", { class: "mute" });
  api("/api/github/profile-readme").then((r) => { readmeEditor.value = r.readme?.content || ""; readmeState.textContent = r.exists ? `${r.owner}/${r.repo}` : `No ${profile.login}/${profile.login} repository yet — saving creates it`; }).catch((e) => { readmeState.textContent = e.message; });
  const commitProfileReadme = async () => {
    if (!(await confirmBox(`Commit README.md to ${profile.login}/${profile.login}?`, "Commit"))) return;
    if (await act(() => put("/api/github/readme", { profile: true, content: readmeEditor.value, message: "Update profile README via CareerOS", confirm: true, ai_assisted: !!readmeEditor.dataset.ai }), "Profile README committed")) delete readmeEditor.dataset.ai;
  };
  const readmeCard = h("div", { class: "card" }, h("div", { class: "row sp" }, h("h3", { style: "margin:0" }, "Profile README"), readmeState), h("div", { style: "margin-top:8px" }, readmeEditor),
    canWrite() ? h("button", { class: "btn pri", style: "margin-top:10px", onclick: commitProfileReadme }, "Commit README…") : null);

  const goal = h("input", { placeholder: "Target role, e.g. Backend engineer (Python, cloud)" });
  const optOut = h("div");
  const applyRepo = async (s, what) => {
    const body = what === "topics" ? { repo: s.full_name, topics: s.topics } : { repo: s.full_name, description: s.description };
    if (!(await confirmBox(`Update ${what} of ${s.full_name}?`, "Update"))) return false;
    return !!(await act(() => patch("/api/github/repos", { ...body, confirm: true }), "Repository updated"));
  };
  const optimize = async (btn) => {
    btn.disabled = true; optOut.replaceChildren(h("span", { class: "mute" }, "Reviewing your profile and repositories…"));
    const r = await act(() => post("/api/github/ai/optimize", { goal: goal.value }));
    btn.disabled = false;
    if (!r) return optOut.replaceChildren();
    optOut.replaceChildren(h("div", { class: "mute", style: "margin:8px 0" }, `Suggestions by ${r.model}`), warnList(r.warnings),
      r.bio ? h("div", { class: "sugg" }, h("b", {}, "Bio"), h("div", { class: "mute" }, "Now: ", r.current.bio || "(empty)"), h("div", {}, r.bio),
        h("button", { class: "btn sm", onclick: () => { bio.value = r.bio; bio.dispatchEvent(new Event("input")); bio.scrollIntoView({ behavior: "smooth" }); toast("Bio placed in the profile form — review and save"); } }, "Use this bio")) : null,
      r.profile_readme ? h("div", { class: "sugg" }, h("b", {}, "Profile README"), h("pre", { class: "mono", style: "white-space:pre-wrap;max-height:220px;overflow:auto" }, r.profile_readme),
        h("button", { class: "btn sm", onclick: () => { readmeEditor.value = r.profile_readme; readmeEditor.dataset.ai = "1"; readmeEditor.scrollIntoView({ behavior: "smooth" }); toast("README placed in the editor — review and commit"); } }, "Use in editor")) : null,
      r.repos.length ? h("div", { class: "sugg" }, h("b", {}, "Repositories"), r.repos.map((s) => h("div", { class: "act-row" },
        h("div", {}, h("b", {}, s.full_name), h("div", { class: "mute" }, "Now: ", s.current.description || "(no description)"), s.description ? h("div", {}, s.description) : null, h("div", {}, s.topics.map((t) => tag(t)))),
        canWrite() ? h("div", { class: "row" }, s.description ? h("button", { class: "btn sm", onclick: async (e) => { if (await applyRepo(s, "description")) e.target.replaceWith(tag("description ✓", "good")); } }, "Apply description") : null,
          s.topics.length ? h("button", { class: "btn sm", onclick: async (e) => { if (await applyRepo(s, "topics")) e.target.replaceWith(tag("topics ✓", "good")); } }, "Apply topics") : null) : null))) : null,
      r.tips.length ? h("div", { class: "sugg" }, h("b", {}, "Tips"), h("ul", {}, r.tips.map((t) => h("li", {}, t)))) : null);
  };
  const aiCard = h("div", { class: "card ai-card" }, h("h3", { style: "margin:0 0 6px" }, icon("spark"), " AI profile optimiser"),
    h("p", { class: "mute" }, "Suggests a recruiter-friendly bio, profile README, repository descriptions and topics from your verified facts and real repos."),
    h("div", { class: "row" }, goal, canWrite() ? h("button", { class: "btn pri", onclick: (e) => optimize(e.currentTarget) }, icon("spark"), "Optimise") : null), optOut);

  const repoDrawer = (r) => drawer(async (box, close) => {
    const desc = h("textarea", { rows: 2 }); desc.value = r.description || "";
    const home = h("input", { value: r.homepage || "", placeholder: "https://…" });
    const topics = h("input", { value: (r.topics || []).join(", "), placeholder: "python, fastapi, machine-learning" });
    const readme = h("textarea", { rows: 14, class: "mono", placeholder: "Loading README…" });
    api(`/api/github/readme?repo=${encodeURIComponent(r.full_name)}`).then((x) => { readme.value = x.readme?.content || ""; if (!x.readme) readme.placeholder = "No README yet — saving creates README.md"; }).catch((e) => { readme.placeholder = e.message; });
    box.append(h("div", { class: "row sp" }, h("h2", { style: "margin:0" }, r.full_name), extLink(r.html_url, "Open")),
      h("div", { class: "mute" }, [r.private ? "private" : "public", r.language, `★ ${r.stargazers_count}`, r.fork ? "fork" : null, r.archived ? "archived" : null].filter(Boolean).join(" · ")),
      field("Description", desc), counter(desc, 350), field("Website", home), field("Topics (comma separated)", topics),
      canWrite() ? h("button", { class: "btn pri", style: "margin-top:10px", onclick: async () => {
        if (!(await confirmBox(`Update ${r.full_name}?`, "Update"))) return;
        if (await act(() => patch("/api/github/repos", { repo: r.full_name, description: desc.value, homepage: home.value, topics: topics.value.split(",").map((t) => t.trim()).filter(Boolean), confirm: true }), "Repository updated")) { close(); refresh(); }
      } }, "Save details…") : null,
      h("h3", { style: "margin:18px 0 6px" }, "README.md"), readme,
      canWrite() ? h("button", { class: "btn pri", style: "margin-top:10px", onclick: async () => {
        if (!(await confirmBox(`Commit README.md to ${r.full_name}?`, "Commit"))) return;
        await act(() => put("/api/github/readme", { repo: r.full_name, content: readme.value, message: "Update README via CareerOS", confirm: true }), "README committed");
      } }, "Commit README…") : null);
  });
  const repoTable = repos.length ? table([
    { label: "Repository", render: (r) => h("div", {}, h("b", {}, r.name), r.private ? [" ", tag("private")] : null, r.fork ? [" ", tag("fork")] : null, h("div", { class: "mute" }, r.description || "No description")) },
    { label: "Topics", render: (r) => (r.topics || []).length ? r.topics.slice(0, 5).map((t) => tag(t)) : h("span", { class: "mute" }, "none") },
    { label: "Language", render: (r) => r.language || "–" }, { label: "★", key: "stargazers_count" }, { label: "Updated", render: (r) => ago(r.updated_at) }], repos, repoDrawer) : empty("No repositories", "Create one on GitHub.");

  const runAction = async (a) => {
    if (a.type === "update_bio") { if (!(await confirmBox(`Set your bio to: "${a.value}"?`, "Update bio"))) return false; return !!(await act(() => patch("/api/github/profile", { bio: a.value, confirm: true }), "Bio updated")); }
    if (a.type === "update_repo_description") { if (!(await confirmBox(`Update ${a.repo} description?`, "Update"))) return false; return !!(await act(() => patch("/api/github/repos", { repo: a.repo, description: a.value, confirm: true }), "Updated")); }
    if (a.type === "set_topics") { if (!(await confirmBox(`Set topics of ${a.repo} to ${a.topics.join(", ")}?`, "Update"))) return false; return !!(await act(() => patch("/api/github/repos", { repo: a.repo, topics: a.topics, confirm: true }), "Topics updated")); }
    if (a.type === "optimize_profile") { aiCard.scrollIntoView({ behavior: "smooth" }); await optimize(aiCard.querySelector(".btn.pri")); return true; }
    return false;
  };

  return h("div", {}, head(),
    h("div", { class: "grid", style: "grid-template-columns:minmax(0,1fr) 360px;align-items:start" },
      h("div", { class: "grid" }, profileCard, aiCard, readmeCard, h("div", { class: "card" }, h("h3", { style: "margin:0 0 8px" }, `Repositories (${repos.length})`), repoTable)),
      h("div", { class: "grid" }, canWrite() ? assistantCard("github", "e.g. Add topics to my Python repos and write descriptions where missing", () => ({}), runAction,
        ["Write descriptions for repos that have none", "Add relevant topics to all my repos", "Improve my bio for backend roles"]) : null,
        h("div", { class: "card" }, h("h3", { style: "margin:0 0 6px" }, "Connection"), h("div", { class: "mute" }, `${st.kind === "oauth" ? "Signed in with GitHub" : "Personal access token"} · @${st.login}`),
          st.scopes.length ? h("div", { style: "margin-top:6px" }, st.scopes.map((x) => tag(x))) : h("div", { class: "mute", style: "font-size:12px" }, "Fine-grained token: permissions are checked by GitHub on each change.")))));
};

// ---------- LinkedIn ----------
PAGES.linkedin = async () => {
  const st = await api("/api/linkedin/status");
  const head = pageHead("LinkedIn", "Sign in, publish posts, and optimise your profile with AI — using LinkedIn's official API only.",
    extLink("https://www.linkedin.com/in/me/", "Open my LinkedIn profile"));
  const limits = h("div", { class: "card", style: "border-left:3px solid var(--warn)" }, h("b", {}, "What LinkedIn allows: "),
    "LinkedIn's official API lets apps sign you in and publish posts for you. It does not allow apps to edit your profile, read or send messages, or manage connections, and its terms forbid bots and automation extensions. ",
    "So CareerOS writes optimised profile sections for you to paste in (one click to copy), and publishes posts only after you approve them.");

  let connectCard;
  if (st.connected) {
    connectCard = h("div", { class: "card" }, h("div", { class: "row sp" }, h("div", {}, h("h3", { style: "margin:0" }, st.name || "LinkedIn member"), h("div", { class: "mute sens" }, st.email || ""),
      h("div", { style: "margin-top:4px" }, st.expired ? tag("sign-in expired", "bad") : tag("connected", "good"), " ", st.can_post ? tag("can post", "info") : tag("no posting permission", "warn")),
      h("div", { class: "mute", style: "font-size:12px;margin-top:4px" }, st.expires_at ? `Expires ${fmt.dateTime(st.expires_at * 1000)} (${st.days_left} day(s) left)` : "Expiration unknown")),
      canWrite() ? h("div", { class: "row" }, st.expired ? h("button", { class: "btn pri", onclick: async () => { const r = await act(() => post("/api/linkedin/connect")); if (r?.authorization_url) location.assign(r.authorization_url); } }, "Sign in again") : h("button", { class: "btn", onclick: async () => { if (await act(() => post("/api/linkedin/refresh"), "LinkedIn profile refreshed")) refresh(); } }, "Refresh profile"),
        h("button", { class: "btn ghost sm", onclick: async () => { if (await confirmBox("Disconnect LinkedIn?", "Disconnect", true) && await act(() => del("/api/linkedin/connection"))) refresh(); } }, "Disconnect")) : h("p", { class: "mute" }, "Viewer access is read-only. Ask an operator to refresh, sign in again or disconnect LinkedIn.")));
  } else {
    const liId = h("input", { placeholder: "LinkedIn client ID", autocomplete: "off" });
    const liSecret = h("input", { type: "password", autocomplete: "new-password", placeholder: "LinkedIn client secret" });
    connectCard = h("div", { class: "grid" }, redirectNotice(st.diagnostics, st.redirect_uri),
      h("div", { class: "card" }, h("h3", { style: "margin:0 0 6px" }, "Sign in with LinkedIn"),
      st.configured ? [h("p", { class: "mute" }, "Grants your name, email and permission to publish posts you approve."),
        canWrite() ? h("button", { class: "btn pri", onclick: async () => { const r = await act(() => post("/api/linkedin/connect")); if (r?.authorization_url) location.assign(r.authorization_url); } }, icon("linkedin"), "Sign in with LinkedIn") : null]
        : h("p", { class: "mute", style: "margin:0" }, "LinkedIn has no personal-token option: signing in needs a LinkedIn developer app that you create once (free, about 5 minutes). Follow the steps below. The profile optimiser and post writer work without signing in — copy and paste the results.")),
      st.configured || state.user?.role !== "admin" ? (st.configured ? null : h("p", { class: "mute" }, state.user?.role === "viewer" ? "Viewer access is read-only. Ask an operator to connect LinkedIn; an administrator must configure the LinkedIn app." : "An administrator must configure LinkedIn sign-in. Ask your admin to add the client ID and secret.")) : setupCard({ title: "One-time setup: create a LinkedIn app", saveLabel: "Save app",
        steps: [["Open ", extLink("https://www.linkedin.com/developers/apps/new", "LinkedIn Developers → Create app"), ". LinkedIn requires a Company Page to associate (you can create a free placeholder page)."],
          "Products tab: request “Sign In with LinkedIn using OpenID Connect” and “Share on LinkedIn”.",
          ["Auth tab: add this Authorized redirect URL exactly, then copy the Client ID and Primary Client Secret."]],
        copies: [["Redirect URL", st.redirect_uri]], fields: [["Client ID", liId], ["Client secret", liSecret]],
        onSave: async () => { if (!liId.value.trim() || !liSecret.value.trim()) return toast("Enter both the client ID and the client secret", true);
          if (await act(() => put("/api/admin/linkedin-oauth", { client_id: liId.value.trim(), client_secret: liSecret.value.trim() }), "LinkedIn app saved")) refresh(); } }));
  }

  // Post composer
  const text = h("textarea", { rows: 9, placeholder: "Write your post…" });
  const vis = h("select", {}, h("option", { value: "PUBLIC" }, "Anyone"), h("option", { value: "CONNECTIONS" }, "Connections only"));
  const topic = h("input", { placeholder: "e.g. I just finished a project using FastAPI and Postgres" });
  const tone = h("select", {}, ["professional", "friendly", "storytelling", "concise"].map((t) => h("option", { value: t }, t)));
  const postWarn = h("div"); let postAi = false;
  const draftPost = async (btn, t) => {
    if (t) topic.value = t;
    btn.disabled = true; const r = await act(() => post("/api/linkedin/ai/post", { topic: topic.value, tone: tone.value })); btn.disabled = false;
    if (r) { text.value = r.text; text.dispatchEvent(new Event("input")); postAi = true; postWarn.replaceChildren(warnList(r.warnings) || h("div", { class: "mute" }, `Drafted by ${r.model}. Review before publishing.`)); }
    return !!r;
  };
  const publish = async () => {
    if (!text.value.trim()) return toast("Write something first", true);
    if (!(await confirmBox(`Publish this post on LinkedIn (${vis.value === "PUBLIC" ? "anyone" : "connections"})?`, "Publish"))) return;
    const r = await act(() => post("/api/linkedin/post", { text: text.value, visibility: vis.value, confirm: true, ai_assisted: postAi }), "Published on LinkedIn");
    if (r) { text.value = ""; postWarn.replaceChildren(r.url ? extLink(r.url, "View post") : ""); }
  };
  const draftBtn = h("button", { class: "btn", onclick: (e) => draftPost(e.currentTarget) }, icon("spark"), "Write with AI");
  const postCard = h("div", { class: "card" }, h("h3", { style: "margin:0 0 6px" }, "Create a post"),
    h("div", { class: "card ai-card", style: "margin-bottom:10px" }, h("div", { class: "row" }, topic, tone, draftBtn)),
    postWarn, text, h("div", { class: "row sp", style: "margin-top:8px" }, counter(text, 3000), h("div", { class: "row" }, vis,
      h("button", { class: "btn", onclick: () => copy(text.value) }, "Copy"),
      canWrite() && st.connected && st.can_post && !st.expired ? h("button", { class: "btn pri", onclick: publish }, "Publish…") : h("span", { class: "mute" }, "Sign in to publish, or copy and post manually"))));

  // Profile optimiser
  const role = h("input", { placeholder: "Target role, e.g. Senior Data Engineer" });
  const optOut = h("div");
  const copyBlock = (title, body, limit) => h("div", { class: "sugg" }, h("div", { class: "row sp" }, h("b", {}, title), h("div", { class: "row" }, limit ? h("span", { class: "mute", style: "font-size:12px" }, `${body.length}/${limit}`) : null, h("button", { class: "btn sm", onclick: () => copy(body) }, "Copy"))), h("div", { class: "msg-body", style: "max-height:none" }, body));
  const optimize = async (btn, r0) => {
    if (r0) role.value = r0;
    btn.disabled = true; optOut.replaceChildren(h("span", { class: "mute" }, "Writing from your verified facts…"));
    const r = await act(() => post("/api/linkedin/ai/optimize", { target_role: role.value })); btn.disabled = false;
    if (!r) { optOut.replaceChildren(); return false; }
    optOut.replaceChildren(h("div", { class: "mute", style: "margin:8px 0" }, `By ${r.model}. Paste each section into LinkedIn → your profile → edit (pencil icons).`), warnList(r.warnings),
      r.headline ? copyBlock("Headline", r.headline, 220) : null, r.about ? copyBlock("About", r.about, 2600) : null,
      r.skills.length ? h("div", { class: "sugg" }, h("div", { class: "row sp" }, h("b", {}, "Skills"), h("button", { class: "btn sm", onclick: () => copy(r.skills.join(", ")) }, "Copy")), h("div", {}, r.skills.map((s) => tag(s)))) : null,
      r.experience.map((e) => [copyBlock(`Experience: ${e.title}`, e.bullets.map((b) => "• " + b).join("\n")), warnList(e.warnings)]),
      r.tips.length ? h("div", { class: "sugg" }, h("b", {}, "Tips"), h("ul", {}, r.tips.map((t) => h("li", {}, t)))) : null,
      h("div", { class: "row", style: "margin-top:8px" }, extLink("https://www.linkedin.com/in/me/", "Open my profile to paste")));
    return true;
  };
  const optBtn = h("button", { class: "btn pri", onclick: (e) => optimize(e.currentTarget) }, icon("spark"), "Optimise profile");
  const optCard = h("div", { class: "card ai-card" }, h("h3", { style: "margin:0 0 6px" }, icon("spark"), " AI profile optimiser"),
    h("p", { class: "mute" }, "Headline, About, Skills and experience bullets written only from your verified facts in Profile & facts."),
    h("div", { class: "row" }, role, canWrite() ? optBtn : null), optOut);

  const runAction = async (a) => {
    if (a.type === "draft_post") { postCard.scrollIntoView({ behavior: "smooth" }); return draftPost(draftBtn, a.topic); }
    if (a.type === "optimize_profile") { optCard.scrollIntoView({ behavior: "smooth" }); return optimize(optBtn, a.target_role); }
    return false;
  };
  return h("div", {}, head, limits,
    h("div", { class: "grid", style: "grid-template-columns:minmax(0,1fr) 360px;align-items:start;margin-top:16px" },
      h("div", { class: "grid" }, optCard, postCard),
      h("div", { class: "grid" }, connectCard, canWrite() ? assistantCard("linkedin", "e.g. Write a post about my new certification and optimise my profile for ML roles", () => ({}), runAction,
        ["Draft a post announcing I'm open to work", "Optimise my profile for backend roles"]) : null)));
};

// ---------- Admin: GitHub & LinkedIn app registration (rendered inside AI & APIs) ----------
function connectorAppsCard() {
  const box = h("div", { class: "card" }, skeleton());
  api("/api/admin/connectors").then((d) => {
    const gh = h("input", { value: d.github.client_id || "", placeholder: "GitHub OAuth App client ID (Iv1… / Ov23…)" });
    const li = h("input", { value: d.linkedin.client_id || "", placeholder: "LinkedIn client ID" });
    const sec = h("input", { type: "password", autocomplete: "new-password", placeholder: d.linkedin.has_secret ? "•••••••• saved — type to replace" : "LinkedIn client secret" });
    box.replaceChildren(h("div", { class: "grid g2" },
      h("div", {}, h("h3", { style: "margin:0 0 6px" }, "GitHub"), h("p", { class: "mute" }, "Create an OAuth App at ", extLink("https://github.com/settings/developers", "GitHub Developer settings"), " and tick ", h("b", {}, "Enable Device Flow"), ". Any homepage/callback URL works; no secret is needed. Users can also connect with a personal access token instead."),
        field("Client ID", gh), h("button", { class: "btn pri", style: "margin-top:10px", onclick: async () => { if (await act(() => put("/api/admin/github-oauth", { client_id: gh.value }), "GitHub app saved")) refresh(); } }, "Save")),
      h("div", {}, h("h3", { style: "margin:0 0 6px" }, "LinkedIn"), h("p", { class: "mute" }, "Create an app at ", extLink("https://www.linkedin.com/developers/apps", "LinkedIn Developers"), ", add the products ", h("b", {}, "Sign In with LinkedIn using OpenID Connect"), " and ", h("b", {}, "Share on LinkedIn"), ", and register this redirect URL:"),
        h("pre", { class: "mono", style: "white-space:pre-wrap" }, d.linkedin.redirect_uri),
        field("Client ID", li), field("Client secret (stored encrypted in the Vault)", sec),
        h("button", { class: "btn pri", style: "margin-top:10px", onclick: async () => { if (await act(() => put("/api/admin/linkedin-oauth", { client_id: li.value, client_secret: sec.value }), "LinkedIn app saved")) refresh(); } }, "Save"))));
  }).catch((e) => box.replaceChildren(empty("Could not load", e.message)));
  return box;
}

// ---------- Pipeline ----------
PAGES.pipeline = async () => {
  const apps = await api("/api/applications");
  const open = async (a) => { const d = await api(`/api/applications/${a.id}`); drawer((box, close) => box.append(h("h2", { style: "margin:0" }, a.title), h("div", { class: "mute" }, a.company), h("div", { style: "margin:12px 0" }, tag(d.state, stateKind(d.state))),
    h("div", { class: "chips" }, (NEXT[d.state] || []).map((s) => h("button", { class: "btn sm", onclick: async () => { const ev = s === "SUBMITTED_VERIFIED" ? await modal("Evidence", [{ label: "Evidence" }], "Save") : [""]; if (!ev) return; if (await act(() => post(`/api/applications/${a.id}/transition`, { to: s, evidence: ev[0] || undefined }), "Moved to " + s)) { close(); refresh(); } } }, "→ " + s.toLowerCase().replaceAll("_", " ")))),
    h("h3", { style: "margin-top:20px" }, "Timeline"), h("div", { class: "tl" }, d.events.map((e) => h("div", {}, h("b", {}, `${e.from_state || "—"} → ${e.to_state}`), h("div", { class: "mute" }, `${e.actor} · ${ago(e.at)}${e.note ? " · " + e.note : ""}`)))))); };
  return h("div", {}, pageHead("Pipeline", "Every application and where it stands."), apps.length ? h("div", { class: "board" }, STATES.map((s) => { const items = apps.filter((a) => a.state === s);
    return h("div", { class: "col" }, h("h4", {}, s.replaceAll("_", " "), h("span", {}, items.length)), items.map((a) => h("div", { class: "kc", onclick: () => open(a) }, h("div", { style: "font-weight:600" }, a.title), h("div", { class: "mute" }, a.company), h("div", { class: "row", style: "margin-top:6px" }, verdictTag(a.verdict), a.score != null ? tag(Math.round(a.score)) : null)))); })) : empty("No applications yet", "Prepare one from the Jobs page or run autopilot."));
};

// ---------- Profile ----------
const aiNote = (r) => { if (!r || !r.ai) return;
  if (r.ai.ok) toast(`AI proposed ${r.ai.added} more fact(s) with exact quotes${r.ai.rejected?.length ? `; ${r.ai.rejected.length} unsupported suggestion(s) discarded` : ""}. Review and verify them.`);
  else toast(`AI import skipped: ${r.ai.error}`, true); };
PAGES.profile = async () => {
  const [facts, prof] = await Promise.all([api("/api/facts"), api("/api/profile")]);
  const text = h("textarea", { style: "min-height:180px", placeholder: "Paste your resume as plain text. CareerOS proposes facts with the source line as evidence; nothing is used until you verify it." });
  const name = h("input", { value: prof.name, placeholder: "Full name (shown on resumes)" });
  const upload = h("input", { type: "file", accept: ".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document", style: "display:none", onchange: async (e) => {
    const file = e.target.files[0]; e.target.value = ""; if (!file) return;
    if (file.size > 5 * 1024 * 1024) { toast("The file is larger than 5 MB", true); return; }
    const r = await act(async () => {
      const res = await fetch(`/api/profile/import-file?name=${encodeURIComponent(file.name.slice(0, 200))}`, { method: "POST", credentials: "same-origin", headers: { "X-CSRF-Token": state.csrf, "Content-Type": "application/octet-stream" }, body: file });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : `Upload failed (${res.status})`);
      return data;
    }, "Facts proposed from file");
    aiNote(r);
    if (r) refresh();
  } });
  const proposed = facts.filter((f) => f.status === "proposed"), picked = new Set(proposed.map((f) => f.id));
  const factRow = (f) => h("tr", {}, h("td", {}, f.status === "proposed" ? h("input", { type: "checkbox", checked: true, style: "width:auto", onchange: (e) => (e.target.checked ? picked.add(f.id) : picked.delete(f.id)) }) : null),
    h("td", {}, tag(f.kind)), h("td", {}, h("b", {}, f.subject), f.body ? h("div", { class: "mute" }, f.body.slice(0, 160)) : null), h("td", {}, tag(f.status, f.status === "verified" ? "good" : f.status === "rejected" ? "bad" : "warn")), h("td", {}, f.evidence_count),
    h("td", {}, f.status !== "verified" ? h("button", { class: "btn sm", onclick: async () => (await act(() => post(`/api/facts/${f.id}/status`, { status: "verified" }), "Verified")) && refresh() }, "Verify") : null,
      h("button", { class: "btn sm ghost bad", onclick: async () => (await act(() => del(`/api/facts/${f.id}`))) && refresh() }, "Delete")));
  return h("div", {}, pageHead("Profile & facts", "Resumes are built only from facts you have verified. Each fact keeps its evidence."),
    h("div", { class: "grid g2" }, h("div", { class: "card" }, h("h3", {}, "Import resume"), text, h("div", { class: "row", style: "margin-top:10px" }, h("button", { class: "btn pri", onclick: async () => { const r = await act(() => post("/api/profile/import", { text: text.value }), "Facts proposed"); aiNote(r); if (r) refresh(); } }, "Extract facts"), upload, h("button", { class: "btn", onclick: () => upload.click() }, "Upload PDF or DOCX"))),
      h("div", { class: "card" }, h("h3", {}, "Identity"), field("Name", name), h("div", { class: "row", style: "margin-top:10px" }, h("button", { class: "btn", onclick: () => act(() => put("/api/profile", { name: name.value }), "Saved") }, "Save"),
        h("button", { class: "btn", onclick: async () => { const v = await modal("Add fact", [{ label: "Kind", type: "select", options: ["skill", "experience", "education", "project", "credential", "contact"] }, { label: "Subject", placeholder: "e.g. Python" }, { label: "Details", type: "textarea" }, { label: "Evidence source", placeholder: "Where this is documented" }], "Add"); if (v && await act(() => post("/api/facts", { kind: v[0], subject: v[1], body: v[2], evidence_source: v[3], evidence_quote: v[3] }), "Fact added")) refresh(); } }, "Add fact manually"))),
    ),
    h("div", { class: "card", style: "margin-top:16px" }, h("div", { class: "row sp" }, h("h3", {}, `Facts (${facts.length})`), proposed.length ? h("button", { class: "btn good", onclick: async () => (await act(() => post("/api/facts/bulk-verify", { ids: [...picked] }), "Selected facts verified")) && refresh() }, icon("check"), `Verify ${proposed.length} proposed`) : null),
      facts.length ? h("div", { class: "tw" }, h("table", {}, h("thead", {}, h("tr", {}, ["", "Kind", "Fact", "Status", "Evidence", ""].map((c) => h("th", {}, c)))), h("tbody", {}, facts.map(factRow)))) : empty("No facts yet", "Import your resume above.")));
};

// ---------- Preferences ----------
PAGES.prefs = async () => {
  const p = await api("/api/prefs"), list = (v) => (Array.isArray(v) ? v.join(", ") : v || "");
  const f = { titles: h("input", { value: list(p.target_titles) }), loc: h("input", { value: list(p.locations) }), sal: h("input", { type: "number", value: p.salary_floor || "" }), et: h("input", { value: list(p.exclude_terms) }), ec: h("input", { value: list(p.exclude_companies) }) };
  let remote = !!p.remote_ok; const split = (v) => v.split(",").map((s) => s.trim()).filter(Boolean);
  return h("div", {}, pageHead("Preferences", "These rules score jobs and act as hard gates."), h("div", { class: "card", style: "max-width:720px" },
    field("Target titles (comma separated)", f.titles), field("Locations", f.loc), h("div", { class: "row sp", style: "margin:14px 0" }, "Remote is fine", toggle(remote, (v) => (remote = v))), field("Minimum salary", f.sal),
    field("Exclude terms (hard gate)", f.et), field("Exclude companies", f.ec),
    h("button", { class: "btn pri", style: "margin-top:16px", onclick: () => act(() => put("/api/prefs", { ...p, target_titles: split(f.titles.value), locations: split(f.loc.value), remote_ok: remote, salary_floor: f.sal.value ? +f.sal.value : null, exclude_terms: split(f.et.value), exclude_companies: split(f.ec.value) }), "Preferences saved and jobs rescored") }, "Save & rescore")));
};

// ---------- Resumes ----------
function resumeBuilder(facts, onSaved) {
  const verified = facts.filter((f) => f.status === "verified");
  const skills = verified.filter((f) => f.kind === "skill");
  const bulletFacts = verified.filter((f) => !["skill", "contact"].includes(f.kind));
  const nameFact = verified.find((f) => f.kind === "contact" && f.subject.startsWith("Name: "));
  const sections = [];
  const groups = [
    { kinds: ["experience"], title: null },
    { kinds: ["project"], title: "Projects" },
    { kinds: ["education", "credential"], title: "Education & credentials" },
    { kinds: ["metric"], title: "Selected impact" },
  ];
  for (const group of groups) {
    const items = verified.filter((f) => group.kinds.includes(f.kind));
    if (!items.length) continue;
    if (group.title) {
      sections.push({ title: group.title, bullets: items.map((f) => ({ text: f.body || f.subject, fact_ids: [f.id] })) });
    } else {
      for (const f of items) {
        const lines = (f.body || f.subject).split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
        sections.push({ title: f.subject, bullets: lines.map((text) => ({ text, fact_ids: [f.id] })) });
      }
    }
  }
  const title = h("input", { value: "My resume", maxlength: 200 });
  const headline = h("input", { value: nameFact ? nameFact.subject.slice(6) : "Resume", maxlength: 300 });
  const headlineIds = nameFact ? [nameFact.id] : [];
  const summary = h("textarea", { placeholder: "Optional short summary. Link every claim to verified facts below." });
  const selectedSkills = new Set(skills.map((f) => f.id));
  const sectionList = h("div", { class: "grid", style: "margin-top:12px" });
  const problems = h("div");
  const preview = h("pre", { class: "rt", style: "max-height:360px" });
  const summaryEvidence = h("div", { class: "chips" });
  const chosenSummaryFacts = new Set();
  const chosenHeadlineFacts = new Set(headlineIds);

  const factChecks = (list, selected, onChange) => h("div", { class: "chips" }, list.map((f) => {
    const check = h("input", { type: "checkbox", checked: selected.has(f.id), style: "width:auto", onchange: (e) => onChange(f.id, e.target.checked) });
    return h("label", { class: "tag", style: "cursor:pointer;white-space:normal" }, check, `${f.subject} (#${f.id})`);
  }));
  const content = () => ({
    headline: headline.value.trim() || "Resume",
    headline_fact_ids: [...chosenHeadlineFacts],
    ...(summary.value.trim() ? { summary: { text: summary.value.trim(), fact_ids: [...chosenSummaryFacts] } } : {}),
    skills: [...selectedSkills],
    sections: sections.map((s) => ({ title: s.title, bullets: s.bullets.map((b) => ({ text: b.text, fact_ids: [...b.fact_ids] })) })),
  });
  const refreshPreview = () => {
    const c = content();
    const lines = [c.headline];
    if (c.summary) lines.push("", c.summary.text);
    if (c.skills.length) lines.push("", "Skills: " + c.skills.map((id) => facts.find((f) => f.id === id)?.subject).filter(Boolean).join(", "));
    for (const s of c.sections) lines.push("", s.title.toUpperCase(), ...s.bullets.map((b) => "- " + b.text));
    preview.textContent = lines.join("\n");
  };
  const addFactChecks = () => {
    summaryEvidence.replaceChildren(factChecks(verified, chosenSummaryFacts, (id, on) => {
      on ? chosenSummaryFacts.add(id) : chosenSummaryFacts.delete(id);
      refreshPreview();
    }));
  };
  const renderSections = () => {
    sectionList.replaceChildren(...sections.map((section, si) => {
      const sectionTitle = h("input", { value: section.title, maxlength: 120, oninput: (e) => { section.title = e.target.value; refreshPreview(); } });
      const bullets = section.bullets.map((bullet, bi) => h("div", { class: "card", style: "box-shadow:none;padding:12px;margin-top:8px" },
        h("textarea", { value: bullet.text, placeholder: "Resume bullet", oninput: (e) => { bullet.text = e.target.value; refreshPreview(); } }),
        h("label", { class: "f" }, "Evidence for this bullet"),
        factChecks(verified, new Set(bullet.fact_ids), (id, on) => {
          bullet.fact_ids = on ? [...new Set([...bullet.fact_ids, id])] : bullet.fact_ids.filter((fid) => fid !== id);
          refreshPreview();
        }),
        h("button", { class: "btn sm ghost bad", style: "margin-top:8px", onclick: () => { section.bullets.splice(bi, 1); renderSections(); refreshPreview(); } }, "Remove bullet")));
      const addFrom = h("select", {}, [h("option", { value: "" }, "Choose a verified fact…"), ...bulletFacts.map((f) => h("option", { value: f.id }, `${f.subject} (#${f.id})`))]);
      return h("div", { class: "card" }, h("div", { class: "row sp" }, h("div", { style: "flex:1" }, h("label", { class: "f" }, `Section ${si + 1}`), sectionTitle),
        h("button", { class: "btn sm ghost bad", onclick: () => { sections.splice(si, 1); renderSections(); refreshPreview(); } }, "Remove section")),
        ...bullets,
        h("div", { class: "row", style: "margin-top:10px" }, addFrom,
          h("button", { class: "btn sm", disabled: !bulletFacts.length, onclick: () => {
            const f = bulletFacts.find((item) => item.id === Number(addFrom.value));
            if (!f) return;
            section.bullets.push({ text: f.body || f.subject, fact_ids: [f.id] });
            renderSections(); refreshPreview();
          } }, "Add fact as bullet")));
    }));
  };
  const showValidation = (result) => problems.replaceChildren(
    result.valid ? tag("Validation passed. Review the content before exporting.", "good") :
      h("div", {}, h("div", { class: "warnbox" }, "Fix these validation issues before saving:"), result.problems.map((p) => h("div", { class: "tag bad", style: "margin:3px" }, `${p.where}: ${p.message}`))));
  headline.addEventListener("input", refreshPreview);
  summary.addEventListener("input", refreshPreview);
  const skillChecks = factChecks(skills, selectedSkills, (id, on) => {
    on ? selectedSkills.add(id) : selectedSkills.delete(id);
    refreshPreview();
  });
  addFactChecks();
  renderSections();
  refreshPreview();

  const validate = async () => {
    try {
      const result = await api("/api/resumes/validate", { method: "POST", body: { content: content() } });
      showValidation(result);
      if (!result.valid) toast("Draft needs changes before it can be saved.", true);
      return result;
    } catch (e) {
      toast(e.message, true);
      return null;
    }
  };
  return h("div", { class: "card", style: "margin-bottom:16px" },
    h("div", { class: "row sp" }, h("div", {}, h("h3", {}, "Resume builder"), h("div", { class: "mute" }, "Start from verified facts. Drafts are versioned on save; no browser-local copy is kept.")),
      h("button", { class: "btn pri", onclick: async () => {
        const valid = await validate();
        if (!valid?.valid) return;
        const saved = await act(() => post("/api/resumes", { title: title.value.trim() || "Untitled resume", content: content() }), "Validated resume version saved");
        if (saved?.valid) onSaved(saved);
        else if (saved) showValidation(saved);
      } }, "Validate & save")),
    verified.length ? null : h("div", { class: "warnbox" }, "Verify candidate facts in Profile before building a resume. No claims are generated from unverified imports.",
      h("button", { class: "btn sm", style: "margin-left:8px", onclick: () => go("profile") }, "Go to Profile")),
    h("div", { class: "grid g2", style: "margin-top:14px" },
      h("div", {}, field("Version title", title), field("Resume heading (must be evidence-backed)", headline),
        h("label", { class: "f" }, "Verified facts supporting heading"), chosenHeadlineFacts.size ? null : h("div", { class: "mute", style: "font-size:12px;margin:4px 0" }, "Use the generic heading until you verify your name on Profile."),
        factChecks(verified.filter((f) => f.kind === "contact" && f.subject.startsWith("Name: ")), chosenHeadlineFacts, (id, on) => {
          on ? chosenHeadlineFacts.add(id) : chosenHeadlineFacts.delete(id);
          refreshPreview();
        }),
        field("Summary", summary), h("label", { class: "f" }, "Verified facts supporting summary"), summaryEvidence,
        h("label", { class: "f" }, "Skills to include"), h("div", { class: "chips" }, skillChecks),
        h("div", { class: "row sp", style: "margin-top:14px" }, h("h3", { style: "margin:0" }, "Sections"),
          h("button", { class: "btn sm", onclick: async () => { const v = await modal("Add resume section", [{ label: "Section name", placeholder: "e.g. Volunteer experience" }], "Add section"); if (v && v[0].trim()) { sections.push({ title: v[0].trim(), bullets: [] }); renderSections(); refreshPreview(); } } }, "Add section")),
        sectionList, problems),
      h("div", {}, h("h3", {}, "Live preview"), preview,
        h("p", { class: "mute", style: "font-size:12px" }, "The validator checks evidence links, numbers and recognized skill terms. It cannot prove every sentence's meaning; review the draft yourself."))));
}

PAGES.resumes = async () => {
  const [rows, facts] = await Promise.all([api("/api/resumes"), api("/api/facts")]);
  return h("div", {}, pageHead("Resumes", "Create a version from verified facts, or review job-tailored drafts.", h("button", { class: "btn pri", onclick: () => go("studio") }, icon("studio"), "Open Resume Studio")),
    resumeBuilder(facts, () => refresh()),
    h("div", { class: "card" }, rows.length ? table([{ label: "Title", key: "title" }, { label: "Valid", render: (r) => tag(r.valid ? "valid" : "invalid", r.valid ? "good" : "bad") }, { label: "Created", render: (r) => ago(r.created_at) },
    { label: "", render: (r) => h("button", { class: "btn sm", onclick: (e) => { e.stopPropagation(); download(`/api/resumes/${r.id}/docx`, "resume.docx"); } }, "DOCX") }],
    rows, async (r) => { const d = await api(`/api/resumes/${r.id}`); drawer((box) => box.append(h("h2", { style: "margin:0 0 10px" }, d.title), d.validation.problems?.length ? h("div", { class: "warnbox" }, d.validation.problems.join("; ")) : tag("every claim backed by verified facts", "good"), h("pre", { class: "rt", style: "max-height:none;margin-top:12px" }, d.text))); }) : empty("No resumes yet", "Autopilot creates one for each prepared job.")));
};

// ---------- Sources ----------
// Admin-only: load thousands of public company boards from an open directory, within the storage limit.
function catalogCard(refresh) {
  const count = h("select", { "aria-label": "How many boards" }, [["200", "200 largest boards"], ["500", "500 boards"], ["1000", "1,000 boards"], ["3000", "3,000 boards"], ["10000", "10,000 boards"]].map(([v, t]) => h("option", { value: v }, t)));
  count.value = "500";
  const info = h("p", { class: "mute", style: "margin:0 0 10px" }, "Checking storage…");
  api("/api/admin/storage").then((s) => {
    const mb = (n) => (n / 1048576).toFixed(0);
    info.textContent = `${s.open_jobs.toLocaleString()} open jobs from ${s.sources.toLocaleString()} sources. Storage ${mb(s.used_bytes)} of ${mb(s.cap_bytes)} MB${s.full ? " — full: syncing is paused until you free space or raise CAREEROS_MAX_DB_MB" : ""}. ${s.attribution}.`;
  }).catch(() => { info.textContent = "Storage status unavailable."; });
  const go = async () => {
    const r = await act(() => post("/api/admin/sources/import-catalog", { limit: Number(count.value) }));
    if (r) { toast(`${r.added} boards added (${r.already_present} already present, ${r.available} available). Jobs load in the background.`); refresh(); }
  };
  return h("div", { class: "card adv", style: "margin-bottom:16px" }, h("h3", {}, "Import company boards (bulk job catalogue)"), info,
    h("p", { class: "mute", style: "margin:0 0 10px" }, "Adds the largest public Greenhouse, Lever, Ashby, Workable, SmartRecruiters and Recruitee boards. Each board is polled politely and jobs are scored in the background."),
    h("div", { class: "row" }, count, h("button", { class: "btn pri", onclick: go }, "Import boards")));
}

PAGES.sources = async () => {
  const [src, provs] = await Promise.all([api("/api/sources"), api("/api/providers")]);
  const bulk = h("textarea", { placeholder: "One per line: careers pages, ATS links, provider:tenant, or job searches\nhttps://www.figma.com/careers/\nlever:palantir\nhimalayas:python developer@India\nremoteok:python developer@India\nstartupjobs:python developer@in\nremotive:fastapi\njobicy:machine learning\narbeitnow:all" });
  const careerUrl = h("input", { placeholder: "https://company.com/careers" }), company = h("input", { placeholder: "Company name (optional)" });
  const scan = async () => {
    const r = await act(() => post("/api/sources/discover", { url: careerUrl.value, company: company.value }));
    if (!r) return;
    if (!r.added.length) { toast("No supported job board found for that page or company name. It may use an unsupported hiring system.", true); return; }
    const unconfirmed = r.added.filter((a) => !a.confirmed).map((a) => `${a.provider}:${a.tenant}`);
    toast(`Added ${r.added.map((a) => `${a.provider}:${a.tenant}`).join(", ")}. Fetching and scoring its jobs in the background.`
      + (unconfirmed.length ? ` Matched by company name only — check ${unconfirmed.join(", ")} is the right employer.` : ""), !!unconfirmed.length); refresh();
  };
  careerUrl.addEventListener("keydown", (e) => e.key === "Enter" && scan());
  return h("div", {}, pageHead("Sources", `Supported providers: ${provs.join(", ")}`, h("button", { class: "btn", onclick: () => live.data ? liveDrawer() : pollLive().then(liveDrawer) }, h("i", { class: "dot on" }), "Live sync"), h("button", { class: "btn pri", onclick: () => act(() => post("/api/discover"), "Discovery queued") }, "Discover all")),
    h("div", { class: "card", style: "margin-bottom:16px" }, h("h3", {}, "Find the job board from a careers page"),
      h("p", { class: "mute", style: "margin:0 0 10px" }, "Fetches only that one public page and looks for supported ATS links (Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Recruitee)."),
      h("div", { class: "grid g2" }, careerUrl, company), h("button", { class: "btn pri", style: "margin-top:10px", onclick: scan }, "Scan page")),
    h("div", { class: "card", style: "margin-bottom:16px" }, h("h3", {}, "Add sources in bulk"), bulk, h("button", { class: "btn pri", style: "margin-top:10px", onclick: async () => { const r = await act(() => post("/api/sources/bulk", { text: bulk.value })); if (r) { toast(`${r.added} added, ${r.queued || 0} careers pages queued for scanning, ${r.rejected.length} rejected`); refresh(); } } }, "Add")),
    state.user.role === "admin" ? catalogCard(refresh) : null,
    h("div", { class: "card" }, src.length ? table([{ label: "Provider", render: (s) => tag(s.provider) }, { label: "Tenant", key: "tenant" }, { label: "Open jobs", key: "open_jobs" }, { label: "Status", render: (s) => tag(s.last_status || "never run", s.last_status === "ok" ? "good" : s.last_status === "error" ? "bad" : "") },
      { label: "Last run", render: (s) => ago(s.last_run_at) }, { label: "On", render: (s) => toggle(!!s.enabled, (v) => act(() => patch(`/api/sources/${s.id}`, { enabled: v }))) },
      { label: "", render: (s) => h("div", { class: "row" }, h("button", { class: "btn sm", onclick: () => act(() => post(`/api/sources/${s.id}/run`), "Queued") }, "Run"), h("button", { class: "btn sm ghost bad", onclick: async () => { if (await confirmBox("Delete this source?", "Delete", true) && await act(() => del(`/api/sources/${s.id}`))) refresh(); } }, "Delete")) }], src) : empty("No sources", "Paste careers pages, job board links, or searches above.")));
};

// ---------- Queue & schedules ----------
PAGES.queue = async () => {
  const [q, sch, o] = await Promise.all([api("/api/queue"), api("/api/schedules"), api("/api/overview")]);
  return h("div", {}, pageHead("Queue & schedules", "Durable background work with retries.", h("button", { class: "btn", onclick: () => act(() => post(`/api/worker/${o.worker.paused ? "resume" : "pause"}`)).then(refresh) }, o.worker.paused ? "Resume workers" : "Pause workers")),
    o.worker.workers ? h("div", { class: "card", style: "margin-bottom:16px" }, h("h3", {}, "Workers"),
      h("p", { class: "mute", style: "margin:0 0 10px" }, "A dedicated worker runs live sync and schedules; the general workers run scans, discovery, pack preparation and AI tasks in parallel."),
      h("div", { class: "chips" }, o.worker.workers.map((w) => tag(`${w.name} · ${w.role} · ${!w.alive ? "stopped" : w.paused ? "paused" : "running"}`, !w.alive ? "bad" : w.paused ? "warn" : "good")))) : null,
    h("div", { class: "card", style: "margin-bottom:16px" }, h("h3", {}, "Schedules"), sch.length ? table([{ label: "Name", key: "name" }, { label: "Kind", key: "kind" }, { label: "Every (min)", key: "interval_minutes" }, { label: "On", render: (s) => toggle(!!s.enabled, (v) => act(() => patch(`/api/schedules/${s.id}`, { enabled: v }))) },
      { label: "", render: (s) => h("button", { class: "btn sm ghost bad", onclick: async () => (await act(() => del(`/api/schedules/${s.id}`))) && refresh() }, "Delete") }], sch) : h("span", { class: "mute" }, "None. Use the autopilot card on the Command center to schedule runs.")),
    h("div", { class: "card" }, h("h3", {}, "Jobs"), q.length ? table([{ label: "#", key: "id" }, { label: "Kind", key: "kind" }, { label: "Status", render: (r) => tag(r.status, r.status === "done" ? "good" : r.status === "failed" || r.status === "dead" ? "bad" : "info") }, { label: "Tries", render: (r) => `${r.attempts}/${r.max_attempts}` }, { label: "Error", key: "last_error" }, { label: "When", render: (r) => ago(r.created_at) },
      { label: "", render: (r) => ["failed", "dead", "cancelled"].includes(r.status) ? h("button", { class: "btn sm", onclick: () => act(() => post(`/api/queue/${r.id}/retry`)).then(refresh) }, "Retry") : r.status === "queued" ? h("button", { class: "btn sm", onclick: () => act(() => post(`/api/queue/${r.id}/cancel`)).then(refresh) }, "Cancel") : null }], q) : empty("Queue is empty", "")));
};

// ---------- Integrations ----------
PAGES.integrations = async () => {
  const rows = await api("/api/integrations"), q = h("input", { placeholder: "Filter" }), body = h("div");
  const draw = () => { const f = rows.filter((r) => (r.name + r.category).toLowerCase().includes(q.value.toLowerCase())).slice(0, 200); body.replaceChildren(f.length ? table([{ label: "Name", key: "name" }, { label: "Category", key: "category" }, { label: "Status", render: (r) => h("select", { onchange: (e) => act(() => patch(`/api/integrations/${r.id}`, { status: e.target.value }), "Updated") }, ["catalogued", "planned", "configured", "disabled"].map((s) => h("option", { value: s, selected: s === r.status }, s))) }, { label: "Notes", key: "notes" }], f) : empty("No integrations catalogued", "Import the catalogue.")); };
  q.oninput = draw; draw();
  return h("div", {}, pageHead("Integrations", `${rows.length} catalogued. Status is bookkeeping; nothing is connected until configured.`, h("button", { class: "btn", onclick: async () => { const r = await act(() => post("/api/integrations/import")); if (r) { toast(`${r.added} imported`); refresh(); } } }, "Import catalogue")), h("div", { class: "card" }, q, h("div", { style: "margin-top:10px" }, body)));
};

// ---------- Vault ----------
PAGES.credentials = async () => {
  const rows = await api("/api/credentials");
  return h("div", {}, pageHead("Vault", "Secrets are encrypted at rest and never shown again after saving.", h("button", { class: "btn pri", onclick: async () => { const v = await modal("Store a secret", [{ label: "Name", placeholder: "e.g. openai_api_key" }, { label: "Provider" }, { label: "Secret", type: "password" }], "Encrypt & save"); if (v && await act(() => put(`/api/credentials/${encodeURIComponent(v[0])}`, { provider: v[1], secret: v[2] }), "Stored")) refresh(); } }, "Add secret")),
    h("div", { class: "card" }, rows.length ? table([{ label: "Name", key: "name" }, { label: "Provider", key: "provider" }, { label: "Updated", render: (r) => ago(r.rotated_at || r.created_at) }, { label: "", render: (r) => h("button", { class: "btn sm ghost bad", onclick: async () => { if (await confirmBox(`Delete ${r.name}?`, "Delete", true) && await act(() => del(`/api/credentials/${encodeURIComponent(r.name)}`))) refresh(); } }, "Delete") }], rows) : empty("Vault is empty", "")));
};

// ---------- AI & APIs (admin) ----------
PAGES.ai = async () => {
  const d = await api("/api/admin/ai"), L = d.llm, P = L.providers, chain = L.chain || [];
  const status = (ok, on, off) => tag(ok ? on : off, ok ? "good" : "warn");
  // Provider form (add a new provider or edit one from the chain)
  let editing = null, enabled = true;
  const provider = h("select", {}, h("option", { value: "" }, "Choose a provider…"), Object.entries(P).map(([k, v]) => h("option", { value: k }, v.label)));
  const model = h("input", { placeholder: "Model name" }), base = h("input", { placeholder: "Base URL" });
  const fallback = h("input", { placeholder: "Optional, comma-separated — e.g. gemini-3.5-flash-lite, gemini-flash-lite-latest" });
  let autoFb = true; const autoSwitch = h("div");
  const key = h("input", { type: "password", autocomplete: "new-password", placeholder: "API key" });
  const temp = h("input", { type: "number", min: 0, max: 1, step: 0.1, value: 0.2 }), maxTok = h("input", { type: "number", min: 64, max: 4000, step: 50, value: 700 });
  const keyHint = h("div", { class: "mute", style: "font-size:12px;margin-top:4px" }), formTitle = h("h3", { style: "margin:0" }, "Add an AI provider");
  const enabledSwitch = h("div");
  const fill = (e) => {
    editing = e; enabled = e ? e.enabled : true;
    provider.value = e ? e.provider : ""; model.value = e ? e.model : ""; base.value = e ? e.base_url : ""; fallback.value = e ? e.fallback_model || "" : "";
    temp.value = e ? e.temperature : 0.2; maxTok.value = e ? e.max_tokens : 700; key.value = "";
    key.placeholder = e && e.has_api_key ? "•••••••• saved — type to replace" : "API key";
    formTitle.textContent = e ? `Edit ${e.label} (${e.id})` : "Add an AI provider";
    enabledSwitch.replaceChildren(toggle(enabled, (v) => { enabled = v; }));
    autoFb = e ? e.auto_fallback !== false : true; autoSwitch.replaceChildren(toggle(autoFb, (v) => { autoFb = v; })); sync(false);
  };
  const sync = (reset = true) => { const v = P[provider.value]; if (!v) { keyHint.textContent = ""; return; }
    if (reset || !model.value) model.value = v.model; if (reset || !base.value) base.value = v.base_url;
    keyHint.textContent = v.key ? "Required. Stored encrypted in the Vault; never shown again." : "Optional (local servers usually need none).";
    model.placeholder = v.model ? v.model : "Model ID from the provider, e.g. grok-… or llama-…"; };
  provider.onchange = () => sync(true);
  const newId = () => { const used = new Set(chain.map((e) => e.id)); if (!used.has("primary")) return "primary"; let i = 2; while (used.has(`p${i}`)) i++; return `p${i}`; };
  const saveLLM = async () => { const r = await act(() => put("/api/admin/llm", { id: editing ? editing.id : newId(), provider: provider.value, model: model.value, fallback_model: fallback.value,
    base_url: base.value, api_key: key.value, temperature: temp.value, max_tokens: maxTok.value, enabled, auto_fallback: autoFb }), "AI provider saved"); if (r) refresh(); };
  const test = async (id) => { const r = await act(() => post(`/api/admin/llm/test?id=${encodeURIComponent(id)}`)); if (r) toast(`${r.provider_id}: ${r.model} answered "${r.reply}" in ${r.latency_ms} ms`); };
  const saveEntry = (e, changes) => act(() => put("/api/admin/llm", { id: e.id, provider: e.provider, model: e.model, fallback_model: e.fallback_model, base_url: e.base_url,
    temperature: e.temperature, max_tokens: e.max_tokens, enabled: e.enabled, auto_fallback: e.auto_fallback !== false, ...changes }), "AI provider updated");
  const modelsDrawer = async (e) => {
    const list = await act(() => api(`/api/admin/llm/models?id=${encodeURIComponent(e.id)}`));
    if (!list) return;
    drawer((box, close) => {
      const picked = new Set([e.model, ...(e.fallback_model || "").split(/[,\s]+/).filter(Boolean)].filter((m) => list.chat.includes(m)));
      const filter = h("input", { placeholder: `Filter ${list.chat.length} chat models` }), rows = h("div", { class: "mlist" }), results = h("div");
      const draw = () => rows.replaceChildren(...list.chat.filter((m) => m.toLowerCase().includes(filter.value.toLowerCase())).map((m) => {
        const cb = h("input", { type: "checkbox", checked: picked.has(m), onchange: () => { cb.checked ? picked.add(m) : picked.delete(m); } });
        return h("label", { class: "mrow" }, cb, h("span", { class: "mono" }, m), m === e.model ? tag("main", "brand") : null, e.paused_models?.[m] ? tag("rate-limited", "warn") : null);
      }));
      filter.oninput = draw; draw();
      const probe = async () => {
        if (!picked.size) { toast("Tick at least one model", true); return; }
        results.replaceChildren(h("p", { class: "mute" }, `Checking ${Math.min(picked.size, 8)} model(s)… this sends one tiny request to each.`));
        const r = await act(() => post("/api/admin/llm/probe", { id: e.id, models: [...picked].slice(0, 8) }));
        if (!r) { results.replaceChildren(); return; }
        const fbs = (e.fallback_model || "").split(/[,\s]+/).filter(Boolean);
        results.replaceChildren(h("h3", {}, "Results"), table([{ label: "Model", render: (x) => h("span", { class: "mono" }, x.model) },
          { label: "Result", render: (x) => x.ok ? tag("answers", "good") : tag(x.kind || "failed", "bad") }, { label: "Time", render: (x) => `${x.latency_ms} ms` },
          { label: "Detail", render: (x) => x.ok ? `"${x.reply}"` : x.error },
          { label: "", render: (x) => x.ok ? h("div", { class: "row" },
            x.model !== e.model ? h("button", { class: "btn sm pri", onclick: async () => { if (await saveEntry(e, { model: x.model, fallback_model: [e.model, ...fbs].filter((m) => m !== x.model).join(", ") })) { close(); refresh(); } } }, "Use as main") : null,
            x.model !== e.model && !fbs.includes(x.model) ? h("button", { class: "btn sm", onclick: async () => { if (await saveEntry(e, { fallback_model: [...fbs, x.model].join(", ") })) { close(); refresh(); } } }, "Add as fallback") : null) : null }], r.results));
      };
      box.append(h("h2", { style: "margin:0" }, `Models — ${e.label} (${e.id})`),
        h("p", { class: "mute" }, "Models your key can use, from the provider's own list. Tick up to 8 and check which answer right now — useful when a model hits its quota or is overloaded."),
        filter, rows, h("div", { class: "row", style: "margin:12px 0" }, h("button", { class: "btn pri", onclick: probe }, "Check selected models")), results,
        list.other.length ? h("details", { class: "mute", style: "margin-top:10px" }, h("summary", { style: "cursor:pointer" }, `${list.other.length} non-chat models hidden (embeddings, audio, images…)`), list.other.join(", ")) : null);
    });
  };
  const anyPaused = chain.some((e) => e.cooldown || Object.keys(e.paused_models || {}).length);
  const move = async (i, dir) => { const ids = chain.map((e) => e.id); [ids[i], ids[i + dir]] = [ids[i + dir], ids[i]]; if (await act(() => put("/api/admin/llm/order", { ids }))) refresh(); };
  fill(null);

  const chainTable = chain.length ? table([
    { label: "Order", render: (e) => h("div", { class: "row" }, h("b", {}, String(chain.indexOf(e) + 1)),
      chain.indexOf(e) > 0 ? h("button", { class: "btn sm ghost", title: "Move up", onclick: () => move(chain.indexOf(e), -1) }, "↑") : null,
      chain.indexOf(e) < chain.length - 1 ? h("button", { class: "btn sm ghost", title: "Move down", onclick: () => move(chain.indexOf(e), 1) }, "↓") : null) },
    { label: "Provider", render: (e) => h("div", {}, h("b", {}, e.label), h("div", { class: "mute" }, e.id)) },
    { label: "Models (tried in order)", render: (e) => h("div", {}, h("span", { class: "mono" }, e.model),
      (e.models_tried || []).length > 1 ? h("div", { class: "mute", style: "font-size:12px" }, "then ", e.models_tried.slice(1).join(" → ")) : null,
      Object.keys(e.paused_models || {}).length ? h("div", { class: "chips", style: "margin-top:4px" }, Object.entries(e.paused_models).map(([m, p]) => tag(`${m} rate-limited until ${fmt.time(p.until)}`, "warn"))) : null) },
    { label: "Key", render: (e) => P[e.provider]?.key ? status(e.has_api_key, "saved", "missing") : tag("not needed") },
    { label: "Status", render: (e) => !e.enabled ? tag("off") : e.cooldown ? tag(`paused: ${e.cooldown.reason} until ${fmt.time(e.cooldown.until)}`, "warn") : tag("active", "good") },
    { label: "", render: (e) => h("div", { class: "row" }, h("button", { class: "btn sm", onclick: () => test(e.id) }, "Test"), h("button", { class: "btn sm", onclick: () => modelsDrawer(e) }, "Models"), h("button", { class: "btn sm", onclick: () => fill(e) }, "Edit"),
      h("button", { class: "btn sm ghost bad", onclick: async () => { if (await confirmBox(`Remove ${e.label} (${e.id}) and its key?`, "Remove", true) && await act(() => del(`/api/admin/llm/providers/${e.id}`))) refresh(); } }, "Remove")) },
  ], chain) : empty("No AI provider yet", "Add one below. Add several to get automatic failover.");

  const U = d.usage || { last_24h: [], by_purpose: [], recent: [] };
  const usage = h("div", { class: "card", style: "margin-top:16px" }, h("h3", {}, "AI usage — last 24 hours"),
    U.last_24h.length ? table([{ label: "Provider", key: "provider_id" }, { label: "Calls", key: "calls" }, { label: "Succeeded", key: "ok" },
      { label: "Avg time", render: (r) => r.avg_ms != null ? `${r.avg_ms} ms` : "–" }, { label: "Tokens in / out", render: (r) => `${r.input_tokens} / ${r.output_tokens}` }], U.last_24h)
      : h("p", { class: "mute" }, "No AI calls yet."),
    U.by_purpose.length ? h("p", { class: "mute", style: "margin-top:10px" }, "By task: ", U.by_purpose.map((p) => `${p.purpose.replaceAll("_", " ")} ${p.ok}/${p.calls}`).join(" · ")) : null,
    U.recent.length ? h("details", { style: "margin-top:8px" }, h("summary", { style: "cursor:pointer" }, "Recent calls"), table([
      { label: "When", render: (r) => ago(r.at) }, { label: "Task", key: "purpose" }, { label: "Provider", key: "provider_id" }, { label: "Model", key: "model" },
      { label: "Result", render: (r) => r.ok ? tag("ok", "good") : tag("failed", "bad") }, { label: "Time", render: (r) => `${r.latency_ms ?? "–"} ms` }, { label: "Error", render: (r) => r.error || "" }], U.recent)) : null);

  const apiCard = (a) => {
    const inputs = a.fields.map((f) => [f, h("input", { type: "password", autocomplete: "new-password", placeholder: a.configured ? "•••••••• saved — type to replace" : f.label })]);
    return h("div", { class: "card" }, h("div", { class: "row sp" }, h("h3", { style: "margin:0" }, a.label), status(a.configured, "configured", "not configured")),
      h("p", { class: "mute" }, a.about, " ", h("a", { href: a.docs, target: "_blank", rel: "noopener noreferrer" }, "Get a free key ↗")),
      h("div", { class: "grid g2" }, inputs.map(([f, i]) => field(f.label, i))),
      h("div", { class: "row", style: "margin-top:10px" },
        h("button", { class: "btn pri", onclick: async () => { const body = Object.fromEntries(inputs.map(([f, i]) => [f.name, i.value])); if (await act(() => put(`/api/admin/apis/${a.name}`, body), "Saved to the Vault")) refresh(); } }, "Save"),
        a.configured ? h("button", { class: "btn", onclick: async () => { const r = await act(() => post(`/api/admin/apis/${a.name}/test`)); if (r) toast(r.message); } }, "Test") : null,
        a.configured ? h("button", { class: "btn ghost bad", onclick: async () => { if (await confirmBox(`Remove the ${a.label} keys?`, "Remove", true) && await act(() => del(`/api/admin/apis/${a.name}`))) refresh(); } }, "Remove") : null),
      a.name === "adzuna" ? h("p", { class: "mute", style: "margin:10px 0 0" }, "Use it in Sources as ", h("code", {}, "adzuna:python developer@in"), " (country code after @), or let Job hunt add it automatically.")
        : a.name === "startupjobs" ? h("p", { class: "mute", style: "margin:10px 0 0" }, "Use it in Sources as ", h("code", {}, "startupjobs:python developer@in"), ". Only remote roles are queried; search results are recent/partial.")
          : a.name === "himalayas" ? h("p", { class: "mute", style: "margin:10px 0 0" }, "Use it in Sources as ", h("code", {}, "himalayas:python developer@India"), ". The API key is optional.")
            : null);
  };

  const gmail = h("input", { value: d.mail.gmail.client_id || "", placeholder: "Google OAuth client ID" });
  const gmailSecret = h("input", { type: "password", autocomplete: "new-password", placeholder: d.mail.gmail.has_secret ? "Saved in Vault ? type to replace" : "Google OAuth client secret" });
  const ms = h("input", { value: d.mail.microsoft.client_id || "", placeholder: "Microsoft application (client) ID" });
  const saveMailProvider = async (provider) => {
    const body = { [provider]: provider === "gmail" ? gmail.value : ms.value };
    if (provider === "gmail" && !d.mail.gmail.has_secret && !gmailSecret.value.trim()) return toast("Enter the Google OAuth client secret before saving.", true);
    if (provider === "gmail" && gmailSecret.value.trim()) body.gmail_secret = gmailSecret.value.trim();
    if (await act(() => put("/api/admin/mail-oauth", body), `${provider === "gmail" ? "Gmail" : "Microsoft"} sign-in saved`)) refresh();
  };

  return h("div", {}, pageHead("AI & APIs", "Connect AI models and external services. Keys are encrypted in the Vault and never displayed again."),
    h("div", { class: "card" },
      h("div", { class: "row sp" }, h("h3", { style: "margin:0" }, "AI providers (tried in order)"), h("div", { class: "row" },
        anyPaused ? h("button", { class: "btn sm", title: "Clear all pauses and retry every provider and model on the next request", onclick: async () => { if (await act(() => post("/api/admin/llm/resume"), "Pauses cleared")) refresh(); } }, "Resume paused") : null,
        status(chain.some((e) => e.enabled), `${chain.filter((e) => e.enabled).length} active`, "off"))),
      h("p", { class: "mute" }, "CareerOS asks provider 1 first. If it hits a rate limit, rejects its key, is overloaded, or is unreachable, the next provider answers automatically, and the failing one is paused briefly. ",
        "AI is used to analyse job postings, propose extra resume facts, and polish cover letters — every AI output is checked against the real posting or your verified facts, and anything unsupported is discarded. ",
        h("b", {}, "Privacy: "), "job postings, resume text, and cover-letter sentences are sent to the providers you add. Local providers (Ollama, LM Studio) keep everything on this computer."),
      chainTable),
    h("div", { class: "card", style: "margin-top:16px" }, h("div", { class: "row sp" }, formTitle, editing ? null : null),
      h("div", { class: "grid g2", style: "margin-top:10px" }, field("Provider", provider), field("Model", model)),
      h("div", { class: "grid g2", style: "margin-top:10px" }, field("Base URL", base), h("div", {}, field("API key", key), keyHint)),
      h("div", { class: "grid g4", style: "margin-top:10px" }, field("Fallback models", fallback), field("Creativity (0–1)", temp), field("Max reply tokens", maxTok),
        h("div", {}, h("label", { class: "f" }, "Enabled"), enabledSwitch)),
      h("div", { class: "row", style: "margin-top:10px" }, autoSwitch, h("span", {}, "Also try this provider's light default models when the ones above are rate-limited or overloaded"),
        h("span", { class: "mute" }, P[provider.value]?.fallbacks?.length ? `(${P[provider.value].fallbacks.join(", ")})` : "")),
      h("div", { class: "row", style: "margin-top:12px" }, h("button", { class: "btn pri", onclick: saveLLM }, "Save provider"), h("button", { class: "btn ghost", onclick: () => fill(null) }, "Clear form"))),
    usage,
    h("h2", { style: "margin:22px 0 10px" }, "Job data APIs"),
    h("div", { class: "grid" }, d.apis.map(apiCard),
      h("div", { class: "card" }, h("h3", { style: "margin:0 0 6px" }, "Built in — no key needed"),
        h("p", { class: "mute", style: "margin:0" }, "Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Recruitee, Remotive, Arbeitnow, Himalayas (optional key), Jobicy, and Remote OK. Add these from Sources or Job hunt."))),
    h("h2", { style: "margin:22px 0 10px" }, "Email sign-in (OAuth)"),
    h("div", { class: "card" }, h("p", { class: "mute" }, "Google PKCE OAuth may require a client secret; it is stored only in the Vault. Microsoft must be registered as a public client and uses no secret. Configure each provider independently. Register these exact redirect URIs:"),
      h("pre", { class: "mono", style: "white-space:pre-wrap" }, `${d.mail_redirect.gmail}\n${d.mail_redirect.microsoft}`),
      h("div", { class: "grid g2" }, h("div", {}, field("Gmail client ID", gmail), field("Google client secret (required; kept in Vault)", gmailSecret),
          h("div", { style: "margin-top:4px" }, status(d.mail.gmail.configured, "configured", "not configured")),
          h("button", { class: "btn pri", style: "margin-top:8px", onclick: () => saveMailProvider("gmail") }, "Save Gmail")),
        h("div", {}, field("Microsoft 365 client ID", ms), h("div", { class: "mute", style: "font-size:12px" }, "Public client only; do not enter a client secret."),
          h("div", { style: "margin-top:4px" }, status(d.mail.microsoft.configured, "configured", "not configured")),
          h("button", { class: "btn pri", style: "margin-top:8px", onclick: () => saveMailProvider("microsoft") }, "Save Microsoft")))),
    h("h2", { style: "margin:22px 0 10px" }, "GitHub & LinkedIn apps"), connectorAppsCard(),
    h("h2", { style: "margin:22px 0 10px" }, "Other secrets"),
    h("div", { class: "card" }, h("p", { class: "mute", style: "margin:0" }, "Store any other API key in the ", h("a", { href: "#credentials", onclick: (e) => { e.preventDefault(); go("credentials"); } }, "Vault"), ". Only integrations listed above are actually used by CareerOS.")));
};

// ---------- Data / SQL ----------
PAGES.data = async () => {
  const tables = await api("/api/data/tables"), out = h("div");
  const show = async (t) => { const d = await api(`/api/data/${t.name}?limit=100`); out.replaceChildren(h("h3", {}, t.name), d.rows.length ? table(d.columns.map((c) => ({ label: c, render: (r) => String(r[c] ?? "").slice(0, 120) })).concat(t.editable ? [{ label: "", render: (r) => h("button", { class: "btn sm ghost bad", onclick: async () => { if (await confirmBox("Delete row?", "Delete", true) && await act(() => del(`/api/data/${t.name}/${r._rowid}`))) show(t); } }, "Delete") }] : []), d.rows) : empty("Empty table", "")); };
  return h("div", {}, pageHead("Data browser", "Browse any table. Secrets tables are hidden."), h("div", { class: "grid", style: "grid-template-columns:240px 1fr" }, h("div", { class: "card" }, tables.map((t) => h("a", { style: "display:flex;justify-content:space-between;padding:6px 4px;cursor:pointer", onclick: () => show(t) }, t.name, h("span", { class: "mute" }, t.rows)))), h("div", { class: "card" }, out, out.children.length ? null : h("span", { class: "mute" }, "Pick a table."))));
};
PAGES.sql = async () => {
  const ta = h("textarea", { class: "mono", value: "SELECT provider, COUNT(*) AS jobs FROM jobs GROUP BY provider" }), out = h("div");
  const run = async () => { try { const r = await post("/api/sql", { sql: ta.value }); out.replaceChildren(r.rows.length ? table(r.columns.map((c) => ({ label: c, render: (x) => String(x[c] ?? "").slice(0, 200) })), r.rows) : empty("No rows", ""), r.truncated ? h("p", { class: "mute" }, "Truncated at 500 rows") : null); } catch (e) { toast(e.message, true); } };
  return h("div", {}, pageHead("SQL console", "Single read-only SELECT. Secret tables are blocked."), h("div", { class: "card" }, ta, h("button", { class: "btn pri", style: "margin:10px 0", onclick: run }, "Run"), out));
};

// Admin support view: the whole app shows the chosen user's data, read-only; every switch is audited server-side.
async function setViewAs(userId) {
  const r = await act(() => post("/api/view-as", { user_id: userId }));
  if (!r) return;
  state.viewAs = r.view_as; state.user = null; location.hash = "#home"; boot();
}

function viewAsBanner() {
  const v = state.viewAs;
  if (!v) return null;
  return h("div", { class: "viewas", role: "status" }, icon("eye"),
    h("span", {}, "Viewing ", h("b", {}, v.username), "\u2019s workspace \u00b7 read-only"),
    h("button", { class: "btn sm", type: "button", onclick: () => setViewAs(null) }, "Exit view"));
}

// ---------- Users / Settings / Audit / Backups ----------
PAGES.users = async () => {
  const rows = await api("/api/users");
  const reset2fa = async (u) => {
    if (!(await confirmBox(`Reset two-step verification for ${u.username}? Their authenticator key and recovery codes are deleted; they sign in with only their password until they turn it on again.`, "Reset 2FA", true))) return;
    if (await act(() => post(`/api/users/${u.id}/2fa/reset`), "Two-step verification reset")) refresh();
  };
  return h("div", {}, pageHead("Users", "Roles: viewer, operator, admin. Each user's profile, resumes, applications and outreach are private to them.", h("button", { class: "btn pri", onclick: async () => { const v = await modal("Add user", [{ label: "Username" }, { label: "Password (12+ chars)", type: "password" }, { label: "Role", type: "select", options: ["operator", "viewer", "admin"] }], "Create"); if (v && await act(() => post("/api/users", { username: v[0], password: v[1], role: v[2] }), "User created")) refresh(); } }, "Add user")),
    h("div", { class: "card" }, table([{ label: "User", key: "username" }, { label: "Role", render: (u) => h("select", { onchange: (e) => act(() => patch(`/api/users/${u.id}`, { role: e.target.value }), "Role updated").then(refresh) }, ["admin", "operator", "viewer"].map((r) => h("option", { value: r, selected: r === u.role }, r))) },
      { label: "Active", render: (u) => toggle(!u.disabled, (v) => act(() => patch(`/api/users/${u.id}`, { disabled: !v })).then(refresh)) },
      { label: "2-step", render: (u) => u.totp_enabled ? h("div", { class: "row", style: "gap:6px;flex-wrap:nowrap" }, tag("On", "good"),
        h("button", { class: "btn sm", type: "button", title: "Use when the user lost their authenticator device and recovery codes", onclick: () => reset2fa(u) }, "Reset 2FA")) : tag("Off") },
      { label: "Created", render: (u) => ago(u.created_at) },
      { label: "", render: (u) => u.id === state.user.id || u.disabled ? null : h("button", { class: "btn sm ghost", type: "button", title: `See ${u.username}'s workspace read-only (audited)`, onclick: () => setViewAs(u.id) }, icon("eye"), "View as") }], rows)));
};

// Self-service two-step verification (TOTP). The key is shown only during setup; recovery codes only once after confirming.
function twoFactorCard() {
  const status = h("span"), body = h("div");
  const card = h("div", { class: "card", style: "margin-bottom:12px" },
    h("div", { class: "row sp" }, h("h3", { style: "margin:0;display:flex;align-items:center;gap:8px" }, icon("shield"), "Two-step verification"), status), body);
  const pwField = { label: "Current password (the one you sign in with)", type: "password" };
  const codeInput = () => h("input", { class: "mono", inputmode: "numeric", autocomplete: "one-time-code", maxlength: "6", placeholder: "000000", "aria-label": "6-digit code from your authenticator app", style: "max-width:160px;letter-spacing:.2em" });
  const busyBtn = async (btn, fn) => { btn.disabled = true; btn.classList.add("loading"); try { return await fn(); } finally { btn.disabled = false; btn.classList.remove("loading"); } };

  const load = async () => {
    let s;
    try { s = await api("/api/me/2fa"); } catch (e) { body.replaceChildren(h("p", { class: "mute" }, e.message)); return; }
    status.replaceChildren(s.enabled ? tag("On", "good") : s.pending ? tag("Setup not finished", "warn") : tag("Off"));
    if (s.enabled) {
      const left = s.recovery_codes_remaining;
      body.replaceChildren(...[
        h("p", { class: "mute", style: "margin:8px 0" }, "After your password, sign-in asks for a 6-digit code from your authenticator app."),
        h("p", { style: "margin:8px 0" }, "Recovery codes left: ", h("b", {}, String(left))),
        left <= 3 ? h("div", { class: "warnbox" }, left ? "You are running low on recovery codes. Generate a new set." : "No recovery codes left. Generate a new set now.") : null,
        h("div", { class: "row", style: "margin-top:10px" },
          h("button", { class: "btn", type: "button", onclick: regenerate }, "New recovery codes"),
          h("button", { class: "btn bad", type: "button", onclick: disable }, "Turn off"))].filter(Boolean));
    } else {
      body.replaceChildren(
        h("p", { class: "mute", style: "margin:8px 0" }, "Adds a 6-digit code from an authenticator app (for example Google Authenticator, Microsoft Authenticator, Aegis, 2FAS or Bitwarden) after your password. Free and works offline. It helps if your password leaks; it does not stop phishing sites that relay codes."),
        h("button", { class: "btn pri", type: "button", onclick: enable }, s.pending ? "Restart setup" : "Turn on"));
    }
  };

  const enable = async () => {
    const v = await modal("Turn on two-step verification", [pwField], "Continue");
    if (!v) return;
    const r = await act(() => post("/api/me/2fa/enroll", { password: v[0] }));
    if (r) setup(r);
  };

  const setup = (r) => {
    const grouped = r.secret.match(/.{1,4}/g).join(" ");
    const code = codeInput(), confirm = h("button", { class: "btn pri", type: "button" }, "Confirm");
    const submit = () => busyBtn(confirm, async () => {
      const res = await act(() => post("/api/me/2fa/confirm", { code: code.value.trim() }));
      if (res) showCodes(res.recovery_codes, "Two-step verification is on"); else { code.value = ""; code.focus(); }
    });
    code.addEventListener("input", () => { code.value = code.value.replace(/\D/g, "").slice(0, 6); if (code.value.length === 6) submit(); });
    code.addEventListener("keydown", (e) => e.key === "Enter" && submit());
    confirm.onclick = submit;
    status.replaceChildren(tag("Setup not finished", "warn"));
    body.replaceChildren(
      h("p", { style: "margin:8px 0" }, h("b", {}, "1. Add CareerOS to your authenticator app. "),
        "There is no QR code: type the key below into the app (choose \u201Center a setup key\u201D, time-based), or open the link on a device that has an authenticator app."),
      h("div", { class: "row", style: "gap:8px;flex-wrap:wrap;margin:8px 0" },
        h("code", { class: "mono", style: "font-size:15px;letter-spacing:.06em;padding:6px 10px;border-radius:var(--r-sm);background:var(--surface-2);user-select:all", "aria-label": "Setup key" }, grouped),
        h("button", { class: "btn sm", type: "button", onclick: () => copy(r.secret) }, "Copy key"),
        h("a", { class: "btn sm", href: r.otpauth_uri }, "Open in authenticator app")),
      h("p", { class: "mute", style: "margin:4px 0 12px" }, `Account ${r.account} · issuer ${r.issuer} · ${r.digits} digits · every ${r.period} s · ${r.algorithm}`),
      h("p", { style: "margin:8px 0" }, h("b", {}, "2. Enter the 6-digit code the app shows.")),
      h("div", { class: "row", style: "gap:8px" }, code, confirm, h("button", { class: "btn ghost", type: "button", onclick: load }, "Cancel")));
    code.focus();
  };

  const showCodes = (codes, heading) => {
    const text = `CareerOS recovery codes for ${state.user.username}\nEach code works once. Keep them somewhere safe.\n\n${codes.join("\n")}\n`;
    const saved = h("input", { type: "checkbox", id: "codes-saved" }), done = h("button", { class: "btn pri", type: "button", disabled: true, onclick: load }, "Done");
    saved.onchange = () => { done.disabled = !saved.checked; };
    const save = () => {
      const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
      h("a", { href: url, download: "careeros-recovery-codes.txt" }).click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    };
    status.replaceChildren(tag("On", "good"));
    body.replaceChildren(
      h("p", { style: "margin:8px 0" }, h("b", {}, heading)),
      h("div", { class: "warnbox" }, "Save these recovery codes now. Each one signs you in once if you lose your phone. They will not be shown again."),
      h("div", { class: "grid g2 mono", style: "gap:6px 16px;font-size:14px;margin:10px 0;max-width:340px", "aria-label": "Recovery codes" }, codes.map((c) => h("span", {}, c))),
      h("div", { class: "row", style: "gap:8px;margin-bottom:10px" },
        h("button", { class: "btn sm", type: "button", onclick: () => copy(codes.join("\n")) }, "Copy"),
        h("button", { class: "btn sm", type: "button", onclick: save }, "Download .txt")),
      h("label", { style: "display:flex;align-items:center;gap:8px;margin:6px 0 10px", for: "codes-saved" }, saved, "I saved these codes somewhere safe"),
      done);
    done.scrollIntoView({ block: "nearest" });
  };

  const disable = async () => {
    const v = await modal("Turn off two-step verification?", [pwField, { label: "Code from your app, or a recovery code", placeholder: "000000" }], "Turn off", true);
    if (v && await act(() => post("/api/me/2fa/disable", { password: v[0], code: v[1].trim() }), "Two-step verification turned off")) load();
  };

  const regenerate = async () => {
    const v = await modal("Replace recovery codes? The old codes stop working.", [{ label: "6-digit code from your authenticator app", placeholder: "000000" }], "Generate new codes");
    if (!v) return;
    const r = await act(() => post("/api/me/2fa/recovery-codes", { code: v[0].trim() }));
    if (r) showCodes(r.recovery_codes, "New recovery codes");
  };

  load();
  return card;
}

PAGES.settings = async () => {
  const rows = await api("/api/settings");
  return h("div", {}, pageHead("Settings", "Account security and raw key/value configuration."), twoFactorCard(),
    h("div", { class: "card" }, table([{ label: "Key", key: "key" }, { label: "Value", render: (r) => h("span", { class: "mono" }, String(r.value).slice(0, 160)) }, { label: "Updated", render: (r) => `${ago(r.updated_at)} by ${r.updated_by || "–"}` }], rows)));
};
PAGES.audit = async () => {
  const q = h("input", { placeholder: "Filter by action, actor or entity" }), body = h("div");
  const load = async () => { const r = await api(`/api/audit?limit=200&q=${encodeURIComponent(q.value)}`); body.replaceChildren(r.length ? table([{ label: "When", render: (e) => ago(e.at) }, { label: "Actor", key: "actor" }, { label: "Action", render: (e) => tag(e.action, "brand") }, { label: "Entity", render: (e) => `${e.entity || ""} ${e.entity_id || ""}` }, { label: "Detail", key: "detail" }], r) : empty("No events", "")); };
  let t; q.oninput = () => { clearTimeout(t); t = setTimeout(load, 250); }; await load();
  return h("div", {}, pageHead("Audit log", "Append-only record of every change."), h("div", { class: "card" }, q, h("div", { style: "margin-top:10px" }, body)));
};
PAGES.backups = async () => {
  const rows = await api("/api/backups");
  return h("div", {}, pageHead("Backups", "Consistent SQLite snapshots.", h("button", { class: "btn pri", onclick: async () => (await act(() => post("/api/backups"), "Backup created")) && refresh() }, "Create backup")),
    h("div", { class: "card" }, rows.length ? table([{ label: "Name", key: "name" }, { label: "Size", render: (b) => (b.bytes / 1024).toFixed(0) + " KB" }, { label: "", render: (b) => h("button", { class: "btn sm", onclick: () => download(`/api/backups/${b.name}`, b.name) }, "Download") }], rows) : empty("No backups yet", "")));
};

boot();
