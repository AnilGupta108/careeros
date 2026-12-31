"use strict";
// Untrusted text is only ever inserted via text nodes; icons come from the static table below.
const $ = (s, r = document) => r.querySelector(s);
const NS = "http://www.w3.org/2000/svg";
const state = { user: null, csrf: "", page: "home", theme: "light", version: "" };
applyPrefs(); // prefs.js already applied them once; this keeps core.js correct if the script order ever changes
state.theme = Prefs.resolvedTheme();
const IS_MAC = /Mac|iPhone|iPad/.test(navigator.platform || "");
const MOD_KEY = IS_MAC ? "⌘K" : "Ctrl K";

// Single theme contract: state.theme + localStorage "theme" + <html data-theme>. Toggles carrying data-theme-toggle stay in sync.
// setTheme() is an explicit light/dark choice; "system" is chosen on the Appearance & device page. Prefs keeps localStorage "theme" in sync.
function setTheme(theme) {
  Prefs.set({ theme: theme === "dark" ? "dark" : "light" });
  syncThemeUi();
}
function syncThemeUi() {
  state.theme = Prefs.resolvedTheme();
  document.querySelectorAll("[data-theme-toggle]").forEach((b) => {
    b.setAttribute("aria-pressed", String(state.theme === "dark"));
    const ico = b.querySelector(".ico path"); if (ico) ico.setAttribute("d", ICONS[state.theme === "dark" ? "sun" : "moon"]);
  });
}
const toggleTheme = () => setTheme(state.theme === "dark" ? "light" : "dark");
Prefs.on(syncThemeUi); // live OS changes (theme = system) and changes from the settings page

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k === "value") el.value = v;
    else if (v === true) el.setAttribute(k, "");
    else el.setAttribute(k, v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid == null || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

const ICONS = {
  menu: "M4 6h16M4 12h16M4 18h16",
  home: "M3 11l9-8 9 8v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z", ai: "M9 3h6v3H9zM5 6h14v12H5zM9 11h.01M15 11h.01M9 15h6M12 18v3", hunt: "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM11 7v8M7 11h8M21 21l-4.3-4.3", inbox: "M22 12h-6l-2 3h-4l-2-3H2M5 5h14l3 7v6a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-6z", mail: "M3 5h18v14H3zM3 6l9 7 9-7",
  jobs: "M3 7h18v13H3zM8 7V4h8v3", pipeline: "M4 4h4v16H4zM10 4h4v10h-4zM16 4h4v6h-4z", profile: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21a8 8 0 0 1 16 0",
  prefs: "M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0M14 4v4M8 10v4M16 16v4", resumes: "M6 3h9l4 4v14H6zM14 3v5h5M9 13h6M9 17h6",
  studio: "M6 3h9l4 4v6M14 3v5h5M6 3v18h7M9 13h5M9 17h3M18 15l.9 2.1L21 18l-2.1.9L18 21l-.9-2.1L15 18l2.1-.9z",
  sources: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18", queue: "M4 6h16M4 12h16M4 18h10",
  integrations: "M9 3v6M15 3v6M6 9h12v4a6 6 0 0 1-12 0zM12 19v2", credentials: "M5 11h14v10H5zM8 11V7a4 4 0 0 1 8 0v4",
  data: "M4 6c0-2 4-3 8-3s8 1 8 3-4 3-8 3-8-1-8-3zM4 6v12c0 2 4 3 8 3s8-1 8-3V6", sql: "M8 7l-5 5 5 5M16 7l5 5-5 5M14 4l-4 16",
  users: "M16 11a4 4 0 1 0 0-8M8 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM2 21a6 6 0 0 1 12 0M16 14a6 6 0 0 1 6 7", settings: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19 12a7 7 0 0 0-.1-1.2l2-1.5-2-3.4-2.3 1a7 7 0 0 0-2-1.2L14 3h-4l-.6 2.7a7 7 0 0 0-2 1.2l-2.3-1-2 3.4 2 1.5a7 7 0 0 0 0 2.4l-2 1.5 2 3.4 2.3-1a7 7 0 0 0 2 1.2L10 21h4l.6-2.7a7 7 0 0 0 2-1.2l2.3 1 2-3.4-2-1.5c.1-.4.1-.8.1-1.2z",
  audit: "M12 3l8 4v5c0 5-3.5 8-8 9-4.5-1-8-4-8-9V7z", backups: "M12 3v12M7 10l5 5 5-5M4 21h16", bolt: "M13 2L4 14h7l-1 8 9-12h-7z", search: "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.3-4.3",
  sun: "M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM12 1v2M12 21v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M1 12h2M21 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4",
  check: "M5 13l4 4L19 7", out: "M14 4h6v6M20 4l-9 9M18 14v6H4V6h6", logout: "M9 21H4V3h5M16 17l5-5-5-5M21 12H9",
  github: "M9 19c-4 1.5-4-2-6-2.5M15 21v-3.5c0-1 .1-1.4-.5-2 2.8-.3 5.5-1.4 5.5-6a4.6 4.6 0 0 0-1.3-3.2 4.2 4.2 0 0 0-.1-3.2s-1-.3-3.4 1.3a11.6 11.6 0 0 0-6 0C6.8 2.8 5.8 3.1 5.8 3.1a4.2 4.2 0 0 0-.1 3.2A4.6 4.6 0 0 0 4.4 9.5c0 4.6 2.7 5.7 5.5 6-.6.6-.6 1.2-.5 2V21",
  linkedin: "M4 4h16v16H4zM8 10v6M8 7v.01M12 16v-6M12 12.5a2.5 2.5 0 0 1 5 0V16",
  spark: "M12 3l1.8 4.7L18 9.5l-4.2 1.8L12 16l-1.8-4.7L6 9.5l4.2-1.8zM19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z",
  arrowUp: "M12 19V5M5 12l7-7 7 7", arrowDown: "M12 5v14M19 12l-7 7-7-7",
  eyeOff: "M3 3l18 18M10.6 10.6a2 2 0 0 0 2.8 2.8M9.9 5.1A10 10 0 0 1 12 5c6 0 10 7 10 7a17 17 0 0 1-3.1 3.9M6.6 6.6C3.9 8.4 2 12 2 12s4 7 10 7a9.6 9.6 0 0 0 5.4-1.6",
  moon: "M20.5 14.5A8.5 8.5 0 0 1 9.5 3.5a8.5 8.5 0 1 0 11 11z",
  shield: "M12 3l8 3v6c0 5-3.4 8.3-8 9-4.6-.7-8-4-8-9V6zM9 12l2 2 4-4",
  target: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM12 13a1 1 0 1 0 0-2 1 1 0 0 0 0 2z",
  send: "M22 2L11 13M22 2l-7 20-4-9-9-4z", outreach: "M22 2L11 13M22 2l-7 20-4-9-9-4z",
  copilot: "M12 3v3M7 6h10a3 3 0 0 1 3 3v6a3 3 0 0 1-3 3h-4l-4 3v-3H7a3 3 0 0 1-3-3V9a3 3 0 0 1 3-3zM9 11.5v1M15 11.5v1",
  status: "M3 12h4l3-8 4 16 3-8h4", activity: "M3 12h4l3-8 4 16 3-8h4",
  cloud: "M7 18a5 5 0 0 1-.6-9.96A6 6 0 0 1 17.8 9.5 4.25 4.25 0 0 1 17.5 18z",
  chevR: "M9 6l6 6-6 6", chevD: "M6 9l6 6 6-6", arrowR: "M5 12h14M13 6l6 6-6 6",
  x: "M18 6L6 18M6 6l12 12", plus: "M12 5v14M5 12h14",
  pin: "M12 21s-7-6.2-7-11.5a7 7 0 0 1 14 0C19 14.8 12 21 12 21zM12 12a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z",
  briefcase: "M3 8h18v12H3zM8 8V5h8v3M3 13h18", clock: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3 2",
  alert: "M12 3l10 18H2zM12 10v4M12 17.5v.01", eye: "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
  file: "M6 3h9l4 4v14H6zM14 3v5h5", list: "M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01",
  tags: "M3 12V4h8l10 10-8 8zM7.5 8.5a1 1 0 1 0 0-2 1 1 0 0 0 0 2z",
  coin: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM15 9.5c-.5-1-1.6-1.5-3-1.5-1.7 0-3 .9-3 2s1.3 1.6 3 2 3 .9 3 2-1.3 2-3 2c-1.4 0-2.5-.5-3-1.5M12 6v2M12 16v2",
  globe: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18",
  trendUp: "M3 17l6-6 4 4 8-8M15 7h6v6", trendDown: "M3 7l6 6 4-4 8 8M15 17h6v-6",
  layers: "M12 3l9 5-9 5-9-5zM3 13l9 5 9-5", user: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21a8 8 0 0 1 16 0",
  cmd: "M9 6a3 3 0 1 0-3 3h12a3 3 0 1 0-3-3v12a3 3 0 1 0 3-3H6a3 3 0 1 0 3 3z",
  guide: "M4 4h6a3 3 0 0 1 2 1 3 3 0 0 1 2-1h6v15h-6a3 3 0 0 0-2 1 3 3 0 0 0-2-1H4zM12 5v15",
  mysettings: "M3 4h18v12H3zM8 20h8M12 16v4", download: "M12 3v12M7 10l5 5 5-5M4 21h16", upload: "M12 15V3M7 8l5-5 5 5M4 21h16", reset: "M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5",
  refresh: "M21 12a9 9 0 0 1-15.5 6.2L3 16M3 12a9 9 0 0 1 15.5-6.2L21 8M21 3v5h-5M3 21v-5h5", play: "M7 4l13 8-13 8z", pause: "M7 4h3v16H7zM14 4h3v16h-3z",
  copy: "M9 9h11v11H9zM5 15H4V4h11v1", keyboard: "M3 6h18v12H3zM7 10h.01M11 10h.01M15 10h.01M7 14h10",
};
function icon(name) {
  const s = document.createElementNS(NS, "svg");
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("class", "ico"); s.setAttribute("aria-hidden", "true"); s.setAttribute("focusable", "false");
  const p = document.createElementNS(NS, "path"); p.setAttribute("d", ICONS[name] || ICONS.bolt); s.append(p);
  return s;
}

async function api(path, opts = {}) {
  const init = { method: opts.method || "GET", headers: {}, credentials: "same-origin" };
  if (init.method !== "GET") { init.headers["X-CSRF-Token"] = state.csrf; }
  if (opts.body !== undefined) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(opts.body); }
  let res;
  try { res = await fetch(path, init); }
  catch { throw new Error("Can't reach the CareerOS server. Check that it is still running, then reload this page."); }
  if (res.status === 401 && !path.startsWith("/api/login")) {
    state.user = null;
    if (path !== "/api/me") boot();
    throw new Error("Signed out");
  }
  const data = res.headers.get("content-type")?.includes("json") ? await res.json() : await res.text();
  if (!res.ok) throw new Error(typeof data === "object" ? (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail)) : data);
  return data;
}
const post = (p, body) => api(p, { method: "POST", body: body ?? {} });
const put = (p, body) => api(p, { method: "PUT", body });
const patch = (p, body) => api(p, { method: "PATCH", body });
const del = (p) => api(p, { method: "DELETE" });

