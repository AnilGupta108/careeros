"use strict";
// Outreach: contact book, sequences, approval queue and AI SDR. Nothing is sent without an explicit confirmation.
// All server text (names, drafts, replies) is rendered as plain text nodes.
PAGES.outreach = async () => {
  const ui = state.outreachUi = state.outreachUi || { tab: "queue", provider: null, status: "awaiting_approval", q: "", cstatus: "", view: "list" };
  const mailStatus = await api("/api/mail/status").catch(() => []);
  const providers = mailStatus.filter((p) => p.connected && p.can_write);
  if (!providers.some((p) => p.provider === ui.provider)) ui.provider = providers[0]?.provider || null;
  const MAIL = { gmail: "Gmail", microsoft: "Outlook" };
  const STATUS_KIND = { awaiting_approval: "warn", draft: "", sent: "info", replied: "good", bounced: "bad", stopped: "", new: "", contacted: "info", drafting: "warn", do_not_contact: "bad" };
  const root = h("div");
  const body = h("div");
  const badge = h("span");

  // Explain exactly why sending is unavailable and jump straight to the Email setup.
  const noMail = () => {
    if (ui.provider) return null;
    const readOnly = mailStatus.filter((p) => p.connected && !p.can_write);
    const why = readOnly.length
      ? `${readOnly.map((p) => MAIL[p.provider] || p.provider).join(" and ")} is connected read-only (IMAP or a read scope), so CareerOS can read replies but cannot send. Reconnect with send access.`
      : "No mailbox is connected. You can still build contacts and draft messages; sending needs Gmail or Outlook connected with send access.";
    return h("div", { class: "callout warn", role: "status" }, icon("alert"),
      h("div", { class: "callout-x" }, h("b", {}, readOnly.length ? "Mailbox can't send" : "Mailbox not connected"), h("span", { class: "mute" }, why)),
      h("button", { class: "btn pri sm", type: "button", onclick: () => go("mail") }, "Set up email", icon("arrowR")));
  };

  // Preview exactly what will be sent; the user confirms the real recipient, subject and body.
  const previewSend = (o, subject, text, s) => new Promise((resolve) => {
    let close;
    const done = (v) => { close(); resolve(v); };
    const left = Math.max(0, s.daily_cap - s.sent_24h);
    const box = h("div", { class: "modal wide", role: "dialog", "aria-modal": "true", "aria-label": "Preview email" },
      h("h3", {}, "Preview before sending"),
      h("dl", { class: "mail-preview" },
        h("dt", {}, "To"), h("dd", {}, `${o.contact_name || ""} <${o.contact_email}>`),
        h("dt", {}, "From"), h("dd", {}, MAIL[o.provider] || o.provider || "–"),
        h("dt", {}, "Subject"), h("dd", {}, subject)),
      h("pre", { class: "rt mail-preview-body" }, text),
      h("p", { class: "mute small num" }, `Daily cap: ${s.sent_24h}/${s.daily_cap} sent in the last 24h · ${left} left. Opt-outs and suppressed domains are blocked automatically.`),
      h("div", { class: "row", style: "justify-content:flex-end;margin-top:12px" },
        h("button", { class: "btn", onclick: () => done(false) }, "Cancel"),
        h("button", { class: "btn pri", disabled: left <= 0, onclick: () => done(true) }, icon("send"), "Send this email")));
    close = overlay(box, "c");
  });

  // ---------- Queue ----------
  async function queueTab() {
    const box = h("div", {}, skeleton());
    const r = await api("/api/outreach?limit=200" + (ui.status ? "&status=" + ui.status : ""));
    const s = r.stats;
    const capInput = h("input", { type: "number", min: 0, max: 500, value: s.daily_cap, style: "width:80px" });
    const filters = ["awaiting_approval", "sent", "replied", "bounced", "stopped", ""].map((st) =>
      h("button", { class: ui.status === st ? "on" : "", onclick: () => { ui.status = st; draw(); } }, st ? st.replace("_", " ") : "all"));
    const check = h("button", { class: "btn", onclick: async (e) => {
      e.currentTarget.disabled = true;
      const out = await act(() => post("/api/outreach/check-replies", { provider: ui.provider }));
      e.currentTarget.disabled = false;
      if (out) { toast(`Replies: ${out.replied.length} · bounces: ${out.bounced.length} · follow-ups drafted: ${out.drafted.length}` + (out.errors.length ? " · " + out.errors[0] : ""), out.errors.length > 0); draw(); }
    } }, "Check replies & follow-ups");
    const card = (o) => {
      const subject = h("input", { value: o.subject, disabled: !["awaiting_approval", "draft"].includes(o.status) });
      const text = h("textarea", { rows: 9, disabled: !["awaiting_approval", "draft"].includes(o.status) }); text.value = o.body;
      const unsendable = o.do_not_contact ? "do-not-contact" : !o.contact_email ? "no email yet" : null;
      const save = async () => { const x = await act(() => patch(`/api/outreach/${o.id}`, { subject: subject.value, body: text.value }), "Saved"); if (x) o.warnings = x.warnings; return x; };
      const send = async () => {
        if (!canWrite()) return;
        if (!(await save())) return;
        const pattern = o.email_status === "pattern";
        if (s.sent_24h >= s.daily_cap) return toast(`Daily cap reached (${s.sent_24h}/${s.daily_cap}). Try again later or raise the cap.`, true);
        if (!(await previewSend(o, subject.value, text.value, s))) return;
        let accept = false;
        if (pattern) { accept = await confirmBox("This address is only a guessed pattern and is unverified. Send anyway?", "Send to unverified address", true); if (!accept) return; }
        const out = await act(() => post(`/api/outreach/${o.id}/send`, { confirm: true, accept_unverified: accept }), "Email sent");
        if (out) draw();
      };
      const live = ["awaiting_approval", "draft"].includes(o.status);
      return h("div", { class: "card", style: "margin-bottom:12px" },
        h("div", { class: "row sp" },
          h("div", {}, h("b", {}, o.contact_name || o.contact_email || "(contact)"), " ", h("span", { class: "mute" }, [o.contact_title, o.company].filter(Boolean).join(" · ")),
            h("div", { class: "mute", style: "font-size:12px" }, `${o.sequence_name || "sequence"} · step ${o.step_index + 1}` + (o.job_title ? ` · ${o.job_title}` : "") + (o.contact_email ? ` · ${o.contact_email}` : ""))),
          h("div", { class: "row" }, tag(o.status.replace("_", " "), STATUS_KIND[o.status] || ""), o.email_status === "pattern" ? tag("unverified address", "warn") : null,
            o.status === "sent" && o.due_at ? tag("follow-up " + (new Date(o.due_at) <= new Date() ? "due" : "on " + o.due_at.slice(0, 10)), new Date(o.due_at) <= new Date() ? "warn" : "") : null)),
        warnList(o.warnings),
        live ? [field("Subject", subject), field("Message (plain text)", text), counter(text, 2000)] : h("div", { class: "msg-body" }, h("b", {}, o.subject), "\n\n", o.body),
        canWrite() ? h("div", { class: "row", style: "margin-top:10px;flex-wrap:wrap" },
          live ? [h("button", { class: "btn", onclick: save }, "Save edits"),
            h("button", { class: "btn pri", disabled: !!unsendable, title: unsendable || "", onclick: send }, "Review & send…"),
            h("button", { class: "btn ghost bad", onclick: async () => { if (await act(() => post(`/api/outreach/${o.id}/stop`), "Stopped")) draw(); } }, "Stop")] : null,
          o.status === "sent" ? h("button", { class: "btn ghost bad", onclick: async () => { if (await act(() => post(`/api/outreach/${o.id}/stop`), "Sequence stopped")) draw(); } }, "Stop sequence") : null,
          o.status === "replied" && typeof composeDrawer === "function" ? h("button", { class: "btn", onclick: async (e) => {
            e.currentTarget.disabled = true;
            const d = await act(() => post(`/api/outreach/${o.id}/reply-draft`));
            e.currentTarget.disabled = false;
            if (!d) return;
            if (!d.body) return toast(d.note || "No reply drafted");
            composeDrawer(o.provider, { to: d.to, subject: d.subject, body: d.body, reply_to_id: d.reply_to_id, warnings: d.warnings, ai_assisted: true }, draw);
          } }, icon("spark"), "Draft reply") : null) : null);
    };
    box.replaceChildren(
      h("div", { class: "grid g4", style: "margin-bottom:14px" },
        h("div", { class: "card" }, h("b", {}, s.awaiting_approval), h("div", { class: "mute" }, "awaiting approval")),
        h("div", { class: "card" }, h("b", {}, s.followups_due), h("div", { class: "mute" }, "follow-ups due")),
        h("div", { class: "card" }, h("b", { class: "num" }, `${s.sent_24h}/${s.daily_cap}`), h("div", { class: "mute" }, "sent in last 24h / daily cap"),
          h("div", { class: "meter " + (s.sent_24h >= s.daily_cap ? "bad" : s.sent_24h >= s.daily_cap * 0.8 ? "warn" : "good") }, h("i", { style: `width:${s.daily_cap ? Math.min(100, (s.sent_24h / s.daily_cap) * 100) : 100}%` }))),
        h("div", { class: "card" }, h("b", {}, `${s.replied} / ${s.bounced}`), h("div", { class: "mute" }, "replied / bounced"))),
      h("div", { class: "row sp", style: "margin-bottom:12px;flex-wrap:wrap" }, h("div", { class: "seg" }, filters),
        h("div", { class: "row" }, canWrite() ? [h("span", { class: "mute" }, "Daily cap"), capInput,
          h("button", { class: "btn sm", onclick: async () => { if (await act(() => put("/api/outreach/settings", { daily_cap: Number(capInput.value) }), "Cap saved")) draw(); } }, "Save"), check] : null)),
      r.items.length ? r.items.map(card) : empty("Nothing here", "Start a sequence from the Contacts tab or run the AI SDR on a job.",
        h("div", { class: "row" }, h("button", { class: "btn pri", onclick: () => { ui.tab = "contacts"; draw(); } }, "Open contacts"), h("button", { class: "btn", onclick: () => { ui.tab = "sdr"; draw(); } }, "Run AI SDR"))),
      await suppressionCard(s));
    badge.replaceChildren(s.followups_due ? tag(`${s.followups_due} follow-up${s.followups_due > 1 ? "s" : ""} due`, "warn") : "");
    return box;
  }

  // ---------- Contacts ----------
  async function contactsTab() {
    const box = h("div", {}, skeleton());
    const [list, seqs, sugg] = await Promise.all([
      api(`/api/contacts?limit=200&q=${encodeURIComponent(ui.q)}&status=${ui.cstatus}`), api("/api/sequences"), api("/api/contacts/suggestions")]);
    const search = h("input", { value: ui.q, placeholder: "Search name, email, company, title…", onkeydown: (e) => { if (e.key === "Enter") { ui.q = search.value; draw(); } } });
    const statusSel = h("select", { onchange: () => { ui.cstatus = statusSel.value; draw(); } }, ["", "new", "drafting", "contacted", "replied", "bounced", "do_not_contact"].map((v) => h("option", { value: v, selected: v === ui.cstatus }, v || "any status")));
    const addContact = async (init = {}) => {
      const v = await modal("Add contact", [{ label: "Name", value: init.name || "" }, { label: "Email (optional)", value: init.email || "" }, { label: "Title", value: init.title || "" }, { label: "Company", value: init.company || "" }, { label: "LinkedIn URL (https://…)", value: "" }], "Add");
      if (!v) return;
      if (await act(() => post("/api/contacts", { name: v[0], email: v[1], title: v[2], company: v[3], linkedin_url: v[4], job_id: init.job_id || null, source: init.source || "manual" }), "Contact added")) draw();
    };
    const importCsv = async () => {
      const v = await modal("Import contacts from CSV", [{ type: "textarea", label: "Paste CSV text (header row: name, email, title, company, …)", placeholder: "name,email,title,company" }], "Import");
      if (!v) return;
      const r2 = await act(() => post("/api/contacts/import", { csv: v[0] }));
      if (r2) { toast(`Imported ${r2.created}, duplicates skipped ${r2.skipped_duplicates}` + (r2.errors.length ? ` · ${r2.errors[0]}` : ""), r2.errors.length > 0); draw(); }
    };
    const start = async (c) => {
      if (!ui.provider) return toast("Connect a mailbox with full access first", true);
      const active = seqs.sequences.filter((s) => s.active);
      const v = await modal(`Draft outreach to ${c.name || c.email}`, [{ type: "select", label: "Sequence", options: active.map((s) => s.name) }, { label: "Job ID (optional)", value: c.job_id || "" }, { type: "textarea", label: "Research notes (optional — only facts you trust)" }], "Draft");
      if (!v) return;
      const seq = active.find((s) => s.name === v[0]);
      const out = await act(() => post("/api/outreach/start", { contact_id: c.id, sequence_id: seq.id, job_id: v[1] ? Number(v[1]) : null, provider: ui.provider, research: v[2] }), "Draft ready for your review");
      if (out) { ui.tab = "queue"; ui.status = "awaiting_approval"; draw(); }
    };
    const row = (c) => h("tr", {},
      h("td", {}, h("b", {}, c.name || "(no name)"), h("div", { class: "mute", style: "font-size:12px" }, c.title)),
      h("td", {}, c.company), h("td", {}, c.email || "–", " ", c.email ? tag(c.email_status, ["mx_ok", "confirmed", "user"].includes(c.email_status) ? "good" : c.email_status === "pattern" ? "warn" : "") : null),
      h("td", {}, tag(c.status.replace("_", " "), STATUS_KIND[c.status] || "")),
      h("td", {}, canWrite() ? h("div", { class: "row" },
        h("button", { class: "btn sm pri", disabled: c.do_not_contact === 1, onclick: () => start(c) }, "Draft outreach"),
        h("button", { class: "btn sm ghost", onclick: async () => { if (await act(() => patch(`/api/contacts/${c.id}`, { do_not_contact: !c.do_not_contact }), c.do_not_contact ? "Flag removed" : "Marked do-not-contact")) draw(); } }, c.do_not_contact ? "Allow contact" : "Do not contact"),
        h("button", { class: "btn sm ghost bad", onclick: async () => { if (await confirmBox(`Delete ${c.name || c.email}? Their outreach history is deleted too.`, "Delete", true) && await act(() => del(`/api/contacts/${c.id}`), "Deleted")) draw(); } }, "Delete")) : null));
    const sugRows = sugg.companies.filter((x) => !x.contacts).slice(0, 8);
    box.replaceChildren(
      h("div", { class: "row sp", style: "margin-bottom:12px;flex-wrap:wrap" }, h("div", { class: "row" }, search, statusSel),
        h("div", { class: "row" }, h("div", { class: "seg" }, ["list", "companies"].map((v) => h("button", { class: ui.view === v ? "on" : "", onclick: () => { ui.view = v; draw(); } }, v))),
          canWrite() ? [h("button", { class: "btn pri", onclick: () => addContact() }, "Add contact"), h("button", { class: "btn", onclick: importCsv }, "Import CSV")] : null)),
      sugRows.length ? h("div", { class: "card", style: "margin-bottom:12px" }, h("h3", {}, "Companies you are interested in with no contacts yet"),
        sugRows.map((x) => h("div", { class: "row sp", style: "padding:3px 0" }, h("span", {}, h("b", {}, x.company), " ", h("span", { class: "mute" }, x.job_title)),
          canWrite() ? h("button", { class: "btn sm", onclick: () => addContact({ company: x.company, job_id: x.job_id, source: "job" }) }, "Add a contact") : null))) : null,
      ui.view === "companies" ? await companiesView() :
        list.contacts.length ? h("div", { class: "tw" }, h("table", {}, h("thead", {}, h("tr", {}, ["Contact", "Company", "Email", "Status", ""].map((x) => h("th", {}, x)))), h("tbody", {}, list.contacts.map(row))))
          : empty("No contacts", "Add one, import a CSV, or run the AI SDR on a job."),
      h("div", { class: "mute", style: "margin-top:8px;font-size:12px" }, `${list.total} contact(s). Only contact people for genuine job-related reasons; do-not-contact is always honoured.`),
      providers[0] && canWrite() ? h("button", { class: "btn ghost sm", onclick: async (e) => {
        e.currentTarget.disabled = true;
        const r3 = await act(() => post("/api/contacts/suggestions/mail", { provider: ui.provider }));
        e.currentTarget.disabled = false;
        if (r3) drawer((d, close) => d.append(h("h2", {}, "Recruiter senders in your inbox"), r3.senders.length ? r3.senders.map((x) => h("div", { class: "row sp", style: "padding:4px 0" },
          h("span", {}, h("b", {}, x.name || x.email), " ", h("span", { class: "mute" }, x.email, " — ", x.subject)),
          h("button", { class: "btn sm", onclick: async () => { if (await act(() => post("/api/contacts", { name: x.name, email: x.email, source: "mail" }), "Added")) { close(); draw(); } } }, "Add"))) : empty("No new senders found", "")));
      } }, "Suggest from my inbox") : null);
    return box;
  }
  async function companiesView() {
    const r = await api("/api/contacts/companies");
    return r.companies.length ? h("div", { class: "grid g2" }, r.companies.map((g) => h("div", { class: "card" }, h("h3", {}, g.company, " ", tag(String(g.contacts.length))),
      g.contacts.map((c) => h("div", { class: "row sp", style: "padding:2px 0" }, h("span", {}, c.name || c.email, " ", h("span", { class: "mute" }, c.title)), tag(c.status.replace("_", " "), STATUS_KIND[c.status] || "")))))) : empty("No companies yet", "");
  }

  // ---------- Sequences ----------
  async function sequencesTab() {
    const r = await api("/api/sequences");
    const edit = (seq) => drawer((d, close) => {
      const s = seq || { name: "", goal: "", steps: [{ delay_days: 0, instruction: "" }], active: true };
      const name = h("input", { value: s.name }), goal = h("input", { value: s.goal });
      const stepsBox = h("div");
      const steps = s.steps.map((x) => ({ ...x }));
      const drawSteps = () => stepsBox.replaceChildren(...steps.map((st, i) => {
        const delay = h("input", { type: "number", min: 0, max: 60, value: st.delay_days, disabled: i === 0, style: "width:70px", oninput: () => { st.delay_days = Number(delay.value); } });
        const ins = h("textarea", { rows: 2, oninput: () => { st.instruction = ins.value; } }); ins.value = st.instruction;
        return h("div", { class: "card", style: "margin:8px 0" }, h("div", { class: "row sp" }, h("b", {}, `Step ${i + 1}`), h("div", { class: "row" }, h("span", { class: "mute" }, "wait (days)"), delay,
          steps.length > 1 ? h("button", { class: "btn sm ghost bad", onclick: () => { steps.splice(i, 1); drawSteps(); } }, "Remove") : null)), ins);
      }));
      drawSteps();
      const active = h("input", { type: "checkbox", checked: s.active });
      d.append(h("h2", { style: "margin:0" }, seq ? "Edit sequence" : "New sequence"), field("Name", name), field("Goal", goal), stepsBox,
        steps.length < 6 ? h("button", { class: "btn sm", onclick: () => { steps.push({ delay_days: 4, instruction: "" }); drawSteps(); } }, "Add step") : null,
        h("label", { class: "row", style: "margin-top:10px" }, active, "Active"),
        h("div", { class: "row", style: "justify-content:flex-end;margin-top:14px" }, h("button", { class: "btn ghost", onclick: close }, "Cancel"),
          h("button", { class: "btn pri", onclick: async () => {
            const payload = { name: name.value, goal: goal.value, steps, active: active.checked };
            if (await act(() => seq ? put(`/api/sequences/${seq.id}`, payload) : post("/api/sequences", payload), "Sequence saved")) { close(); draw(); }
          } }, "Save")));
    });
    return h("div", {}, canWrite() ? h("div", { class: "row", style: "justify-content:flex-end;margin-bottom:12px" }, h("button", { class: "btn pri", onclick: () => edit(null) }, "New sequence")) : null,
      h("div", { class: "grid g2" }, r.sequences.map((s) => h("div", { class: "card" },
        h("div", { class: "row sp" }, h("h3", { style: "margin:0" }, s.name, " ", s.active ? null : tag("inactive")), canWrite() ? h("div", { class: "row" },
          h("button", { class: "btn sm", onclick: () => edit(s) }, "Edit"),
          h("button", { class: "btn sm ghost bad", onclick: async () => { if (await confirmBox(`Delete sequence "${s.name}"?`, "Delete", true) && await act(() => del(`/api/sequences/${s.id}`), "Deleted")) draw(); } }, "Delete")) : null),
        h("div", { class: "mute", style: "margin:6px 0" }, s.goal),
        s.steps.map((st, i) => h("div", { style: "padding:3px 0" }, h("b", {}, `${i + 1}. `), i ? `after ${st.delay_days}d — ` : "day 0 — ", st.instruction))))));
  }

  // ---------- AI SDR ----------
  async function sdrTab() {
    const [sugg, seqs] = await Promise.all([api("/api/contacts/suggestions?min_score=40"), api("/api/sequences")]);
    const jobSel = h("select", {}, sugg.companies.map((x) => h("option", { value: x.job_id }, `${x.company} — ${x.job_title}`)));
    const jobId = h("input", { type: "number", placeholder: "or job ID", style: "width:110px" });
    const seqSel = h("select", {}, seqs.sequences.filter((s) => s.active).map((s) => h("option", { value: s.id }, s.name)));
    const maxC = h("input", { type: "number", min: 1, max: 5, value: 3, style: "width:70px" });
    const research = h("textarea", { rows: 3, placeholder: "Optional research notes (only facts you trust) to ground personalisation" });
    const out = h("div");
    const run = async (btn) => {
      const id = Number(jobId.value || jobSel.value);
      if (!id) return toast("Pick a job first", true);
      if (!ui.provider) return toast("Connect a mailbox with full access first", true);
      btn.disabled = true; out.replaceChildren(h("span", { class: "mute" }, "Researching contacts and drafting…"));
      const r = await act(() => post("/api/outreach/agent", { job_id: id, provider: ui.provider, sequence_id: seqSel.value ? Number(seqSel.value) : null, max_contacts: Number(maxC.value), research: research.value }));
      btn.disabled = false;
      if (!r) return out.replaceChildren();
      out.replaceChildren(h("div", { class: "mute" }, `${r.job.title} at ${r.job.company}: ${r.drafts.length} draft(s) awaiting your approval in the Pipeline queue.`),
        r.notes.map((n) => h("div", { class: "mute" }, "• ", n)),
        r.skipped.map((x) => h("div", { class: "mute" }, `Skipped contact ${x.contact_id}: ${x.reason}`)),
        r.drafts.map((d) => h("div", { class: "card", style: "margin:10px 0" }, h("b", {}, d.contact_name || "Contact"), " ", h("span", { class: "mute" }, d.company), d.send_blocked_reason ? [" ", tag(d.send_blocked_reason, "warn")] : null,
          d.reasoning ? h("div", { class: "mute", style: "font-size:12px" }, "Why: " + d.reasoning) : null, warnList(d.warnings), h("div", { class: "msg-body" }, h("b", {}, d.subject), "\n\n", d.body))),
        r.drafts.length ? h("button", { class: "btn pri", onclick: () => { ui.tab = "queue"; ui.status = "awaiting_approval"; draw(); } }, "Review in queue") : null);
    };
    return h("div", { class: "card" }, h("h3", {}, icon("spark"), " AI SDR for one job"),
      h("p", { class: "mute" }, "Finds your saved contacts at the job's company and drafts a personalised first message for each from your verified facts. Nothing is sent: you review, edit and confirm every email."),
      h("div", { class: "row", style: "flex-wrap:wrap" }, jobSel, jobId, seqSel, h("span", { class: "mute" }, "max contacts"), maxC), field("Research notes", research),
      h("div", { class: "row", style: "margin-top:10px" }, canWrite() ? h("button", { class: "btn pri", onclick: (e) => run(e.currentTarget) }, "Run agent") : null), out);
  }

  // ---------- Suppression list: emails or domains that must never be contacted ----------
  async function suppressionCard(s) {
    const cur = await api("/api/outreach/suppression").catch(() => ({ entries: [] }));
    const entries = cur.entries || [];
    const ta = h("textarea", { rows: 4, placeholder: "recruiter@agency.com\nspam-agency.com", disabled: !canWrite(), "aria-label": "Suppressed emails and domains" });
    ta.value = entries.join("\n");
    return h("details", { class: "card supp", open: false },
      h("summary", {}, h("b", {}, "Suppression list"), " ", h("span", { class: "mute small num" }, `${entries.length} blocked · opt-outs are added automatically as do-not-contact`)),
      h("p", { class: "mute small" }, "One email or domain per line. A domain also blocks its subdomains. Sending to any of these is refused by the server."),
      ta,
      canWrite() ? h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "btn sm", onclick: async () => {
        const r = await act(() => put("/api/outreach/suppression", { entries: ta.value.split(/[\n,;]+/).map((x) => x.trim()).filter(Boolean) }), "Suppression list saved");
        if (r) draw();
      } }, "Save list")) : null);
  }

  // ---------- Enrich slot (filled by another page script) ----------
  function enrichTab() {
    const slot = h("div", { id: "enrich-slot" });
    if (window.renderEnrichTab) window.renderEnrichTab(slot);
    else slot.append(empty("Enrichment is not available", "This tab is provided by the enrichment module."));
    return slot;
  }

  const TABS = [["queue", "Pipeline queue", queueTab], ["contacts", "Contacts", contactsTab], ["sequences", "Sequences", sequencesTab], ["sdr", "AI SDR", sdrTab], ["enrich", "Enrich & research", enrichTab]];
  async function draw() {
    body.replaceChildren(skeleton());
    const [, , fn] = TABS.find((t) => t[0] === ui.tab) || TABS[0];
    try { body.replaceChildren(await fn()); } catch (e) { body.replaceChildren(empty("Could not load", e.message)); }
    tabs.replaceChildren(...TABS.map(([id, label]) => h("button", { class: ui.tab === id ? "on" : "", onclick: () => { ui.tab = id; draw(); } }, label)));
  }
  const tabs = h("div", { class: "seg" });
  root.append(pageHead("Outreach", "Find recruiters and hiring managers, draft honest personalised emails, and follow up — you approve every send.", badge),
    noMail(), h("div", { style: "margin:12px 0" }, tabs), body);
  await draw();
  return root;
};
