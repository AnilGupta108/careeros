"use strict";
// Resume Studio: tailor a resume to a job from verified facts, check it like an ATS would, apply suggestions in one click,
// and preview the exact PDF a recruiter's system parses. All claims stay backed by verified facts (enforced server-side).
const ST = { build: null, templates: [], plan: null, view: "studio", tab: "pdf", sel: new Set(), last: null, render: null, facts: null };
const TIER_LABEL = { free: "Free", pro: "Pro", premium: "Premium" };
const ST_TABS = [["pdf", "PDF", "p"], ["page", "Page", "l"], ["recruiter", "Recruiter view", "r"], ["edit", "Edit", "e"], ["versions", "Versions", "v"]];
const stNum = (v) => (v == null ? "–" : String(Math.round(v * 10) / 10));
const stNarrow = () => matchMedia("(max-width: 760px)").matches;
const stFile = (b, fmt, extra = "") => `/api/studio/builds/${b.id}/file/${fmt}?v=${b.version}${extra}`;
const stTpl = (id) => ST.templates.find((t) => t.id === id) || ST.templates[0];
const stReadOnly = () => state.user.role === "viewer";
const lockTag = (tier) => h("span", { class: "tag brand st-lock", title: `Needs the ${TIER_LABEL[tier]} plan` }, `${TIER_LABEL[tier]}`);

function stHighlight(text, keywords) {
  const forms = [...new Set(keywords.flatMap((k) => k.forms || []))].filter(Boolean).sort((a, b) => b.length - a.length);
  if (!forms.length) return [text];
  const esc = forms.map((f) => f.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const rx = new RegExp("(?<![A-Za-z0-9+#])(" + esc.join("|") + ")(?![A-Za-z0-9+#])", "gi");
  const out = []; let last = 0;
  for (const m of text.matchAll(rx)) { out.push(text.slice(last, m.index), h("mark", { class: "st-hit" }, m[0])); last = m.index + m[0].length; }
  out.push(text.slice(last));
  return out;
}

// HTML replica of the PDF layout. Used for thumbnails, the "Page" tab and the phone fallback; the PDF stays the source of truth.
function stPage(layout, t, cls = "") {
  const sep = (t.sep || " | ").trim();
  const sec = (title, ...kids) => h("section", { class: "rp-sec" }, h("h4", {}, title), kids);
  const parts = [];
  const skills = layout.skills?.length ? sec(t.skills_label || "Skills", h("p", {}, h("b", {}, "Skills: "), layout.skills.join(", "))) : null;
  if (layout.summary) parts.push(sec("Summary", h("p", {}, layout.summary)));
  if (t.skills_pos === "top") parts.push(skills);
  for (const b of layout.blocks || []) {
    parts.push(sec(b.heading, b.entries.map((e) => h("div", { class: "rp-entry" },
      e.title || e.org || e.dates ? h("div", { class: "rp-row" }, h("span", {}, e.title ? h("b", {}, e.title) : null, e.org ? h("i", {}, (e.title ? " — " : "") + e.org) : null), h("span", { class: "rp-date" }, e.dates || "")) : null,
      e.meta ? h("div", { class: "rp-meta" }, e.meta) : null,
      e.bullets.length ? h("ul", {}, e.bullets.map((x) => h("li", {}, x))) : null))));
  }
  if (t.skills_pos !== "top") parts.push(skills);
  return h("div", { class: `rp rp-${t.font === "Times" ? "serif" : "sans"} rp-${t.align} rp-h-${t.heading} rp-t-${t.id} ${cls}`, style: `--rp-accent:${t.accent}` },
    h("header", {}, h("div", { class: "rp-name" }, layout.name || "Your name"), layout.contacts?.length ? h("div", { class: "rp-contacts" }, layout.contacts.join(`  ${sep}  `)) : null),
    parts);
}

const ST_SAMPLE = {
  name: "Alex Example", contacts: ["alex@example.com", "+91 90000 00000", "linkedin.com/in/alex"], summary: "Backend engineer focused on Python services and data pipelines.",
  skills: ["Python", "FastAPI", "PostgreSQL", "Docker", "Kubernetes"],
  blocks: [{ heading: "Experience", entries: [{ title: "Software Engineer", org: "Example Corp", dates: "2022 – Present", meta: "", bullets: ["Built REST APIs in Python and FastAPI.", "Moved batch jobs to Kubernetes workers."] }] },
    { heading: "Education", entries: [{ title: "B.Tech, Computer Science", org: "Sample University", dates: "2018 – 2022", meta: "", bullets: [] }] }],
};

function stPlanPill() {
  const p = ST.plan, u = p.usage, l = p.limits;
  return h("span", { class: "st-plan", title: p.payment },
    h("span", { class: "tag " + (p.plan === "free" ? "" : "brand") }, p.label),
    h("span", { class: "mono mute" }, `${u.builds}/${l.builds} builds · ${u.edits}/${l.edits} edits today`));
}

async function stRefreshPlan() { ST.plan = await api("/api/studio/plan"); const pill = $(".st-plan"); if (pill) pill.replaceWith(stPlanPill()); }

async function stPlansModal() {
  const r = await api("/api/studio/plans");
  let close;
  const rows = r.users.map((u) => {
    const sel = h("select", { "aria-label": `Plan for ${u.username}` }, Object.entries(r.plans).map(([id, p]) => h("option", { value: id }, p.label)));
    sel.value = u.effective;
    sel.onchange = async () => { if (await act(() => put("/api/studio/plan", { username: u.username, plan: sel.value }), `${u.username} is now on ${r.plans[sel.value].label}`)) stRefreshPlan(); };
    return h("div", { class: "row sp st-planrow" }, h("div", {}, h("b", {}, u.username), " ", h("span", { class: "mute" }, u.role), u.plan ? null : h("span", { class: "mute" }, " · default")), sel);
  });
  const box = h("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-label": "Resume Studio plans" },
    h("h3", { style: "margin:0 0 4px;font-size:18px" }, "Resume Studio plans"),
    h("p", { class: "mute", style: "margin:0 0 12px" }, "Plans unlock templates and limits. There is no billing; you assign plans here."),
    h("div", { class: "st-plangrid" }, Object.entries(r.plans).map(([id, p]) => h("div", { class: "st-plancard" }, h("b", {}, p.label),
      h("ul", {}, h("li", {}, `${p.builds} auto-builds / day`), h("li", {}, `${p.edits} edits / day`), h("li", {}, p.suggestions ? `${p.suggestions} suggestions shown` : "All suggestions"),
        h("li", {}, p.apply_all ? "Apply many at once" : "Apply one at a time"), p.ai_polish ? h("li", {}, "AI polish") : null, p.bulk ? h("li", {}, `Bulk build ${p.bulk}`) : null,
        p.compare ? h("li", {}, "Version compare") : null, p.heatmap ? h("li", {}, "Keyword heatmap") : null, p.cover ? h("li", {}, "Matching cover letter") : null)))),
    h("div", { class: "st-planlist" }, rows),
    h("div", { class: "row", style: "justify-content:flex-end;margin-top:16px" }, h("button", { class: "btn pri", onclick: () => close() }, "Done")));
  close = overlay(box, "c");
}