function toast(msg, err) {
  let box = $(".toasts"); if (!box) { box = h("div", { class: "toasts", role: "status", "aria-live": "polite" }); document.body.append(box); }
  const secs = Prefs.get("toast"), t = h("div", { class: "toast" + (err ? " err" : "") }, h("span", {}, msg));
  if (secs === 0) t.append(h("button", { class: "toast-x", type: "button", "aria-label": "Dismiss notification", onclick: () => t.remove() }, icon("x")));
  box.append(t);
  if (secs !== 0) setTimeout(() => t.remove(), Math.max(err ? 6000 : 3200, secs * 1000));
}
async function act(fn, ok) { try { const r = await fn(); if (ok) toast(ok); return r; } catch (e) { toast(e.message, true); } }

function overlay(content, cls = "") {
  const prev = document.activeElement;
  const ov = h("div", { class: "ov " + cls, onclick: (e) => { if (e.target === ov) close(); } }, content);
  const key = (e) => { if (e.key === "Escape" && [...document.querySelectorAll(".ov")].pop() === ov) { e.stopPropagation(); close(); } };
  function close() { ov.remove(); document.removeEventListener("keydown", key); if (prev && prev.isConnected && prev.focus) prev.focus({ preventScroll: true }); }
  document.addEventListener("keydown", key); document.body.append(ov);
  return close;
}
function drawer(build) { const box = h("div", { class: "drawer", role: "dialog", "aria-modal": "true", tabindex: "-1" }); const close = overlay(box); build(box, close); if (!box.contains(document.activeElement)) box.focus({ preventScroll: true }); return close; }
function modal(title, fields, okLabel = "OK", danger = false) {
  return new Promise((resolve) => {
    const inputs = fields.map((f) => f.type === "select"
      ? h("select", {}, f.options.map((o) => h("option", { value: o }, o)))
      : f.type === "textarea" ? h("textarea", { placeholder: f.placeholder || "" }) : h("input", { type: f.type || "text", placeholder: f.placeholder || "", value: f.value || "" }));
    let close;
    const done = (v) => { close(); resolve(v); };
    const box = h("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-label": title }, h("h3", { style: "margin:0 0 6px;font-size:18px" }, title),
      ...fields.map((f, i) => [f.label ? h("label", { class: "f" }, f.label) : null, inputs[i]]),
      h("div", { class: "row", style: "justify-content:flex-end;margin-top:16px" },
        h("button", { class: "btn", onclick: () => done(null) }, "Cancel"),
        h("button", { class: "btn " + (danger ? "bad" : "pri"), onclick: () => done(inputs.map((i) => i.value)) }, okLabel)));
    close = overlay(box, "c"); inputs[0]?.focus();
  });
}
const confirmBox = async (title, okLabel = "Confirm", danger = false) => (await modal(title, [], okLabel, danger)) !== null;

