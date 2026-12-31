"use strict";
// "Appearance & device": personal preferences stored by prefs.js. Every control applies instantly; prefs.js keeps a copy on this device
// and syncs it to the signed-in account. Match weights are the one exception: they are workspace matching preferences (/api/prefs).
const shortcutRows = () => [[[MOD_KEY], "Search pages and actions"], [["?"], "Show this cheat sheet"], [["g", "h"], "Go to Command center"], [["g", "j"], "Go to Jobs"],
  [["g", "i"], "Go to Approvals"], [["g", "p"], "Go to Pipeline"], [["g", "r"], "Go to Resumes"], [["g", "a"], "Go to Appearance & device"], [["Esc"], "Close dialogs and the menu"]];
const shortcutList = (rows) => h("dl", { class: "ms-keys" }, rows.map(([keys, label]) => [h("dt", {}, keys.map((k, i) => [i ? h("span", { class: "mute" }, "then") : null, h("span", { class: "kbd" }, k)])), h("dd", {}, label)]));
function shortcutSheet() {
  const rows = shortcutRows();
  let close;
  const box = h("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-label": "Keyboard shortcuts" },
    h("h3", { style: "margin:0 0 6px;font-size:18px" }, "Keyboard shortcuts"),
    Prefs.get("shortcuts") ? null : h("p", { class: "mute", style: "margin:0 0 8px" }, "Single-key shortcuts are off. Only the search shortcut works until you turn them on in Appearance & device."),
    shortcutList(rows),
    h("div", { class: "row", style: "justify-content:flex-end;margin-top:16px" }, h("button", { class: "btn pri", type: "button", onclick: () => close() }, "Close")));
  close = overlay(box, "c"); box.querySelector(".btn").focus();
}