// ---------- score + suggestions rail ----------
async function stApply(ids) {
  if (!ids.length) { toast("Choose at least one suggestion", true); return; }
  const r = await act(() => post(`/api/studio/builds/${ST.build.id}/apply`, { suggestion_ids: ids }));
  if (!r) return;
  ST.build = r.build; ST.sel.clear(); ST.last = r;
  const delta = r.after != null && r.before != null ? Math.round((r.after - r.before) * 10) / 10 : null;
  toast(`Applied ${r.applied.length} change${r.applied.length === 1 ? "" : "s"} · ATS ${stNum(r.before)} → ${stNum(r.after)}${delta ? ` (${delta > 0 ? "+" : ""}${delta})` : ""}`);
  stRefreshPlan(); ST.render();
}

function stBoostButton(b) {
  const lim = b.plan.limits, ro = stReadOnly();
  if (ro || b.score == null) return null;
  const done = b.score >= 100;
  return h("button", { class: "btn pri st-boost", disabled: done, title: done ? "Already 100" : "Apply every suggestion and confirm skills you have, in one go",
    onclick: () => (lim.apply_all ? stBoostModal(b) : toast("One-click optimise needs the Pro plan. Apply suggestions one by one, or ask an administrator to upgrade.", true)) },
    icon("spark"), done ? "Fully optimised" : b.score >= 95 ? "Optimise to 100" : "Fix everything → 95+", lim.apply_all ? null : lockTag("pro"));
}

async function stBoostModal(b, preselected = []) {
  let close;
  const body = h("div", { class: "st-boost-body" }, skeleton());
  const box = h("div", { class: "modal st-boost-modal", role: "dialog", "aria-modal": "true", "aria-label": "Apply all suggestions" },
    h("h3", { style: "margin:0 0 4px;font-size:18px" }, "Apply all suggestions"),
    h("p", { class: "mute", style: "margin:0 0 12px" }, "Applies every safe fix, re-scores, and repeats until nothing improves. Saved as one new version you can undo."),
    body);
  close = overlay(box, "c");
  let p;
  try { p = await api(`/api/studio/builds/${b.id}/optimize`); } catch (e) { body.replaceChildren(empty("Couldn't prepare the changes", e.message)); return; }

  const picked = new Set(preselected);
  const attest = h("input", { type: "checkbox", id: "st-attest" });
  const go_ = h("button", { class: "btn pri" }, icon("spark"), "Apply all suggestions");
  const est = h("b", { class: "mono" });
  const refresh = () => {
    const needAttest = picked.size > 0;
    attestRow.hidden = !needAttest;
    go_.disabled = (needAttest && !attest.checked) || (!p.changes.length && !picked.size);
    const all = p.gaps.length && picked.size === p.gaps.length;
    const selectedGain = [...picked].reduce((sum, name) => sum + (p.gaps.find((g) => g.display === name)?.impact || 0), 0);
    const after = all ? p.with_gaps : Math.min(p.with_gaps, p.projected + selectedGain);
    est.textContent = picked.size ? `\u2248 ${stNum(after)}` : stNum(p.projected);
    go_.replaceChildren(icon("spark"), picked.size
      ? `Confirm & add ${picked.size} skill${picked.size === 1 ? "" : "s"} \u2192 +${stNum(Math.max(0, after - p.projected))} pts`
      : "Apply all suggestions");
  };
  attest.onchange = refresh;
  const attestRow = h("label", { class: "st-attest" }, attest,
    h("span", {}, "I confirm I really have the ticked skills. They are saved as verified facts under my name and may appear in any resume. Recruiters and interviews will test them."));

  const gapRows = p.gaps.map((g) => {
    const c = h("input", { type: "checkbox", "aria-label": `I have ${g.display}`, onchange: (e) => { e.target.checked ? picked.add(g.display) : picked.delete(g.display); refresh(); } });
    c.checked = picked.has(g.display);
    return h("label", { class: "st-gaprow" }, c, h("span", { class: "st-gapname" }, g.display),
      tag(g.required ? "required" : "nice to have", g.required ? "bad" : "warn"), g.proposed ? h("span", { class: "mute" }, "awaiting your review") : null);
  });

  const stat = (label, value, cls = "") => h("div", { class: "st-bstat " + cls }, h("span", { class: "l" }, label), value);
  body.replaceChildren(...[
    h("div", { class: "st-bstats" },
      stat("Now", h("b", { class: "mono" }, stNum(p.before))),
      stat("Safe fixes with your current verified facts", h("b", { class: "mono" }, stNum(p.verified_ceiling ?? p.projected))),
      stat("After this", est, "hl")),
    p.changes.length ? h("details", { class: "st-bchanges", open: p.changes.length <= 6 }, h("summary", {}, `${p.changes.length} safe change${p.changes.length === 1 ? "" : "s"} from your verified facts`),
      h("ul", {}, [...new Set(p.changes)].map((c) => h("li", {}, c)))) : h("p", { class: "mute" }, "No more automatic wording or ordering fixes."),
    p.gaps.length ? h("div", { class: "st-bgaps" },
      h("div", { class: "st-kw-h" }, "Missing from the posting · tick only what you really have"),
      gapRows, attestRow,
      h("p", { class: "mute st-note" }, `If you confirm all ${p.gaps.length} skills: about ${stNum(p.with_gaps)} (conditional). Skills you leave unticked are never added.`)) :
      h("p", { class: "mute" }, "Every posting keyword is already covered."),
    !p.gaps.length && !p.target_met ? h("p", { class: "mute st-note" }, "The rest of the gap comes from wording or structure that needs your judgement; use the Edit tab.") : null,
    p.manual.length ? h("p", { class: "mute st-note" }, "Still needs a human touch: " + p.manual.join("; ")) : null,
    h("div", { class: "row", style: "justify-content:flex-end;gap:8px;margin-top:16px" },     h("button", { class: "btn ghost", onclick: () => close() }, "Cancel"), go_)].filter(Boolean));
  refresh();
  go_.onclick = async () => {
    go_.disabled = true; go_.replaceChildren(spinner(), "Applying and re-checking…");
    const r = await act(() => post(`/api/studio/builds/${b.id}/optimize`, { confirm_skills: [...picked], attest: picked.size ? attest.checked : false }));
    if (!r) { go_.replaceChildren(icon("spark"), "Apply all suggestions"); refresh(); return; }
    close();
    ST.build = r.build; ST.sel.clear(); ST.last = r;
    toast(`ATS ${stNum(r.before)} → ${stNum(r.after)}${r.target_met ? " · target reached" : r.gaps.length ? ` · ${r.gaps.length} keyword gap${r.gaps.length === 1 ? "" : "s"} left` : ""}`);
    stRefreshPlan(); ST.render();
  };
}

