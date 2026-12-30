"use strict";
// "Appearance & device": per-device preferences stored by prefs.js. Every control applies instantly; nothing here talks to the server.
function shortcutSheet() {
  const rows = [[[MOD_KEY], "Search pages and actions"], [["?"], "Show this cheat sheet"], [["g", "h"], "Go to Command center"], [["g", "j"], "Go to Jobs"],
    [["g", "i"], "Go to Approvals"], [["g", "p"], "Go to Pipeline"], [["g", "r"], "Go to Resumes"], [["g", "a"], "Go to Appearance & device"], [["Esc"], "Close dialogs and the menu"]];
  let close;
  const box = h("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-label": "Keyboard shortcuts" },
    h("h3", { style: "margin:0 0 6px;font-size:18px" }, "Keyboard shortcuts"),
    Prefs.get("shortcuts") ? null : h("p", { class: "mute", style: "margin:0 0 8px" }, "Single-key shortcuts are off. Only the search shortcut works until you turn them on in Appearance & device."),
    h("dl", { class: "ms-keys" }, rows.map(([keys, label]) => [h("dt", {}, keys.map((k, i) => [i ? h("span", { class: "mute" }, "then") : null, h("span", { class: "kbd" }, k)])), h("dd", {}, label)])),
    h("div", { class: "row", style: "justify-content:flex-end;margin-top:16px" }, h("button", { class: "btn pri", type: "button", onclick: () => close() }, "Close")));
  close = overlay(box, "c"); box.querySelector(".btn").focus();
}