PAGES.mysettings = async () => {
  const P = Prefs, syncs = [], role = state.user.role;
  const live = h("div", { class: "sr", role: "status", "aria-live": "polite" });
  let announceT, savedT;
  const say = (msg) => { clearTimeout(announceT); announceT = setTimeout(() => { live.textContent = msg; }, 30); };
  const saved = h("div", { class: "ms-saved", "data-state": "ok" });
  const showSaved = (ok, quiet) => {
    clearTimeout(savedT);
    saved.dataset.state = ok ? (quiet ? "ok" : "flash") : "fail";
    const st = P.syncState(), quietText = { ok: "Synced to your account", pending: "Saving to your account…", fail: "Saved on this device · account sync failed, will retry on next change", off: "Saved on this device" }[st];
    saved.replaceChildren(icon(ok ? (quiet && st === "fail" ? "alert" : "check") : "alert"), h("span", {}, ok ? (quiet ? quietText : "Saved") : "Not saved: browser storage is blocked, so changes last only until this tab closes"));
    if (ok && !quiet) savedT = setTimeout(() => showSaved(true, true), 1600);
  };
  showSaved(true, true);
  syncs.push(() => { if (saved.dataset.state === "ok") showSaved(true, true); }); // account sync finished or failed in the background
  const set = (patch, msg) => { showSaved(P.set(patch)); if (msg) say(msg); };
  let uid = 0;
  const searchable = []; // { el, text }

  const row = (label, hint, control, keywords) => {
    const id = "ms-l" + ++uid;
    const el = h("div", { class: "ms-row" },
      h("div", { class: "ms-t" }, h("div", { class: "ms-l", id }, label), hint ? h("div", { class: "ms-h" }, hint) : null),
      h("div", { class: "ms-c" }, control));
    searchable.push({ el, text: `${label} ${typeof hint === "string" ? hint : ""} ${keywords || ""}`.toLowerCase() });
    return el;
  };
  // Segmented radio group (roving arrow-key focus) built on the existing .seg styles.
  const segmented = (key, options, label, fmtMsg) => {
    const btns = options.map(([value, text]) => h("button", { type: "button", role: "radio", "data-v": String(value), onclick: () => set({ [key]: value }, fmtMsg ? fmtMsg(text) : `${label}: ${text}`) }, text));
    const seg = h("div", { class: "seg ms-seg", role: "radiogroup", "aria-label": label, onkeydown: (e) => {
      const i = btns.indexOf(document.activeElement), d = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
      if (i < 0 || !d) return;
      e.preventDefault(); const n = btns[(i + d + btns.length) % btns.length]; n.focus(); n.click();
    } }, btns);
    syncs.push(() => btns.forEach((b, i) => { const on = String(options[i][0]) === String(P.get(key)); b.classList.toggle("on", on); b.setAttribute("aria-checked", String(on)); b.tabIndex = on ? 0 : -1; }));
    return seg;
  };
  const switchFor = (key, label, msg) => {
    const sw = toggle(P.get(key), (v) => set({ [key]: v }, msg(v)));
    sw.setAttribute("aria-label", label);
    syncs.push(() => { const on = !!P.get(key); sw.classList.toggle("on", on); sw.setAttribute("aria-checked", String(on)); });
    return sw;
  };
  const selectFor = (key, label, options, after) => {
    const sel = h("select", { "aria-label": label, onchange: () => { set({ [key]: sel.value }, `${label}: ${sel.selectedOptions[0].textContent}`); if (after) after(); } },
      options.map(([v, t]) => h("option", { value: v }, t)));
    syncs.push(() => { sel.value = String(P.get(key)); });
    return sel;
  };

  // Accent swatches; any colour that cannot reach 4.5:1 is disabled rather than offered.
  const swatches = h("div", { class: "ms-sws", role: "radiogroup", "aria-label": "Accent colour" }, Object.entries(P.ACCENTS).map(([id, a]) => {
    const ok = P.accentOk(id);
    const b = h("button", { type: "button", role: "radio", class: "ms-sw", "data-v": id, disabled: !ok, title: ok ? a.label : `${a.label} (unavailable: fails 4.5:1 contrast)`,
      "aria-label": a.label, style: `--sw:${a.light};--sw-d:${a.dark}`, onclick: () => set({ accent: id }, `Accent colour: ${a.label}`) }, icon("check"));
    return h("label", { class: "ms-swl" }, b, h("span", {}, a.label));
  }));
  syncs.push(() => swatches.querySelectorAll(".ms-sw").forEach((b) => { const on = b.dataset.v === P.get("accent"); b.classList.toggle("on", on); b.setAttribute("aria-checked", String(on)); b.tabIndex = on ? 0 : -1; }));
  swatches.addEventListener("keydown", (e) => {
    const list = [...swatches.querySelectorAll(".ms-sw:not(:disabled)")], i = list.indexOf(document.activeElement), d = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (i < 0 || !d) return; e.preventDefault(); const n = list[(i + d + list.length) % list.length]; n.focus(); n.click();
  });

  const landing = () => {
    const sel = h("select", { "aria-label": "Landing page", onchange: () => set({ landing: sel.value }, `Landing page: ${sel.selectedOptions[0].textContent}`) });
    const fill = () => {
      const cur = P.get("landing");
      sel.replaceChildren(h("option", { value: "" }, "Command center (default)"), ...Object.entries(TITLES)
        .filter(([id]) => id !== "home" && P.canSee(id, role) && !(P.get("mode") === "simple" && P.isAdvancedPage(id)))
        .map(([id, t]) => h("option", { value: id }, t)));
      sel.value = [...sel.options].some((o) => o.value === cur) ? cur : "";
    };
    fill(); syncs.push(fill); return sel;
  };

  // Live preview: reflects tokens, formatting and the sensitive-value blur.
  const osTheme = () => (window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches ? "Dark" : "Light");
  const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
  const prev = h("div", { class: "ms-prev" });
  const drawPrev = () => {
    const theme = P.get("theme"), acc = P.ACCENTS[P.get("accent")].label;
    prev.replaceChildren(
      h("div", { class: "chips ms-facts" },
        h("span", { class: "chip" }, icon("sun"), "Theme: ", theme === "system" ? `System (${P.resolvedTheme()})` : cap(theme)),
        h("span", { class: "chip" }, h("i", { class: "ms-dot" }), "Accent: ", acc),
        h("span", { class: "chip" }, icon("list"), "Density: ", cap(P.get("density"))),
        h("span", { class: "chip" }, icon("search"), "Text: ", P.get("fontScale") + "%")),
      h("div", { class: "ms-pv-grid" },
        h("div", { class: "ms-pv-kpi" }, h("div", { class: "l" }, "Applications"), h("div", { class: "v" }, P.fmt.number(1284)),
          h("div", { class: "ms-pv-foot" }, icon("trendUp"), "+12% this month")),
        h("div", { class: "ms-pv-job" },
          h("div", { class: "x" }, h("div", { class: "t" }, "Senior Product Engineer"), h("div", { class: "m" }, "Northwind · Remote · ", h("span", { class: "sens", tabindex: "0" }, `${P.fmt.money(125000)} / year`)),
            h("div", { class: "chips" }, tag("Strong fit", "good"), tag("Awaiting approval", "warn"))),
          h("div", { class: "m" }, P.fmt.date(new Date()))),
        h("div", { class: "ms-pv-card" },
          h("div", {}, h("span", { class: "mute" }, "Contact "), h("span", { class: "sens", tabindex: "0" }, "recruiter@example.com")),
          h("div", { class: "row" }, h("button", { class: "btn pri", type: "button", tabindex: "-1" }, "Primary"), h("button", { class: "btn", type: "button", tabindex: "-1" }, "Secondary"),
            h("div", { class: "seg sm" }, h("button", { type: "button", tabindex: "-1", class: "on" }, "On"), h("button", { type: "button", tabindex: "-1" }, "Off"))))));
  };
  syncs.push(drawPrev);

  const presetBtns = P.PRESETS.map((p) => h("button", { type: "button", class: "ms-preset", "aria-pressed": "false", "data-preset": p.id, onclick: () => set(p.patch, `Preset applied: ${p.label}`) },
    h("span", { class: "ms-pi" }, icon(p.icon)), h("span", { class: "ms-pt" }, h("b", {}, p.label), h("span", {}, p.desc))));
  syncs.push(() => presetBtns.forEach((b, i) => b.setAttribute("aria-pressed", String(P.matches(P.PRESETS[i].patch)))));

  // A card carries a one-line description and, when it owns a group of settings, a "Reset section" button.
  const cards = [];
  const card = (id, title, ico, desc, ...kids) => {
    const keys = P.GROUPS[id], head = [h("div", { class: "ms-ch" }, h("h3", { id: "ms-h-" + id }, icon(ico), title), h("p", { class: "ms-cd" }, desc))];
    if (keys) {
      const b = h("button", { type: "button", class: "btn sm ghost ms-rs", "aria-label": `Reset ${title} section to defaults`, onclick: () => { showSaved(P.resetKeys(keys)); say(`${title} reset to defaults`); toast(`${title} reset to defaults`); } }, icon("reset"), "Reset section");
      syncs.push(() => { b.disabled = P.atDefaults(keys); });
      head.push(b);
    }
    const el = h("section", { class: "card ms-card", id: "ms-" + id, tabindex: "-1", "aria-labelledby": "ms-h-" + id }, h("div", { class: "ms-head" }, head), ...kids);
    el.dataset.search = `${title} ${desc}`.toLowerCase();
    cards.push(el);
    return el;
  };

  const fileIn = h("input", { type: "file", accept: "application/json,.json", hidden: true, "aria-label": "Import settings file", onchange: async () => {
    const f = fileIn.files[0]; fileIn.value = ""; if (!f) return;
    try { if (f.size > 16384) throw new Error("That file is too large to be a CareerOS settings export."); toast(`Imported ${P.importJson(await f.text())} settings`); showSaved(true); say("Settings imported"); }
    catch (e) { toast(e.message, true); }
  } });
  const doExport = () => {
    const a = h("a", { href: URL.createObjectURL(new Blob([P.exportJson()], { type: "application/json" })), download: "careeros-settings.json" });
    document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 1000); say("Settings exported");
  };
  const doReset = async () => { if (await confirmBox("Reset all Appearance & device settings to their defaults? This also resets them on your other devices. Saved job views are kept.", "Reset", true)) { P.reset(); showSaved(true); say("Settings reset to defaults"); toast("Settings reset to defaults"); } };

  const wide = (label, hint, node, keywords) => { const el = row(label, hint, node, keywords); el.classList.add("ms-wide"); return el; };
  const fmtBytes = (n) => (n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : n < 1073741824 ? `${(n / 1048576).toFixed(1)} MB` : `${(n / 1073741824).toFixed(1)} GB`);

  // Everything below is read-only information about this device; it is recomputed on every change.
  const sysHint = h("span", { class: "ms-sys" });
  syncs.push(() => { sysHint.textContent = `Your device is currently using ${osTheme()}.`; });
  const testToast = h("button", { class: "btn", type: "button", onclick: () => toast("This is how notifications will look.") }, icon("bolt"), "Test notification");
  const keysBox = h("div", { class: "ms-keybox" });
  syncs.push(() => { keysBox.classList.toggle("off", !P.get("shortcuts")); keysBox.replaceChildren(...[shortcutList(shortcutRows().slice(0, 6)), P.get("shortcuts") ? null : h("p", { class: "ms-h" }, "Single-key shortcuts are off; only search works.")].filter(Boolean)); });
  const fmtBox = h("div", { class: "ms-fmt" });
  syncs.push(() => {
    const now = new Date(), tile = (k, v) => h("div", { class: "ms-tile" }, h("div", { class: "l" }, k), h("div", { class: "v" }, v));
    fmtBox.replaceChildren(tile("Date", P.fmt.date(now)), tile("Time", P.fmt.time(now)), tile("Number", P.fmt.number(1234567.891, { maximumFractionDigits: 2 })), tile("Currency", P.fmt.money(98765.43, undefined, { maximumFractionDigits: 2 })));
  });
  const devBox = h("div", { class: "ms-fmt ms-dev" }), storageVal = h("div", { class: "v" });
  const refreshStorage = () => {
    const u = P.usage(); let base = u ? `${fmtBytes(u.total)} (settings ${fmtBytes(u.mine)})` : "Unavailable";
    storageVal.textContent = base;
    if (navigator.storage && navigator.storage.estimate) navigator.storage.estimate().then((e) => { if (e && e.quota) storageVal.textContent = `${base} · site total ${fmtBytes(e.usage || 0)} of ${fmtBytes(e.quota)}`; }).catch(() => {});
  };
  syncs.push(() => {
    const tile = (k, v) => h("div", { class: "ms-tile" }, h("div", { class: "l" }, k), typeof v === "string" ? h("div", { class: "v" }, v) : v);
    devBox.replaceChildren(tile("Mode", cap(P.get("mode"))), tile("Role", cap(role)), tile("Browser storage used", storageVal),
      tile("Screen", `${innerWidth} × ${innerHeight} px · ${Math.round((devicePixelRatio || 1) * 100)}% scale`), tile("Device theme", osTheme()));
    refreshStorage();
  });
  const onResize = () => { if (!root.isConnected) { removeEventListener("resize", onResize); return; } paint(); };
  addEventListener("resize", onResize);

  // Identity: free-text labels saved when the field is committed (blur / Enter), never on every keystroke.
  const textFor = (key, label, placeholder) => {
    const inp = h("input", { type: "text", maxlength: 40, "aria-label": label, placeholder, autocomplete: "off",
      onchange: () => set({ [key]: inp.value.trim() }, inp.value.trim() ? `${label} saved` : `${label} cleared`),
      onkeydown: (e) => { if (e.key === "Enter") inp.blur(); } });
    syncs.push(() => { if (document.activeElement !== inp) inp.value = P.get(key); });
    return inp;
  };

  // Navigation: pin, hide and reorder sidebar pages. Locked pages cannot be hidden so settings stay reachable.
  const navBox = h("div", { class: "nav-ed" });
  let navFocus = null;
  const drawNav = () => {
    const hidden = P.get("navHidden"), pinned = P.get("navPinned");
    const groups = NAV.map(([g, items]) => [g, [...items].sort((a, b) => P.navRank(a[0]) - P.navRank(b[0]))]);
    const flat = () => groups.flatMap(([, items]) => items.map(([id]) => id));
    const move = (gi, i, d) => { const items = groups[gi][1], j = i + d; [items[i], items[j]] = [items[j], items[i]]; navFocus = `${items[j][0]}:${d}`; set({ navOrder: flat() }, `${items[j][1]} moved ${d < 0 ? "up" : "down"}`); };
    const flip = (key, list, id, label, max) => { if (!list.includes(id) && max && list.length >= max) { toast(`You can pin up to ${max} pages`, true); return; } navFocus = `${id}:${key}`; set({ [key]: list.includes(id) ? list.filter((x) => x !== id) : [...list, id] }, label); };
    navBox.replaceChildren(...groups.map(([g, items], gi) => h("div", { class: "nav-ed-g" }, h("div", { class: "nav-ed-h" }, g),
      h("ul", { class: "lay-list" }, items.map(([id, label], i) => {
        const isH = hidden.includes(id), isP = pinned.includes(id), locked = P.NAV_LOCKED.includes(id);
        return h("li", { class: "lay-item" + (isH ? " off" : "") },
          h("div", { class: "lay-move" },
            h("button", { class: "btn ghost sm icon-btn", type: "button", "data-k": `${id}:-1`, disabled: i === 0, "aria-label": `Move ${label} up`, onclick: () => move(gi, i, -1) }, icon("arrowUp")),
            h("button", { class: "btn ghost sm icon-btn", type: "button", "data-k": `${id}:1`, disabled: i === items.length - 1, "aria-label": `Move ${label} down`, onclick: () => move(gi, i, 1) }, icon("arrowDown"))),
          h("div", { class: "lay-x" }, h("b", {}, icon(id), label), isP ? tag("Pinned", "good") : null, isH ? tag("Hidden") : null),
          h("div", { class: "row nav-ed-a" },
            h("button", { class: "btn ghost sm icon-btn" + (isP ? " on" : ""), type: "button", "data-k": `${id}:navPinned`, "aria-pressed": String(isP), disabled: isH, title: isP ? "Unpin" : "Pin to top",
              "aria-label": `${isP ? "Unpin" : "Pin"} ${label}`, onclick: () => flip("navPinned", pinned, id, `${label} ${isP ? "unpinned" : "pinned"}`, 8) }, icon("pin")),
            h("button", { class: "btn ghost sm icon-btn", type: "button", "data-k": `${id}:navHidden`, "aria-pressed": String(isH), disabled: locked, title: locked ? "Always shown" : isH ? "Show" : "Hide",
              "aria-label": `${isH ? "Show" : "Hide"} ${label}`, onclick: () => flip("navHidden", hidden, id, `${label} ${isH ? "shown" : "hidden"}`) }, icon(isH ? "eyeOff" : "eye"))));
      })))));
    if (navFocus) { const k = navFocus, [fid, fd] = k.split(":"); navFocus = null; let b = navBox.querySelector(`[data-k="${k}"]`); if ((!b || b.disabled) && /^-?1$/.test(fd)) b = navBox.querySelector(`[data-k="${fid}:${-fd}"]`); if (b && !b.disabled) b.focus(); }
  };
  syncs.push(drawNav);

  // Jobs list defaults.
  const chipNames = { strong: "Strong fit", remote: "Remote", new: "New 24h", hide: "Hide filtered-out" };
  const chipBox = h("div", { class: "row wt-chips" }, P.JOB_CHIPS.map((id) => {
    const sw = toggle(P.get("jobsChips").includes(id), (on) => set({ jobsChips: P.JOB_CHIPS.filter((c) => (c === id ? on : P.get("jobsChips").includes(c))) }, `${chipNames[id]} chip ${on ? "shown" : "hidden"}`));
    sw.setAttribute("aria-label", `Show ${chipNames[id]} chip`);
    syncs.push(() => { const on = P.get("jobsChips").includes(id); sw.classList.toggle("on", on); sw.setAttribute("aria-checked", String(on)); });
    return h("label", { class: "lay-c", onclick: (e) => { if (!e.target.closest(".sw")) sw.click(); } }, sw, h("span", {}, chipNames[id]));
  }));
  const viewSel = h("select", { "aria-label": "Default view", onchange: () => set({ jobsView: viewSel.value }, `Default view: ${viewSel.selectedOptions[0].textContent}`) });
  syncs.push(() => {
    const own = Object.entries(P.get("jobViews"));
    viewSel.replaceChildren(...Object.entries(JOB_VIEWS).map(([id, v]) => h("option", { value: id }, v.name)), ...own.map(([id, v]) => h("option", { value: id }, `${v.name} (saved)`)));
    viewSel.value = [...viewSel.options].some((o) => o.value === P.get("jobsView")) ? P.get("jobsView") : "best";
  });

  // Match weights are workspace matching preferences on the server: saving rescores every job.
  const WEIGHT_DEFAULTS = { skills: 55, title: 20, location: 15, salary: 10, experience: 15, freshness: 5, timezone: 5 };
  const WEIGHT_LABELS = { skills: "Skills (verified facts)", title: "Title", location: "Location", salary: "Salary", experience: "Experience", freshness: "Freshness", timezone: "Timezone" };
  const wBox = h("div", { class: "wt" }, h("p", { class: "mute small" }, "Loading your weights…"));
  (async () => {
    let p;
    try { p = await api("/api/prefs"); } catch (e) { wBox.replaceChildren(h("p", { class: "mute small" }, `Could not load matching preferences: ${e.message}`)); return; }
    const w = { ...WEIGHT_DEFAULTS, ...(p.weights || {}) }, ro = !canWrite(), outs = {}, ins = {};
    const total = h("span", { class: "wt-total" });
    const draw = () => {
      const sum = Object.values(w).reduce((a, b) => a + b, 0);
      Object.keys(w).forEach((k) => { ins[k].value = w[k]; outs[k].textContent = `${w[k]} · ${sum ? Math.round((w[k] / sum) * 100) : 0}%`; });
      total.textContent = sum ? `Shares add up to 100% of the score` : "At least one weight must be above 0";
      saveB.disabled = ro || !sum;
    };
    const saveB = h("button", { class: "btn pri", type: "button", onclick: async () => {
      saveB.disabled = true;
      try { const r = await put("/api/prefs", { ...p, weights: { ...w } }); p = { ...p, weights: { ...w } }; toast(`Weights saved · ${r.rescored} jobs rescored`); say("Match weights saved"); }
      catch (e) { toast(e.message, true); }
      draw();
    } }, icon("check"), "Save & rescore");
    const resetB = h("button", { class: "btn ghost", type: "button", disabled: ro, onclick: () => { Object.assign(w, WEIGHT_DEFAULTS); draw(); say("Weights reset; save to apply"); } }, icon("reset"), "Reset to defaults");
    wBox.replaceChildren(
      ...Object.keys(WEIGHT_DEFAULTS).map((k) => {
        const id = "wt-" + k;
        ins[k] = h("input", { type: "range", id, min: 0, max: 100, step: 5, disabled: ro, oninput: () => { w[k] = +ins[k].value; draw(); } });
        outs[k] = h("output", { for: id, class: "wt-v" });
        return h("div", { class: "wt-row" }, h("label", { for: id }, WEIGHT_LABELS[k]), ins[k], outs[k]);
      }),
      h("div", { class: "row wt-foot" }, total, h("span", { style: "flex:1" }), resetB, saveB),
      h("p", { class: "mute small" }, ro ? "Viewers can see but not change match weights." : "Hard limits (location, remote, work authorisation, excluded companies) still apply whatever the weights."));
    draw();
  })();

  const sections = [["presets", "Presets"], ["look", "Appearance"], ["identity", "Identity"], ["work", "Workspace"], ["nav", "Navigation"], ["home", "Command center"], ["jobs", "Jobs list"], ["weights", "Match weights"],
    ["a11y", "Accessibility"], ["region", "Regional"], ["privacy", "Privacy"], ["device", "Device"], ["data", "Data"]];
  const rail = h("nav", { class: "ms-rail", "aria-label": "Settings sections" }, sections.map(([id, t]) =>
    h("button", { type: "button", class: "ms-ri", onclick: () => { const el = $("#ms-" + id); if (el) { if (el.hidden) { q.value = ""; filter(); } el.scrollIntoView({ block: "start" }); el.focus({ preventScroll: true }); } } }, t)));

  const q = h("input", { type: "search", class: "ms-q", placeholder: "Search settings", "aria-label": "Search settings", autocomplete: "off", oninput: () => filter() });
  const empty = h("div", { class: "card ms-empty", hidden: true }, icon("search"), h("div", {}, h("b", {}, "No settings match"), h("div", { class: "mute" }, "Try a shorter word such as theme, motion, or date.")));
  const filter = () => {
    const words = q.value.trim().toLowerCase().split(/\s+/).filter(Boolean); let shown = 0;
    cards.forEach((c) => {
      const rows = searchable.filter((r) => c.contains(r.el));
      let any = false;
      rows.forEach((r) => { const on = words.every((w) => (c.dataset.search + " " + r.text).includes(w)); r.el.hidden = !on; any = any || on; });
      c.hidden = !any; if (any) shown++;
    });
    empty.hidden = shown > 0;
    say(words.length ? `${shown} section${shown === 1 ? "" : "s"} match` : "");
  };

  const locales = P.LOCALES.map((l) => [l, l === "auto" ? "Browser default" : (() => { try { return `${new Intl.DisplayNames(["en"], { type: "language", languageDisplay: "standard" }).of(l)} (${l})`; } catch { return l; } })()]);
  const money = P.CURRENCIES.map((c) => [c, c]);
  const root = h("div", { class: "ms" }, live,
    pageHead("Appearance & device", "Make CareerOS yours. Preferences apply instantly and follow your account to every device; nothing here changes what you can access."),
    h("div", { class: "ms-bar" }, h("label", { class: "ms-search" }, icon("search"), q), saved),
    h("div", { class: "ms-grid" }, rail, h("div", { class: "ms-main" },
      h("section", { class: "ms-presets", id: "ms-presets", tabindex: "-1", "aria-label": "Quick presets" }, h("div", { class: "ms-pl" }, "Quick presets"), h("div", { class: "ms-pg" }, presetBtns)),
      h("section", { class: "card ms-card ms-preview", "aria-labelledby": "ms-h-prev" },
        h("div", { class: "ms-head" }, h("div", { class: "ms-ch" }, h("h3", { id: "ms-h-prev" }, icon("eye"), "Live preview"), h("p", { class: "ms-cd" }, "A sample card, job row and metric. They change as you do."))), prev),
      empty,
      card("look", "Appearance", "sun", "Theme, colour, density and text size.",
        row("Theme", h("span", {}, "System follows your device and updates live. ", sysHint), segmented("theme", [["light", "Light"], ["dark", "Dark"], ["system", "System"]], "Theme"), "follow system dark light os"),
        row("Accent colour", "Only colours with readable contrast are available.", swatches, "color"),
        row("Density", "Compact fits more on screen.", segmented("density", [["comfortable", "Comfortable"], ["compact", "Compact"]], "Density")),
        row("Text size", "Scales the whole interface.", segmented("fontScale", [[90, "90%"], [100, "100%"], [112, "112%"], [125, "125%"]], "Text size", (t) => `Text size: ${t}`), "font zoom scale")),
      card("identity", "Identity", "user", "How you and your workspace are named on screen. Useful for screenshots and demos.",
        row("Display name", "Shown in the sidebar and greeting instead of your sign-in name.", textFor("displayName", "Display name", "e.g. Alex"), "name nickname greeting"),
        row("Workspace name", "Replaces the automatic Cloud / Local label next to your role.", textFor("workspaceName", "Workspace name", "e.g. Job search 2026"), "label workspace"),
        row("Mask sign-in name", "When no display name is set, show your sign-in name partly hidden (an••••@…).", switchFor("maskIdentity", "Mask sign-in name", (v) => `Sign-in name ${v ? "masked" : "shown"}`), "privacy email hide")),
      card("work", "Workspace", "layers", "Mode, navigation, notifications and shortcuts.",
        row("Mode", "Simple hides advanced tools such as Email, Outreach, SQL and Audit. It only changes what is shown; access is unchanged.", segmented("mode", [["simple", "Simple"], ["advanced", "Advanced"]], "Mode")),
        row("Sidebar", "Desktop only. On small screens the menu stays a drawer.", segmented("sidebar", [["expanded", "Expanded"], ["collapsed", "Collapsed"]], "Sidebar"), "navigation menu"),
        row("Landing page", "Opened when you visit CareerOS without a page in the address.", landing(), "start home"),
        row("Notification time", "How long confirmations stay on screen.", h("div", { class: "ms-stack" }, segmented("toast", [[3, "3s"], [5, "5s"], [8, "8s"], [0, "Until dismissed"]], "Notification time", (t) => `Notifications stay ${t === "Until dismissed" ? "until dismissed" : t}`), testToast), "toast test"),
        row("Keyboard shortcuts", "Single-key shortcuts and ? for the cheat sheet. Search (" + MOD_KEY + ") always works.", h("div", { class: "row" }, switchFor("shortcuts", "Keyboard shortcuts", (v) => `Keyboard shortcuts ${v ? "on" : "off"}`),
          h("button", { class: "btn sm", type: "button", onclick: shortcutSheet }, icon("cmd"), "View all")), "hotkeys keys"),
        wide("Cheat sheet preview", null, keysBox, "shortcuts keyboard keys hotkeys")),
      card("nav", "Navigation", "list", "Pin favourite pages to the top of the sidebar, hide ones you never use and reorder each group.",
        wide("Sidebar pages", "Hidden pages stay reachable from search (" + MOD_KEY + "). Command center and this page cannot be hidden.", navBox, "sidebar menu pin hide reorder order")),
      card("home", "Command center", "home", "Choose which sections appear on your Command center and in what order.",
        wide("Sections", null, homeLayoutEditor(), "layout dashboard cards order hide kpi checklist matches")),
      card("jobs", "Jobs list", "jobs", "How the Jobs page opens.",
        row("Jobs per page", "Fewer rows load faster on slow connections.", segmented("jobsPageSize", [[10, "10"], [25, "25"], [50, "50"], [100, "100"]], "Jobs per page", (t) => `${t} jobs per page`), "pagination rows"),
        row("Default view", "Opened when you visit Jobs. Includes your saved views.", viewSel, "saved view filter"),
        row("Default sort", null, selectFor("jobsSort", "Default sort", [["", "From the view"], ["score", "Best match"], ["newest", "Newest"], ["company", "Company"]]), "order"),
        wide("Quick filter chips", "Choose which one-click filters appear above the list.", chipBox, "chips filters")),
      card("weights", "Match weights", "target", "How much each factor counts toward a job's match score. Saved for your workspace; saving rescores every job.",
        wide("Score components", null, wBox, "weights scoring skills salary location experience freshness timezone")),
      card("a11y", "Accessibility", "shield", "Motion and contrast for comfort and readability.",
        row("Motion", "Reduce hides animations and transitions. Auto follows your device.", segmented("motion", [["auto", "Auto"], ["reduce", "Reduce"]], "Motion"), "animation"),
        row("Contrast", "High contrast strengthens borders, muted text and focus rings.", segmented("contrast", [["normal", "Normal"], ["high", "High"]], "Contrast"))),
      card("region", "Regional", "globe", "How dates, numbers and money are written.",
        row("Language & region", "Controls number, date and currency formats.", selectFor("locale", "Language and region", locales), "locale"),
        row("Date format", null, selectFor("dateFmt", "Date format", [["auto", "Automatic"], ["short", "Short"], ["medium", "Medium"], ["long", "Long"], ["iso", "ISO (2026-01-31)"]])),
        row("Currency", "Default currency for amounts shown without their own.", selectFor("currency", "Currency", money), "money"),
        wide("Live sample", null, fmtBox, "date time number currency format")),
      card("privacy", "Privacy", "eye", "Hide personal details while screen sharing.",
        row("Blur sensitive values", "Blurs email addresses and salary figures until you hover, focus or tap them.", switchFor("blur", "Blur sensitive values", (v) => `Sensitive values ${v ? "blurred" : "visible"}`), "hide email salary")),
      card("device", "Device summary", "mysettings", "What this browser is using right now.",
        wide("This device", null, devBox, "storage mode role screen browser summary")),
      card("data", "Data", "file", "Back up, move or clear these preferences.",
        row("Export or import", "Exports contain only the preferences on this page, never account details, keys or tokens.", h("div", { class: "row" }, h("button", { class: "btn", type: "button", onclick: doExport }, icon("download"), "Export settings"),
          h("button", { class: "btn", type: "button", onclick: () => fileIn.click() }, icon("upload"), "Import settings"), fileIn), "backup json"),
        row("Reset everything", "Returns every setting on this page to its default.", h("button", { class: "btn bad", type: "button", onclick: doReset }, icon("reset"), "Reset to defaults"), "defaults clear")))));

  const paint = () => syncs.forEach((f) => f());
  paint();
  const off = P.on(() => { if (!root.isConnected && state.page !== "mysettings") { off(); return; } paint(); });
  return root;
};