function stRail(b) {
  const rep = b.report, lim = b.plan.limits, ro = stReadOnly();
  const comps = (rep.components || []).filter((c) => c.score != null);
  const missingReq = (rep.missing || []).filter((m) => m.required), missingNice = (rep.missing || []).filter((m) => !m.required);
  const score = h("div", { class: "card st-score" },
    h("div", { class: "st-score-top" }, ring(b.score, 84),
      h("div", {}, h("div", { class: "l" }, "ATS match", h("span", { class: "st-approx", title: "An explainable approximation. No ATS vendor publishes its scoring; this checks the same things they parse: keywords, titles, sections, dates and whether the PDF text survives extraction." }, "≈")),
        h("div", { class: "st-band" }, tag(b.band || "–", { excellent: "good", good: "good", fair: "warn", weak: "bad" }[b.band] || "")),
        h("div", { class: "mute st-meta" }, `v${b.version} · ${stTpl(b.template)?.name || b.template}`))),
    stBoostButton(b),
    h("div", { class: "st-comps" }, comps.map((c) => h("div", { class: "st-comp" },
      h("div", { class: "row sp" }, h("span", {}, c.label), h("span", { class: "mono" }, stNum(c.score), h("span", { class: "mute" }, ` · ${c.weight}%`))),
      h("div", { class: "bar " + (c.score >= 85 ? "good" : c.score >= 60 ? "warn" : "bad") }, h("i", { style: `width:${Math.max(2, c.score)}%` }))))),
    (rep.matched || []).length || (rep.missing || []).length ? h("div", { class: "st-kw" },
      h("div", { class: "st-kw-h" }, "Keywords"),
      h("div", { class: "chips" }, (rep.matched || []).map((t) => h("span", { class: "tag good", title: "Found in the parsed PDF text" }, icon("check"), t)),
        missingReq.map((m) => h("span", { class: "tag bad", title: "Required by the posting, not in your verified facts" }, m.display)),
        missingNice.map((m) => h("span", { class: "tag warn", title: "Nice to have" }, m.display)))) : null);

  const sugg = b.suggestions || [];
  const usable = sugg.filter((s) => s.applicable && !s.locked);
  const lockedCount = sugg.filter((s) => s.locked).length;
  const counter = h("span", { class: "mono mute" });
  const syncCounter = () => { counter.textContent = ST.sel.size ? `${ST.sel.size} selected` : ""; applySel.disabled = ro || !ST.sel.size; };
  const applySel = h("button", { class: "btn pri sm", onclick: () => stApply([...ST.sel]), title: "Apply selected (A)" }, icon("check"), "Apply selected");
  const applyAll = h("button", { class: "btn sm", disabled: ro || !usable.length,
    onclick: () => (lim.apply_all || usable.length === 1 ? stApply(usable.map((s) => s.id)) : toast("Applying several suggestions at once needs the Pro plan. Apply them one by one, or ask an administrator to upgrade.", true)) },
    icon("spark"), `Apply all safe (${usable.length})`, !lim.apply_all && usable.length > 1 ? lockTag("pro") : null);
  const renderItem = (s) => {
    const can = s.applicable && !s.locked && !ro;
    const box = h("input", { type: "checkbox", disabled: !can, "aria-label": `Select: ${s.title}`, onchange: (e) => { e.target.checked ? ST.sel.add(s.id) : ST.sel.delete(s.id); syncCounter(); } });
    box.checked = ST.sel.has(s.id);
    const impactText = s.kind === "gap" ? `Potential +${stNum(s.impact ?? 0)} pts`
      : s.impact == null ? "+0.0 pts \u00b7 no score change predicted"
        : `${s.impact > 0 ? "+" : ""}${stNum(s.impact)} pts${s.impact === 0 ? " \u00b7 no score change" : ""}`;
    const imp = h("span", { class: "tag " + (s.impact > 0 ? "good" : "") + " mono" }, impactText);
    const missing = (b.report.missing || []).find((m) => m.term === s.term);
    return h("div", { class: "st-sg" + (s.locked ? " locked" : "") + (!s.applicable ? " gap" : "") },
      h("label", { class: "st-sg-check" }, box),
      h("div", { class: "st-sg-body" },
        h("div", { class: "st-sg-title" }, h("b", {}, s.title), imp, s.locked ? lockTag("pro") : null, !s.applicable ? tag("needs you", "warn") : null),
        h("div", { class: "st-sg-detail" }, s.locked ? "Upgrade to see this suggestion." : s.detail),
        h("div", { class: "row st-sg-act" },
          can ? h("button", { class: "btn sm", onclick: () => stApply([s.id]) }, "Apply") : null,
          !s.applicable && s.kind === "gap" && !ro ? h("button", { class: "btn sm", onclick: () => lim.apply_all
            ? stBoostModal(b, [missing?.display || s.term])
            : toast("Confirming skills in Fix everything needs the Pro plan.", true) }, icon("spark"), "Confirm if true") : null,
          !s.applicable && s.needs_confirmation && !ro ? h("button", { class: "btn sm ghost", onclick: async () => {
            const r = await act(() => post("/api/studio/facts/propose", { subject: missing?.display || s.term, job_id: b.job_id }));
            if (r) toast(r.created ? `Added "${missing?.display || s.term}" as a fact to verify in Profile & facts. It is not used until you verify it.` : `Already in your facts (${r.status}).`);
          } }, icon("plus"), "Add as a fact to verify") : null,
          !s.applicable && !s.needs_confirmation ? h("button", { class: "btn sm ghost", onclick: () => go("profile") }, "Open Profile & facts") : null)));
  };
  const groups = [
    ["improve", "Improvements", sugg.filter((s) => s.group === "improve")],
    ["confirm", "Confirm if true", sugg.filter((s) => s.group === "confirm")],
    ["polish", "Polish (no score change predicted)", sugg.filter((s) => s.group === "polish")],
    ["manual", "Needs manual editing", sugg.filter((s) => s.group === "manual")],
  ].filter(([, , rows]) => rows.length);
  const items = groups.map(([, label, rows]) => h("section", { class: "st-sg-group" }, h("h4", {}, label), rows.map(renderItem)));
  syncCounter();
  const suggestions = h("div", { class: "card st-sugg" },
    h("div", { class: "card-h" }, h("h3", {}, icon("spark"), "Suggestions", h("span", { class: "tag mono" }, sugg.length)), counter),
    h("p", { class: "mute st-note" }, "Each change uses only your verified facts and is re-checked before it's saved. Gaps are never filled with invented skills."),
    sugg.length ? h("div", { class: "row st-sg-bar" }, applySel, applyAll) : null,
    sugg.length ? items : h("div", { class: "empty" }, h("b", {}, "Nothing to fix"), "This version already follows every rule we check."),
    lockedCount ? h("div", { class: "st-upsell" }, icon("layers"), `${lockedCount} more suggestion${lockedCount === 1 ? "" : "s"} on Pro.`) : null);

  const checks = (rep.checks || []);
  const issues = checks.filter((c) => c.level !== "ok");
  const st = rep.stats || {};
  const health = h("div", { class: "card st-checks" },
    h("div", { class: "card-h" }, h("h3", {}, icon("shield"), "Recruiter checks"), h("span", { class: "mono mute" }, `${checks.length - issues.length}/${checks.length} pass`)),
    h("div", { class: "st-stats" }, [["Pages", st.pages], ["Words", st.words == null ? null : `${st.words}/360`], ["Bullets", st.bullets], ["With numbers", st.quantified]].map(([l, v]) => h("div", {}, h("span", { class: "l" }, l), h("b", { class: "mono" }, v ?? "–")))),
    h("ul", { class: "st-checklist" }, [...issues, ...checks.filter((c) => c.level === "ok")].map((c) => h("li", { class: "lvl-" + c.level }, h("i", { "aria-hidden": "true" }),
      h("div", {}, h("span", {}, c.label), c.detail ? h("small", {}, c.detail) : null)))),
    (rep.integrity || []).length ? h("details", { class: "st-integrity" }, h("summary", {}, "Parse integrity (PDF and Word round-trip)"),
      h("ul", { class: "st-checklist" }, rep.integrity.map((i) => h("li", { class: i.ok ? "lvl-ok" : "lvl-bad" }, h("i", { "aria-hidden": "true" }), h("div", {}, h("span", {}, i.label), i.detail ? h("small", {}, i.detail) : null))))) : null);

  const last = ST.last && ST.last.build?.id === b.id ? h("div", { class: "card st-diff" },
    h("div", { class: "card-h" }, h("h3", {}, "Last change"), h("span", { class: "mono" }, `${stNum(ST.last.before)} → ${stNum(ST.last.after)}`),
      h("button", { class: "btn sm ghost", "aria-label": "Dismiss", onclick: () => { ST.last = null; ST.render(); } }, icon("x"))),
    h("div", { class: "st-difflines" }, (ST.last.diff || []).slice(0, 40).map((d) => h("div", { class: d.op === "+" ? "add" : "del" }, h("span", {}, d.op), String(d.text).replace(/^- /, "")))),
    b.versions.length > 1 && !ro ? h("button", { class: "btn sm", onclick: async () => { const prev = b.versions[b.versions.length - 2].version; const r = await act(() => post(`/api/studio/builds/${b.id}/revert/${prev}`), `Restored v${prev} as a new version`); if (r) { ST.build = r; ST.last = null; ST.render(); } } }, icon("reset"), "Undo") : null) : null;
  return [last, score, suggestions, health];
}