function ring(score, size = 46) {
  const v = score == null ? 0 : Math.max(0, Math.min(100, Math.round(score))), sw = size >= 56 ? 5 : size >= 40 ? 4 : 3.5, r = size / 2 - sw - 0.5, c = 2 * Math.PI * r;
  const band = score == null ? "none" : v >= 70 ? "good" : v >= 40 ? "warn" : "bad";
  const s = document.createElementNS(NS, "svg"); s.setAttribute("width", size); s.setAttribute("height", size); s.setAttribute("viewBox", `0 0 ${size} ${size}`); s.setAttribute("aria-hidden", "true");
  const arc = (cls, offset) => {
    const ci = document.createElementNS(NS, "circle");
    Object.entries({ class: cls, cx: size / 2, cy: size / 2, r, fill: "none", "stroke-width": sw, "stroke-linecap": "round", "stroke-dasharray": c.toFixed(2), "stroke-dashoffset": offset.toFixed(2) }).forEach(([k, x]) => ci.setAttribute(k, x));
    s.append(ci); return ci;
  };
  arc("track", 0);
  const val = score == null ? null : arc("val", c);
  // Mount at empty, then animate to the score (CSS transition on stroke-dashoffset; reduced-motion users get it instantly).
  if (val) requestAnimationFrame(() => requestAnimationFrame(() => val.setAttribute("stroke-dashoffset", (c * (1 - v / 100)).toFixed(2))));
  return h("div", { class: "ring " + band, style: `width:${size}px;height:${size}px;--ring-fs:${Math.max(10, Math.round(size * 0.27))}px`, role: "img", "aria-label": score == null ? "Not scored" : `Fit score ${v} of 100` },
    s, h("b", {}, score == null ? "–" : v));
}
let sparkSeq = 0;
// spark(values) keeps the old call shape; opts: { area: true (default), height, label }.
function spark(values, opts = {}) {
  const vals = (values || []).map((v) => +v || 0), W = 100, H = opts.height || 32, area = opts.area !== false;
  const s = document.createElementNS(NS, "svg"); s.setAttribute("viewBox", `0 0 ${W} ${H}`); s.setAttribute("preserveAspectRatio", "none"); s.setAttribute("class", "spark");
  if (opts.label) { s.setAttribute("role", "img"); s.setAttribute("aria-label", opts.label); } else s.setAttribute("aria-hidden", "true");
  const set = (el, attrs) => { Object.entries(attrs).forEach(([k, x]) => el.setAttribute(k, x)); return el; };
  if (vals.length < 2) {
    s.classList.add("spark-empty");
    s.append(set(document.createElementNS(NS, "line"), { x1: 0, x2: W, y1: H - 2, y2: H - 2, class: "sp-base", "stroke-width": 1.5, "stroke-dasharray": "3 4", "vector-effect": "non-scaling-stroke" }));
    return s;
  }
  const max = Math.max(1, ...vals), pts = vals.map((v, i) => [(i / (vals.length - 1)) * W, H - 3 - (v / max) * (H - 6)]);
  const line = pts.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(2)},${y.toFixed(2)}`).join("");
  if (area) {
    const id = "spk" + ++sparkSeq, defs = document.createElementNS(NS, "defs"), g = set(document.createElementNS(NS, "linearGradient"), { id, x1: 0, y1: 0, x2: 0, y2: 1 });
    g.append(set(document.createElementNS(NS, "stop"), { offset: "0%", style: "stop-color:var(--spark-c,var(--brand));stop-opacity:.24" }), set(document.createElementNS(NS, "stop"), { offset: "100%", style: "stop-color:var(--spark-c,var(--brand));stop-opacity:0" }));
    defs.append(g); s.append(defs, set(document.createElementNS(NS, "path"), { d: `${line}L${W},${H}L0,${H}Z`, fill: `url(#${id})`, stroke: "none" }));
  }
  s.append(set(document.createElementNS(NS, "path"), { class: "sp-line", d: line, fill: "none", "stroke-width": 1.75, "stroke-linejoin": "round", "stroke-linecap": "round", "vector-effect": "non-scaling-stroke" }));
  return s;
}
// Reusable KPI card. Keeps .card.kpi/.l/.v so existing styles and callers stay compatible.
function kpiCard({ label, value, iconName, foot, chart, tone = "", onClick, hint, extra }) {
  const card = h("div", { class: "card kpi" + (tone ? " tone-" + tone : "") + (onClick ? " click" : ""), title: hint || null,
    role: onClick ? "button" : null, tabindex: onClick ? "0" : null, "aria-label": onClick ? `${label}: ${value}` : null,
    onclick: onClick || null, onkeydown: onClick ? (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onClick(); } } : null },
    h("div", { class: "kpi-top" }, h("div", { class: "l" }, label), iconName ? h("span", { class: "kpi-ico" }, icon(iconName)) : null),
    h("div", { class: "v" }, value), extra || null, chart || null, foot ? h("div", { class: "kpi-foot" }, foot) : null);
  return card;
}
const HUE_CACHE = {};
function monogram(name, size = 32) {
  const n = String(name || "?").trim() || "?";
  const hue = HUE_CACHE[n] ?? (HUE_CACHE[n] = [...n].reduce((a, ch) => (a * 31 + ch.charCodeAt(0)) >>> 0, 7) % 360);
  const initials = n.split(/[\s\-_.&]+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase() || n[0].toUpperCase();
  return h("span", { class: "mono-av", "aria-hidden": "true", style: `--h:${hue};width:${size}px;height:${size}px` }, initials);
}
const spinner = () => h("span", { class: "spin", "aria-hidden": "true" });
const bars = (items, max, cls = "") => items.map((i) => h("div", { class: "brow" }, h("span", {}, i.label), h("div", { class: "bar " + cls }, h("i", { style: `width:${Math.max(3, (i.value / (max || 1)) * 100)}%` })), h("span", { class: "mute" }, i.value)));
const tag = (text, kind = "") => h("span", { class: "tag " + kind }, text);
const verdictTag = (v) => v ? tag(v, { strong: "good", possible: "info", review: "warn", weak: "", excluded: "bad" }[v] || "") : null;
const stateKind = (s) => ({ AWAITING_APPROVAL: "warn", APPROVED: "info", SUBMITTED_UNVERIFIED: "brand", SUBMITTED_VERIFIED: "good", FAILED: "bad", NEEDS_USER: "bad" }[s] || "");
const ago = (iso) => { if (!iso) return "–"; const m = Math.round((Date.now() - new Date(iso)) / 60000); return m < 1 ? "just now" : m < 60 ? m + "m ago" : m < 1440 ? Math.round(m / 60) + "h ago" : Math.round(m / 1440) + "d ago"; };
const empty = (t, s, action) => h("div", { class: "empty" }, h("b", {}, t), s, action ? h("div", { style: "margin-top:12px" }, action) : null);
const skeleton = () => h("div", {}, h("div", { class: "sk", style: "width:40%;height:28px" }), h("div", { class: "sk" }), h("div", { class: "sk" }), h("div", { class: "sk", style: "width:70%" }));
const pageHead = (title, sub, ...actions) => h("div", { class: "ph" }, h("div", {}, h("h1", {}, title), sub ? h("p", {}, sub) : null), h("div", { class: "row" }, actions));
const field = (label, input) => h("div", {}, h("label", { class: "f" }, label), input);
const toggle = (on, onchange) => {
  const flip = () => { s.classList.toggle("on"); const v = s.classList.contains("on"); s.setAttribute("aria-checked", String(v)); onchange(v); };
  const s = h("div", { class: "sw" + (on ? " on" : ""), role: "switch", tabindex: "0", "aria-checked": String(!!on), onclick: flip,
    onkeydown: (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); flip(); } } });
  return s;
};

function table(cols, rows, onRow) {
  return h("div", { class: "tw" }, h("table", {}, h("thead", {}, h("tr", {}, cols.map((c) => h("th", {}, c.label)))),
    h("tbody", {}, rows.map((r) => h("tr", { onclick: onRow ? () => onRow(r) : null, style: onRow ? "cursor:pointer" : "" },
      cols.map((c) => h("td", {}, c.render ? c.render(r) : r[c.key] ?? ""))))))
  );
}

function download(path, name) {
  fetch(path, { credentials: "same-origin" }).then(async (r) => {
    if (!r.ok) {
      const data = await r.json().catch(() => ({}));
      const detail = data.detail;
      throw new Error(typeof detail === "string" ? detail : detail?.message || `Download failed (${r.status})`);
    }
    const b = await r.blob(); const a = h("a", { href: URL.createObjectURL(b), download: name }); a.click();
  }).catch((e) => toast(e.message, true));
}
function copy(text) { navigator.clipboard.writeText(text).then(() => toast("Copied"), () => toast("Copy failed", true)); }
