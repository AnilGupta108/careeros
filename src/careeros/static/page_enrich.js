// Enrich & research tab, mounted by the Outreach page via window.renderEnrichTab(slot).
const STATUS_KIND = { confirmed: "good", mx_ok: "good", pattern: "warn", invalid: "bad", none: "" };
const STEP_KIND = { found: "good", guess: "warn", miss: "", skipped: "", error: "bad" };

window.renderEnrichTab = (slot) => {
  const name = h("input", { placeholder: "Person's full name" });
  const domain = h("input", { placeholder: "Company domain, e.g. acme.com" });
  const emailOut = h("div");
  const check = h("input", { placeholder: "Email to verify (syntax + MX)" });

  const steps = (list) => h("div", { class: "tl" }, list.map((s) => h("div", {}, h("b", {}, s.provider), " ", tag(s.outcome, STEP_KIND[s.outcome]), h("span", { class: "mute" }, " ", s.detail || ""))));
  const find = async (btn) => {
    btn.disabled = true; emailOut.replaceChildren(h("span", { class: "mute" }, "Running waterfall…"));
    const r = await act(() => post("/api/enrich/find-email", { name: name.value, domain: domain.value }));
    btn.disabled = false;
    if (!r) return emailOut.replaceChildren();
    emailOut.replaceChildren(
      r.email ? h("div", { class: "sugg" }, h("b", {}, r.email), h("div", {}, tag(r.status, STATUS_KIND[r.status]), " ", h("span", { class: "mute" }, "via ", r.source)),
        r.status === "pattern" ? h("div", { class: "mute" }, "A guess from common patterns — not confirmed. Verify before sending.") : null,
        h("button", { class: "btn sm", onclick: () => copy(r.email) }, "Copy")) : empty("No email found", "No public source or pattern produced a candidate."),
      r.candidates?.length > 1 ? h("div", { class: "mute" }, "Other candidates: ", r.candidates.slice(1, 6).map((c) => `${c.email} (${c.status})`).join(", ")) : null,
      steps(r.steps || []));
  };
  const verify = async () => {
    const r = await act(() => post("/api/enrich/email-check", { email: check.value }));
    if (r) emailOut.replaceChildren(h("div", { class: "sugg" }, h("b", {}, r.email), h("div", {}, tag(r.status, STATUS_KIND[r.status]), r.role ? tag("role address", "warn") : null, r.disposable ? tag("disposable", "bad") : null),
      h("div", { class: "mute" }, r.reason || (r.mx?.length ? `MX: ${r.mx.slice(0, 3).join(", ")}` : ""))));
  };

  const subject = h("input", { placeholder: "Company or person, e.g. acme.com" });
  const question = h("textarea", { rows: 2, placeholder: "e.g. Who leads data engineering hiring? What does the company build?" });
  const urls = h("input", { placeholder: "Optional extra public URLs (space separated, https only)" });
  const resOut = h("div"), history = h("div");
  const renderRun = (r) => {
    const res = r.result || {};
    return h("div", { class: "sugg" }, h("b", {}, r.subject), h("div", { class: "mute" }, r.question), h("div", { class: "msg-body" }, res.answer || "(no answer)"),
      (res.findings || []).map((f) => h("div", { class: "act-row" }, h("div", {}, f.claim, h("div", { class: "mute", style: "font-size:12px" }, "“", f.quote, "” — ", extLink(f.source_url, f.source_url) || f.source_url))),),
      res.dropped ? h("div", { class: "mute", style: "font-size:12px" }, `${res.dropped} unverified claim(s) were dropped because their quote wasn't on the page.`) : null,
      res.injection_flags?.length ? warnList(["A fetched page contained instruction-like text; it was ignored."]) : null,
      h("div", { class: "mute", style: "font-size:12px" }, `${res.pages_read ?? 0} page(s) read · ${r.model || ""}`, copyBtn(res.answer)));
  };
  const copyBtn = (t) => t ? h("button", { class: "btn sm ghost", onclick: () => copy(t) }, "Copy answer") : null;
  const run = async (btn) => {
    btn.disabled = true; resOut.replaceChildren(h("span", { class: "mute" }, "Reading public pages…"));
    const r = await act(() => post("/api/research", { subject: subject.value, question: question.value, urls: urls.value.split(/\s+/).filter(Boolean) }));
    btn.disabled = false;
    resOut.replaceChildren(r ? renderRun(r) : "");
    loadHistory();
  };
  const loadHistory = () => api("/api/research").then((d) => history.replaceChildren(d.runs.length ? h("div", {}, h("h3", {}, "Recent research"),
    table([{ label: "Subject", key: "subject" }, { label: "Question", key: "question" }, { label: "When", render: (r) => ago(r.created_at) }], d.runs.slice(0, 10),
      async (r) => resOut.replaceChildren(renderRun(await api(`/api/research/${r.id}`))))) : "")).catch(() => {});
  loadHistory();

  slot.replaceChildren(h("div", { class: "grid g2", style: "align-items:start" },
    h("div", { class: "card" }, h("h3", { style: "margin:0 0 6px" }, "Email finder & verifier"),
      h("p", { class: "mute" }, "Waterfall: your data → the company's public pages → common patterns → Apollo (if you added a key). Guessed addresses are never marked confirmed. No scraping of login-walled sites."),
      field("Name", name), field("Company domain", domain), h("button", { class: "btn pri", style: "margin-top:8px", onclick: (e) => find(e.currentTarget) }, "Find email"),
      h("div", { class: "row", style: "margin-top:12px" }, check, h("button", { class: "btn", onclick: verify }, "Verify")), emailOut),
    h("div", { class: "card ai-card" }, h("h3", { style: "margin:0 0 6px" }, icon("spark"), " AI research agent"),
      h("p", { class: "mute" }, "Reads the company's public pages and answers with quotes. Claims without a verbatim quote are dropped."),
      field("Subject", subject), field("Question", question), field("Extra URLs", urls),
      h("button", { class: "btn pri", style: "margin-top:8px", onclick: (e) => run(e.currentTarget) }, icon("spark"), "Research"), resOut, history)));
};