// ---------- centre: preview tabs ----------
async function stRecruiter(b, pane) {
  const r = await api(`/api/studio/builds/${b.id}/recruiter-view`);
  const f = r.fields;
  const row = (label, value) => h("div", { class: "st-field" + (value ? "" : " miss") }, h("span", { class: "l" }, label), value ? h("span", { class: "mono" }, value) : h("span", { class: "mute" }, "not found"));
  pane.replaceChildren(
    h("p", { class: "mute st-note" }, `This is the plain text an applicant tracking system extracts from your PDF (${r.pages} page${r.pages === 1 ? "" : "s"}), and the fields a simple parser fills from it. If something is missing here, a recruiter's search can't find it.`),
    h("div", { class: "st-fields" }, row("Name", f.name), row("Email", f.email), row("Phone", f.phone), row("LinkedIn", f.linkedin), row("GitHub", f.github)),
    h("div", { class: "st-kwtable" }, h("div", { class: "st-kw-h" }, "Detected sections"), h("div", { class: "chips" }, r.sections.length ? r.sections.map((s) => tag(s, "info")) : h("span", { class: "mute" }, "No standard headings found")),
      h("div", { class: "st-kw-h", style: "margin-top:12px" }, `Dates found · ${r.dates.length}`), h("div", { class: "chips" }, r.dates.slice(0, 12).map((d) => h("span", { class: "tag mono" }, d)))),
    r.keywords.length ? h("div", { class: "st-kwtable" }, h("div", { class: "st-kw-h" }, "Posting keywords in the parsed text"),
      h("div", { class: "st-kwgrid" }, r.keywords.map((k) => h("div", { class: k.found ? "ok" : "no" }, h("span", {}, k.display), h("span", { class: "mono" }, k.found ? `×${k.count}` : "missing"), k.required ? null : h("span", { class: "mute" }, "nice"))))) : null,
    h("div", { class: "st-kw-h", style: "margin-top:14px" }, "Extracted text", r.heatmap ? h("span", { class: "tag good" }, "keyword heatmap") : lockTag("premium")),
    h("pre", { class: "st-parsed" }, r.heatmap ? stHighlight(r.text, r.keywords) : r.text));
}