PAGES.mysettings = async () => {
  const P = Prefs, syncs = [], role = state.user.role;
  const live = h("div", { class: "sr", role: "status", "aria-live": "polite" });
  let announceT;
  const say = (msg) => { clearTimeout(announceT); announceT = setTimeout(() => { live.textContent = msg; }, 30); };
  const set = (patch, msg) => { P.set(patch); if (msg) say(msg); };
  let uid = 0;

  const row = (label, hint, control, labelFor) => {
    const id = "ms-l" + ++uid;
    return h("div", { class: "ms-row" },
      h("div", { class: "ms-t" }, h("div", { class: "ms-l", id }, label), hint ? h("div", { class: "ms-h" }, hint) : null),
      h("div", { class: "ms-c" }, control));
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
  const prev = h("div", { class: "ms-prev" });
  const drawPrev = () => prev.replaceChildren(
    h("div", { class: "ms-pv-a" }, h("b", {}, "Senior Product Engineer"), h("span", { class: "mute" }, "Northwind · Remote"), h("div", { class: "chips" }, tag("Strong fit", "good"), tag("Awaiting approval", "warn"), tag("Brand", "brand"))),
    h("div", { class: "ms-pv-b" },
      h("div", {}, h("span", { class: "mute" }, "Contact "), h("span", { class: "sens", tabindex: "0" }, "recruiter@example.com")),
      h("div", {}, h("span", { class: "mute" }, "Salary "), h("span", { class: "sens", tabindex: "0" }, `${P.fmt.money(125000)} / year`)),
      h("div", {}, h("span", { class: "mute" }, "Updated "), P.fmt.dateTime(new Date())),
      h("div", {}, h("span", { class: "mute" }, "Applications "), P.fmt.number(12345.6, { maximumFractionDigits: 1 }))),
    h("div", { class: "row" }, h("button", { class: "btn pri", type: "button" }, "Primary"), h("button", { class: "btn", type: "button" }, "Secondary"),
      h("div", { class: "seg sm", "aria-hidden": "true" }, h("button", { type: "button", tabindex: "-1", class: "on" }, "On"), h("button", { type: "button", tabindex: "-1" }, "Off")),
      h("button", { class: "btn", type: "button", onclick: () => toast("This is how notifications will look.") }, "Show notification")));
  syncs.push(drawPrev);

  const card = (id, title, ico, ...kids) => h("section", { class: "card ms-card", id: "ms-" + id, tabindex: "-1", "aria-labelledby": "ms-h-" + id },
    h("h3", { id: "ms-h-" + id }, icon(ico), title), ...kids);

  const fileIn = h("input", { type: "file", accept: "application/json,.json", hidden: true, "aria-label": "Import settings file", onchange: async () => {
    const f = fileIn.files[0]; fileIn.value = ""; if (!f) return;
    try { if (f.size > 8192) throw new Error("That file is too large to be a CareerOS settings export."); toast(`Imported ${P.importJson(await f.text())} settings`); say("Settings imported"); }
    catch (e) { toast(e.message, true); }
  } });
  const doExport = () => {
    const a = h("a", { href: URL.createObjectURL(new Blob([P.exportJson()], { type: "application/json" })), download: "careeros-settings.json" });
    document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 1000); say("Settings exported");
  };
  const doReset = async () => { if (await confirmBox("Reset all Appearance & device settings on this browser to their defaults?", "Reset", true)) { P.reset(); say("Settings reset to defaults"); toast("Settings reset to defaults"); } };

  const sections = [["look", "Appearance"], ["work", "Workspace"], ["a11y", "Accessibility"], ["region", "Regional"], ["privacy", "Privacy"], ["data", "Data"]];
  const rail = h("nav", { class: "ms-rail", "aria-label": "Settings sections" }, sections.map(([id, t]) =>
    h("button", { type: "button", class: "ms-ri", onclick: () => { const el = $("#ms-" + id); if (el) { el.scrollIntoView({ block: "start" }); el.focus({ preventScroll: true }); } } }, t)));

  const locales = P.LOCALES.map((l) => [l, l === "auto" ? "Browser default" : (() => { try { return `${new Intl.DisplayNames(["en"], { type: "language", languageDisplay: "standard" }).of(l)} (${l})`; } catch { return l; } })()]);
  const money = P.CURRENCIES.map((c) => [c, c]);
  const root = h("div", { class: "ms" }, live,
    pageHead("Appearance & device", "These preferences are saved in this browser only. They never leave your device and don't change your account or server."),
    h("div", { class: "ms-grid" }, rail, h("div", { class: "ms-main" },
      h("section", { class: "card ms-card ms-preview", "aria-labelledby": "ms-h-prev" }, h("h3", { id: "ms-h-prev" }, icon("eye"), "Live preview"), prev),
      card("look", "Appearance", "sun",
        row("Theme", "System follows your device and updates live.", segmented("theme", [["light", "Light"], ["dark", "Dark"], ["system", "System"]], "Theme")),
        row("Accent colour", "Only colours with readable contrast are available.", swatches),
        row("Density", "Compact fits more on screen.", segmented("density", [["comfortable", "Comfortable"], ["compact", "Compact"]], "Density")),
        row("Text size", "Scales the whole interface.", segmented("fontScale", [[90, "90%"], [100, "100%"], [112, "112%"], [125, "125%"]], "Text size", (t) => `Text size: ${t}`))),
      card("work", "Workspace", "layers",
        row("Mode", "Simple hides advanced tools such as Email, Outreach, SQL and Audit. It only changes what is shown; access is unchanged.", segmented("mode", [["simple", "Simple"], ["advanced", "Advanced"]], "Mode")),
        row("Sidebar", "Desktop only. On small screens the menu stays a drawer.", segmented("sidebar", [["expanded", "Expanded"], ["collapsed", "Collapsed"]], "Sidebar")),
        row("Landing page", "Opened when you visit CareerOS without a page in the address.", landing()),
        row("Notification time", "How long confirmations stay on screen.", segmented("toast", [[3, "3s"], [5, "5s"], [8, "8s"], [0, "Until dismissed"]], "Notification time", (t) => `Notifications stay ${t === "Until dismissed" ? "until dismissed" : t}`)),
        row("Keyboard shortcuts", "Single-key shortcuts and ? for the cheat sheet. Search (" + MOD_KEY + ") always works.", h("div", { class: "row" }, switchFor("shortcuts", "Keyboard shortcuts", (v) => `Keyboard shortcuts ${v ? "on" : "off"}`),
          h("button", { class: "btn sm", type: "button", onclick: shortcutSheet }, icon("cmd"), "View shortcuts")))),
      card("a11y", "Accessibility", "shield",
        row("Motion", "Reduce hides animations and transitions. Auto follows your device.", segmented("motion", [["auto", "Auto"], ["reduce", "Reduce"]], "Motion")),
        row("Contrast", "High contrast strengthens borders, muted text and focus rings.", segmented("contrast", [["normal", "Normal"], ["high", "High"]], "Contrast"))),
      card("region", "Regional", "globe",
        row("Language & region", "Controls number, date and currency formats.", selectFor("locale", "Language and region", locales)),
        row("Date format", null, selectFor("dateFmt", "Date format", [["auto", "Automatic"], ["short", "Short"], ["medium", "Medium"], ["long", "Long"], ["iso", "ISO (2026-01-31)"]])),
        row("Currency", "Default currency for amounts shown without their own.", selectFor("currency", "Currency", money))),
      card("privacy", "Privacy", "eye",
        row("Blur sensitive values", "Blurs email addresses and salary figures until you hover, focus or tap them.", switchFor("blur", "Blur sensitive values", (v) => `Sensitive values ${v ? "blurred" : "visible"}`))),
      card("data", "Data", "file",
        h("p", { class: "mute", style: "margin:0 0 12px" }, "Exports contain only the preferences on this page, never account details, keys or tokens."),
        h("div", { class: "row" }, h("button", { class: "btn", type: "button", onclick: doExport }, icon("download"), "Export settings"),
          h("button", { class: "btn", type: "button", onclick: () => fileIn.click() }, icon("upload"), "Import settings"), fileIn,
          h("button", { class: "btn bad", type: "button", onclick: doReset }, icon("reset"), "Reset to defaults"))))));

  const paint = () => syncs.forEach((f) => f());
  paint();
  const off = P.on(() => { if (!root.isConnected && state.page !== "mysettings") { off(); return; } paint(); });
  return root;
};