async function stEditor(b, pane) {
  if (stReadOnly()) { pane.replaceChildren(empty("Read-only", "Viewers can preview and download but not edit.")); return; }
  ST.facts = ST.facts || await api("/api/facts").catch(() => []);
  const c = b.content;
  const summary = h("textarea", { rows: 3, maxlength: 600, "aria-label": "Summary" }); summary.value = c.summary?.text || "";
  const names = Object.fromEntries((ST.facts || []).map((f) => [f.id, f.subject]));
  let skills = [...(c.skills || [])];
  const verifiedSkills = (ST.facts || []).filter((f) => f.kind === "skill" && f.status === "verified");
  const skillBox = h("div", { class: "chips st-skills" });
  const addSkill = h("select", { "aria-label": "Add a verified skill" });
  const drawSkills = () => {
    skillBox.replaceChildren(...skills.map((id, i) => h("span", { class: "tag st-chip" },
      i ? h("button", { class: "st-x", "aria-label": `Move ${names[id]} left`, onclick: () => { [skills[i - 1], skills[i]] = [skills[i], skills[i - 1]]; drawSkills(); } }, "‹") : null,
      names[id] || `#${id}`, h("button", { class: "st-x", "aria-label": `Remove ${names[id]}`, onclick: () => { skills.splice(i, 1); drawSkills(); } }, "×"))));
    addSkill.replaceChildren(h("option", { value: "" }, "+ Add a verified skill"), ...verifiedSkills.filter((f) => !skills.includes(f.id)).map((f) => h("option", { value: f.id }, f.subject)));
  };
  addSkill.onchange = () => { if (addSkill.value) { skills.push(Number(addSkill.value)); drawSkills(); } };
  drawSkills();
  const model = (c.sections || []).map((s, si) => ({ src: si, include: true, s, bullets: (s.bullets || []).map((x, bi) => ({ src: bi, text: x.text })) }));
  const secWrap = h("div", { class: "st-secs" });
  const auto = (ta) => { ta.style.height = "auto"; ta.style.height = ta.scrollHeight + 2 + "px"; };
  const drawSecs = () => secWrap.replaceChildren(...model.map((m) => {
    const head = [m.s.title, m.s.org].filter(Boolean).join(" — ") || (m.s.kind || "Section");
    const inc = h("input", { type: "checkbox", "aria-label": `Include ${head}` }); inc.checked = m.include; inc.onchange = () => { m.include = inc.checked; drawSecs(); };
    return h("div", { class: "st-sec" + (m.include ? "" : " off") },
      h("div", { class: "st-sec-h" }, h("label", { class: "row" }, inc, h("b", {}, head)), h("span", { class: "mono mute" }, m.s.dates || "")),
      m.include ? h("div", {}, m.bullets.map((x, i) => {
        const ta = h("textarea", { rows: 1, maxlength: 400, "aria-label": `Bullet ${i + 1} of ${head}` }); ta.value = x.text;
        ta.oninput = () => { x.text = ta.value; auto(ta); }; requestAnimationFrame(() => auto(ta));
        const mv = (d) => { const j = i + d; if (j < 0 || j >= m.bullets.length) return; [m.bullets[i], m.bullets[j]] = [m.bullets[j], m.bullets[i]]; drawSecs(); };
        return h("div", { class: "st-bl" }, h("span", { class: "st-dot", "aria-hidden": "true" }), ta,
          h("div", { class: "st-bl-act" }, h("button", { class: "btn sm ghost", "aria-label": "Move up", disabled: !i, onclick: () => mv(-1) }, "↑"),
            h("button", { class: "btn sm ghost", "aria-label": "Move down", disabled: i === m.bullets.length - 1, onclick: () => mv(1) }, "↓"),
            h("button", { class: "btn sm ghost bad", "aria-label": "Remove bullet", onclick: () => { m.bullets.splice(i, 1); drawSecs(); } }, "×")));
      }), m.s.fact_id ? h("button", { class: "btn sm ghost", onclick: () => { m.bullets.push({ src: null, text: "" }); drawSecs(); secWrap.querySelectorAll("textarea"); } }, icon("plus"), "Add a line") : null) : null);
  }));
  drawSecs();
  const err = h("div", { class: "warnbox", hidden: true, role: "alert" });
  const save = async () => {
    err.hidden = true;
    try {
      const r = await put(`/api/studio/builds/${b.id}`, { summary: summary.value, skills, note: "Manual edit",
        sections: model.filter((m) => m.include).map((m) => ({ src: m.src, bullets: m.bullets.filter((x) => x.text.trim()).map((x) => ({ src: x.src, text: x.text })) })) });
      ST.build = r.build; ST.last = null; ST.tab = "pdf";
      toast(`Saved as v${r.build.version} · ATS ${stNum(r.before)} → ${stNum(r.after)}`); stRefreshPlan(); ST.render();
    } catch (e) { err.textContent = e.message; err.hidden = false; err.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
  };
  pane.replaceChildren(
    h("p", { class: "mute st-note" }, "Reword, reorder or remove lines. Titles, companies and dates come from your verified facts. New numbers or skills must already be in the fact you're editing, or the save is refused."),
    field("Summary", summary),
    h("label", { class: "f" }, "Skills (order matters: put the posting's keywords first)"), skillBox, h("div", { style: "margin:6px 0 14px" }, addSkill),
    secWrap, err,
    h("div", { class: "st-savebar" }, h("button", { class: "btn", onclick: () => { ST.tab = "page"; ST.render(); } }, "Cancel"), h("button", { class: "btn pri", onclick: save }, icon("check"), "Save as new version")));
}

function stVersions(b, pane) {
  const ro = stReadOnly(), canCompare = b.plan.limits.compare;
  const vs = [...b.versions].reverse();
  const a = h("select", { "aria-label": "Compare from" }), c = h("select", { "aria-label": "Compare to" });
  b.versions.forEach((v) => { a.append(h("option", { value: v.version }, `v${v.version} · ${stNum(v.score)}`)); c.append(h("option", { value: v.version }, `v${v.version} · ${stNum(v.score)}`)); });
  a.value = b.versions.length > 1 ? b.versions[b.versions.length - 2].version : b.versions[0]?.version; c.value = b.version;
  const out = h("div");
  const compare = async () => {
    const r = await act(() => api(`/api/studio/builds/${b.id}/compare?a=${a.value}&b=${c.value}`)); if (!r) return;
    const comps = r.a.components.map((x, i) => [x, r.b.components[i]]).filter(([x, y]) => x.score != null || y.score != null);
    out.replaceChildren(h("div", { class: "st-cmp" },
      h("div", { class: "st-cmp-scores" }, h("div", {}, h("span", { class: "l" }, `v${r.a.version}`), ring(r.a.score, 56)), icon("arrowR"), h("div", {}, h("span", { class: "l" }, `v${r.b.version}`), ring(r.b.score, 56))),
      h("table", { class: "st-cmp-t" }, h("tbody", {}, comps.map(([x, y]) => { const d = (y.score ?? 0) - (x.score ?? 0);
        return h("tr", {}, h("td", {}, x.label), h("td", { class: "mono" }, stNum(x.score)), h("td", { class: "mono" }, stNum(y.score)), h("td", { class: "mono " + (d > 0 ? "up" : d < 0 ? "down" : "") }, d ? (d > 0 ? "+" : "") + stNum(d) : "·")); }))),
      h("div", { class: "st-difflines" }, r.diff.length ? r.diff.map((d) => h("div", { class: d.op === "+" ? "add" : "del" }, h("span", {}, d.op), String(d.text).replace(/^- /, ""))) : h("div", { class: "mute" }, "No text differences."))));
  };
  pane.replaceChildren(
    h("div", { class: "st-vhead" }, h("div", {}, h("div", { class: "l" }, "Score history"), h("div", { class: "st-vspark" }, spark(b.versions.map((v) => v.score || 0), { height: 40, label: "ATS score by version" }))),
      h("div", { class: "row" }, a, icon("arrowR"), c, h("button", { class: "btn sm", disabled: !canCompare || b.versions.length < 2, onclick: compare }, "Compare"), canCompare ? null : lockTag("premium"))),
    out,
    h("ol", { class: "st-vlist" }, vs.map((v) => h("li", { class: v.version === b.version ? "cur" : "" },
      h("span", { class: "st-vnum mono" }, `v${v.version}`), ring(v.score, 36),
      h("div", { class: "st-vbody" }, h("b", {}, v.note || "Version"), h("span", { class: "mute" }, `${stTpl(v.template)?.name || v.template} · ${v.created_by || "system"} · ${ago(v.created_at)}`)),
      v.version === b.version ? tag("current", "brand") : (!ro ? h("button", { class: "btn sm", onclick: async () => { const r = await act(() => post(`/api/studio/builds/${b.id}/revert/${v.version}`), `Restored v${v.version} as a new version`); if (r) { ST.build = r; ST.render(); } } }, icon("reset"), "Restore") : null)))));
}

function stCenter(b) {
  const t = stTpl(b.template), ro = stReadOnly(), lim = b.plan.limits;
  const tabs = h("div", { class: "seg st-tabs", role: "tablist", "aria-label": "Preview" }, ST_TABS.map(([id, label, key]) => h("button", { type: "button", role: "tab", class: ST.tab === id ? "on" : "", "aria-selected": String(ST.tab === id),
    title: `${label} (${key.toUpperCase()})`, onclick: () => { ST.tab = id; ST.render(); } }, label)));
  const pane = h("div", { class: "st-pane", role: "tabpanel" });
  const tplSwitch = h("select", { "aria-label": "Template", disabled: ro }, ST.templates.map((x) => h("option", { value: x.id, disabled: x.locked }, x.name + (x.locked ? ` · ${TIER_LABEL[x.tier]}` : ""))));
  tplSwitch.value = b.template;
  tplSwitch.onchange = async () => {
    const r = await act(() => put(`/api/studio/builds/${b.id}`, { template: tplSwitch.value, note: `Template: ${stTpl(tplSwitch.value).name}` }));
    if (r) { ST.build = r.build; toast(`Switched to ${stTpl(tplSwitch.value).name} · ATS ${stNum(r.before)} → ${stNum(r.after)}`); stRefreshPlan(); ST.render(); } else tplSwitch.value = b.template;
  };
  if (ST.tab === "pdf") {
    const inline = stFile(b, "pdf", "&inline=1");
    pane.append(stNarrow()
      ? h("div", { class: "st-pdf-fallback" }, h("p", { class: "mute" }, "Phone browsers often can't show a PDF inside a page. Open the real file, or read the page preview below."),
        h("a", { class: "btn pri", href: inline, target: "_blank", rel: "noopener" }, icon("out"), "Open PDF"), stPage(b.layout, t, "rp-fit"))
      : h("div", { class: "st-pdfwrap" }, h("iframe", { class: "st-pdf", src: inline + "#toolbar=0&navpanes=0&view=FitH", title: `PDF preview: ${b.filename}.pdf`, loading: "lazy" })));
  } else if (ST.tab === "page") {
    pane.append(h("p", { class: "mute st-note" }, "A quick HTML replica of the layout. The PDF tab shows the exact file you download."), h("div", { class: "rp-stage" }, stPage(b.layout, t)));
  } else if (ST.tab === "recruiter") {
    pane.append(skeleton()); stRecruiter(b, pane).catch((e) => pane.replaceChildren(empty("Couldn't parse the PDF", e.message)));
  } else if (ST.tab === "edit") {
    pane.append(skeleton()); stEditor(b, pane).catch((e) => pane.replaceChildren(empty("Couldn't open the editor", e.message)));
  } else stVersions(b, pane);
  const dl = (fmt, label) => h("button", { class: "btn sm", onclick: () => download(stFile(b, fmt), `${b.filename}.${fmt}`) }, label);
  return [h("div", { class: "card st-doc" },
    h("div", { class: "st-doc-h" },
      h("div", { class: "st-doc-title" }, monogram(b.company || b.title, 34), h("div", {}, h("h2", {}, b.title || "General resume"), h("div", { class: "mute" }, [b.company, b.job?.location].filter(Boolean).join(" · ") || "Not tied to a job"),
        h("div", { class: "mono mute st-fn" }, `${b.filename}.pdf`))),
      h("div", { class: "row st-doc-act" }, tplSwitch, dl("pdf", "PDF"), dl("docx", "Word"), dl("txt", "TXT"),
        h("button", { class: "btn sm", onclick: () => download(`/api/studio/builds/${b.id}/bundle.zip`, `${b.filename}.zip`), title: "PDF, Word, text and the ATS-parsed text in one zip" }, icon("download"), "All"),
        b.job_id ? h("button", { class: "btn sm", disabled: ro, onclick: () => lim.cover ? download(`/api/studio/builds/${b.id}/cover.pdf`, `${b.filename}_Cover_Letter.pdf`) : toast("A matching cover letter PDF needs the Premium plan.", true) }, "Cover letter", lim.cover ? null : lockTag("premium")) : null)),
    tabs, pane)];
}

// ---------- views ----------
async function stStudio() {
  const lim = ST.plan.limits, ro = stReadOnly();
  const pre = state.studioJob || null; state.studioJob = null;
  const jobQ = h("input", { type: "search", placeholder: "Filter by title or company", "aria-label": "Filter jobs" });
  const jobSel = h("select", { "aria-label": "Target job" });
  const loadJobs = async () => {
    const rows = await api(`/api/studio/jobs?q=${encodeURIComponent(jobQ.value)}`).catch(() => []);
    const keep = jobSel.value;
    jobSel.replaceChildren(h("option", { value: "" }, "General resume (no specific job)"), ...rows.map((j) => h("option", { value: j.id }, `${j.title} — ${j.company}${j.score != null ? ` · fit ${Math.round(j.score)}` : ""}`)));
    if (pre && !rows.some((j) => j.id === pre.id)) jobSel.append(h("option", { value: pre.id }, `${pre.title} — ${pre.company}`));
    jobSel.value = keep || (pre ? String(pre.id) : rows[0] ? String(rows[0].id) : "");
  };
  let qt; jobQ.oninput = () => { clearTimeout(qt); qt = setTimeout(loadJobs, 250); };
  const tplSel = h("select", { "aria-label": "Template" }, ST.templates.map((x) => h("option", { value: x.id, disabled: x.locked }, x.name + (x.locked ? ` · ${TIER_LABEL[x.tier]}` : ""))));
  tplSel.value = ST.build?.template || "jake";
  let polishOn = false;
  const polish = lim.ai_polish ? toggle(false, (v) => { polishOn = v; }) : null;
  const buildBtn = h("button", { class: "btn pri lg st-build", disabled: ro }, icon("spark"), "Build tailored resume");
  buildBtn.onclick = async () => {
    buildBtn.disabled = true; buildBtn.replaceChildren(spinner(), "Building and checking…");
    const r = await act(() => post("/api/studio/build", { job_id: jobSel.value || null, template: tplSel.value, ai_polish: polishOn }));
    buildBtn.disabled = false; buildBtn.replaceChildren(icon("spark"), "Build tailored resume");
    if (r) { ST.build = r; ST.last = null; ST.sel.clear(); ST.tab = stNarrow() ? "page" : "pdf"; toast(`Built v1 · ATS ${stNum(r.score)}${r.polish?.changed ? ` · AI polished ${r.polish.changed} line(s)` : ""}`); stRefreshPlan(); ST.render(); drawRecent(); }
  };
  const bulkBtn = h("button", { class: "btn", disabled: ro, onclick: async () => {
    if (!lim.bulk) { toast("Bulk build needs the Pro plan.", true); return; }
    const v = await modal(`Build for your top unbuilt matches (up to ${lim.bulk})`, [{ label: "How many", type: "number", value: String(Math.min(5, lim.bulk)) }], "Build");
    if (!v) return;
    const r = await act(() => post("/api/studio/bulk", { template: tplSel.value, count: Number(v[0]) || 1 }));
    if (r) { toast(`Built ${r.built.length} resume${r.built.length === 1 ? "" : "s"}${r.stopped ? ` · stopped: ${r.stopped}` : ""}`); stRefreshPlan(); drawRecent(); }
  } }, icon("layers"), "Bulk build", lim.bulk ? null : lockTag("pro"));
  const recent = h("div", { class: "st-recent" });
  const drawRecent = async () => {
    const rows = await api("/api/studio/builds").catch(() => []);
    recent.replaceChildren(...(rows.length ? rows.slice(0, 8).map((r) => h("button", { class: "st-ritem" + (ST.build?.id === r.id ? " on" : ""), onclick: async () => { const d = await act(() => api(`/api/studio/builds/${r.id}`)); if (d) { ST.build = d; ST.last = null; ST.sel.clear(); ST.render(); drawRecent(); } } },
      ring(r.score, 30), h("span", {}, h("b", {}, r.title || "General resume"), h("small", { class: "mute" }, `${r.company || "—"} · v${r.version} · ${ago(r.updated_at)}`)))) : [h("p", { class: "mute" }, "Your builds appear here.")]));
  };
  const left = h("aside", { class: "st-left" },
    h("div", { class: "card" },
      h("h3", {}, icon("target"), "Target"), jobQ, jobSel,
      h("label", { class: "f" }, "Template"), tplSel,
      h("div", { class: "row sp st-polish" }, h("span", {}, "AI polish", h("small", { class: "mute" }, "Tightens wording; facts and numbers kept")), polish || lockTag("pro")),
      buildBtn, bulkBtn,
      h("p", { class: "mute st-note" }, "Uses only verified facts. Nothing is sent to employers from here.")),
    h("div", { class: "card" }, h("div", { class: "card-h" }, h("h3", {}, icon("resumes"), "Recent"), h("button", { class: "btn sm ghost", onclick: () => stShow("all") }, "All")), recent));
  const center = h("div", { class: "st-center" }), rail = h("aside", { class: "st-rail" });
  ST.render = () => {
    if (!ST.build) {
      center.replaceChildren(h("div", { class: "card st-empty" }, h("div", { class: "st-empty-art" }, stPage(ST_SAMPLE, stTpl("jake"), "rp-thumb")),
        h("h2", {}, "Build your first tailored resume"), h("p", { class: "mute" }, "Pick a job on the left and a template. The studio picks your most relevant verified facts, orders skills by the posting's keywords, scores it like an ATS, and shows you the exact PDF."),
        h("div", { class: "row", style: "justify-content:center" }, h("button", { class: "btn pri", disabled: ro, onclick: () => buildBtn.click() }, icon("spark"), "Build now"), h("button", { class: "btn", onclick: () => go("profile") }, "Check my facts"))));
      rail.replaceChildren(h("div", { class: "card" }, h("h3", {}, icon("shield"), "How scoring works"),
        h("ul", { class: "st-how" }, h("li", {}, h("b", {}, "Keywords 36%"), " required and nice-to-have terms found in the text parsed back out of your PDF"),
          h("li", {}, h("b", {}, "Skills 13% · Title 13% · Sections 13% · Depth 10%")), h("li", {}, h("b", {}, "Dates 5% · Parse integrity 10%"), " PDF and Word round-trip"),
          h("li", {}, "It's an honest approximation. A gap is reported, never filled with an invented skill."))));
      return;
    }
    center.replaceChildren(...stCenter(ST.build));
    rail.replaceChildren(...stRail(ST.build).filter(Boolean));
  };
  await loadJobs();
  if (!ST.build && !pre) { const rows = await api("/api/studio/builds").catch(() => []); if (rows[0]) ST.build = await api(`/api/studio/builds/${rows[0].id}`).catch(() => null); }
  if (ST.build) ST.build = await api(`/api/studio/builds/${ST.build.id}`).catch(() => null);
  ST.render(); drawRecent();
  if (pre) { ST.build = null; ST.render(); requestAnimationFrame(() => buildBtn.focus()); toast(`Ready to tailor for ${pre.title} at ${pre.company}. Press Build.`); }
  return h("div", { class: "st-grid" }, left, center, rail);
}

async function stAll() {
  const q = h("input", { type: "search", placeholder: "Search role or company", "aria-label": "Search resumes" });
  const list = h("div");
  const ro = stReadOnly();
  const load = async () => {
    const rows = await api(`/api/studio/builds?q=${encodeURIComponent(q.value)}`);
    const open = async (r, tab = "pdf") => { const d = await act(() => api(`/api/studio/builds/${r.id}`)); if (d) { ST.build = d; ST.tab = tab; ST.last = null; stShow("studio"); } };
    list.replaceChildren(rows.length ? h("div", { class: "st-all" }, rows.map((r) => h("div", { class: "st-arow" },
      ring(r.score, 42),
      h("button", { class: "st-arow-main", onclick: () => open(r) }, h("b", {}, r.title || "General resume"), h("span", { class: "mute" }, `${r.company || "—"} · ${stTpl(r.template)?.name || r.template} · v${r.version} · ${ago(r.updated_at)}`)),
      h("div", { class: "st-arow-spark" }, spark(r.history, { height: 26, label: "Score by version" })),
      h("div", { class: "row st-arow-act" },
        h("button", { class: "btn sm", onclick: () => open(r, "pdf") }, icon("eye"), "Preview"),
        h("button", { class: "btn sm", onclick: () => download(`/api/studio/builds/${r.id}/file/pdf`, `${r.company || "resume"}.pdf`) }, "PDF"),
        h("button", { class: "btn sm", onclick: () => download(`/api/studio/builds/${r.id}/file/docx`, `${r.company || "resume"}.docx`) }, "Word"),
        ro ? null : h("button", { class: "btn sm ghost", title: "Copy into a new build", onclick: async () => { const d = await act(() => post(`/api/studio/builds/${r.id}/duplicate`, {}), "Duplicated"); if (d) load(); } }, "Duplicate"),
        ro ? null : h("button", { class: "btn sm ghost bad", onclick: async () => { if (await confirmBox(`Delete the resume for ${r.title || "this job"}? Its files are removed from the studio list.`, "Delete", true) && await act(() => del(`/api/studio/builds/${r.id}`), "Deleted")) { if (ST.build?.id === r.id) ST.build = null; load(); } } }, "Delete"))))) :
      empty("No studio resumes yet", "Build one in the Studio tab.", h("button", { class: "btn pri", onclick: () => stShow("studio") }, "Open Studio")));
  };
  let t; q.oninput = () => { clearTimeout(t); t = setTimeout(load, 250); };
  await load();
  return h("div", { class: "card" }, h("div", { class: "card-h" }, h("h3", {}, icon("resumes"), "All resumes"), q), list);
}

async function stTemplates() {
  const ro = stReadOnly();
  return h("div", { class: "st-tgrid" }, ST.templates.map((t) => h("div", { class: "card st-tcard" + (t.locked ? " locked" : "") },
    h("div", { class: "st-thumb" }, stPage(ST.build?.layout || ST_SAMPLE, t, "rp-thumb")),
    h("div", { class: "row sp" }, h("b", {}, t.name), t.locked ? lockTag(t.tier) : tag(TIER_LABEL[t.tier], t.tier === "free" ? "" : "brand")),
    h("p", { class: "mute" }, t.description), h("p", { class: "st-insp" }, t.inspiration),
    h("div", { class: "chips" }, tag("single column", "good"), tag("text-based PDF", "good"), tag(t.font === "Times" ? "serif" : "sans")),
    h("div", { class: "row st-tact" },
      h("a", { class: "btn sm", href: `/api/studio/templates/${t.id}/sample.pdf?inline=1`, target: "_blank", rel: "noopener" }, icon("eye"), "Sample PDF"),
      ST.build && !t.locked && !ro ? h("button", { class: "btn sm pri", disabled: ST.build.template === t.id, onclick: async () => {
        const r = await act(() => put(`/api/studio/builds/${ST.build.id}`, { template: t.id, note: `Template: ${t.name}` }));
        if (r) { ST.build = r.build; ST.tab = "pdf"; toast(`Applied ${t.name} · ATS ${stNum(r.before)} → ${stNum(r.after)}`); stRefreshPlan(); stShow("studio"); }
      } }, ST.build.template === t.id ? "In use" : "Use for current resume") : null))));
}

async function stScore() {
  const jobs = await api("/api/studio/jobs").catch(() => []);
  const job = h("select", { "aria-label": "Job to score against" }, h("option", { value: "" }, "No job (structure checks only)"), jobs.map((j) => h("option", { value: j.id }, `${j.title} — ${j.company}`)));
  if (jobs[0]) job.value = jobs[0].id;
  const text = h("textarea", { rows: 14, placeholder: "Paste the full text of any resume (yours or an older version). It is scored only; nothing is saved." });
  const out = h("div");
  const run = async () => {
    const r = await act(() => post("/api/studio/score-text", { job_id: job.value || null, text: text.value })); if (!r) return;
    const f = r.fields;
    out.replaceChildren(h("div", { class: "card" }, h("div", { class: "st-score-top" }, ring(r.score, 84), h("div", {}, h("div", { class: "l" }, "ATS match ≈"), tag(r.band || "–", { excellent: "good", good: "good", fair: "warn", weak: "bad" }[r.band] || ""))),
      h("div", { class: "st-comps" }, r.components.filter((c) => c.score != null).map((c) => h("div", { class: "st-comp" }, h("div", { class: "row sp" }, h("span", {}, c.label), h("span", { class: "mono" }, stNum(c.score))),
        h("div", { class: "bar " + (c.score >= 85 ? "good" : c.score >= 60 ? "warn" : "bad") }, h("i", { style: `width:${Math.max(2, c.score)}%` }))))),
      h("div", { class: "st-fields", style: "margin-top:14px" }, [["Name", f.name], ["Email", f.email], ["Phone", f.phone], ["LinkedIn", f.linkedin], ["GitHub", f.github]].map(([l, v]) => h("div", { class: "st-field" + (v ? "" : " miss") }, h("span", { class: "l" }, l), v ? h("span", { class: "mono" }, v) : h("span", { class: "mute" }, "not found")))),
      r.missing.length ? h("div", { style: "margin-top:14px" }, h("div", { class: "st-kw-h" }, "Missing keywords"), h("div", { class: "chips" }, r.missing.map((m) => tag(m.display, m.required ? "bad" : "warn")))) : null));
  };
  return h("div", { class: "grid g2 st-scoregrid" }, h("div", { class: "card" }, h("h3", {}, icon("search"), "Score any resume"), field("Job", job), h("div", { style: "margin-top:10px" }, text),
    h("button", { class: "btn pri", style: "margin-top:10px", onclick: run }, "Score it")), out);
}

const ST_VIEWS = { studio: ["Studio", stStudio], all: ["All resumes", stAll], templates: ["Templates", stTemplates], score: ["Score any resume", stScore] };
let stShow = () => {};

PAGES.studio = async () => {
  const [plan, templates] = await Promise.all([api("/api/studio/plan"), api("/api/studio/templates")]);
  ST.plan = plan; ST.templates = templates;
  if (state.studioJob) ST.view = "studio";
  const body = h("div", { class: "st-body" });
  const seg = h("div", { class: "seg", role: "tablist", "aria-label": "Resume Studio views" }, Object.entries(ST_VIEWS).map(([id, [label]]) =>
    h("button", { type: "button", role: "tab", "data-v": id, onclick: () => stShow(id) }, label)));
  stShow = async (id) => {
    ST.view = id;
    seg.querySelectorAll("button").forEach((b) => { const on = b.dataset.v === id; b.classList.toggle("on", on); b.setAttribute("aria-selected", String(on)); });
    body.replaceChildren(skeleton());
    try { const v = await ST_VIEWS[id][1](); if (ST.view === id) body.replaceChildren(v); } catch (e) { body.replaceChildren(empty("Something went wrong", e.message)); }
  };
  const root = h("div", { class: "st" },
    pageHead("Resume Studio", "Tailor a resume to a job from your verified facts, check it like an applicant tracking system, and preview the exact PDF a recruiter's system reads.",
      stPlanPill(), state.user.role === "admin" ? h("button", { class: "btn", onclick: stPlansModal }, icon("users"), "Plans") : null),
    h("div", { class: "st-bar" }, seg, h("span", { class: "mute st-keys" }, h("span", { class: "kbd" }, "P"), " PDF ", h("span", { class: "kbd" }, "R"), " recruiter ", h("span", { class: "kbd" }, "E"), " edit ", h("span", { class: "kbd" }, "A"), " apply")),
    body);
  await stShow(ST.view);
  return root;
};

if (!window.__studioKeys) {
  window.__studioKeys = true;
  let prev = "", prevAt = 0;
  document.addEventListener("keydown", (e) => {
    const k = (e.key || "").toLowerCase(), after = prev === "g" && Date.now() - prevAt < 900;
    prev = k; prevAt = Date.now();
    if (state.page !== "studio" || ST.view !== "studio" || !ST.build || after) return;
    if (e.metaKey || e.ctrlKey || e.altKey || e.target.closest?.("input,textarea,select,[contenteditable]") || document.querySelector(".ov")) return;
    const tab = ST_TABS.find(([, , key]) => key === k);
    if (tab) { e.preventDefault(); ST.tab = tab[0]; ST.render(); }
    else if (k === "a" && ST.sel.size && !stReadOnly()) { e.preventDefault(); stApply([...ST.sel]); }
  });
}
