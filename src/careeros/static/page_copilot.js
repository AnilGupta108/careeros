"use strict";

let copilotTailoring = null;
let copilotThread = "default";
let statusTimer = null;
let statusHashListener = null;

function copilotCoverage(value) {
  const ratio = value?.ratio == null ? "–" : `${Math.round(value.ratio * 100)}%`;
  return h("div", { class: "card" }, h("div", { class: "row sp" }, h("b", {}, "Skill coverage"), tag(ratio, value?.ratio >= 0.7 ? "good" : value?.ratio > 0 ? "warn" : "")),
    h("div", { class: "chips", style: "margin-top:8px" }, (value?.covered || []).map((s) => tag(s, "good")),
      (value?.missing || []).map((s) => tag(s, "warn"))),
    !(value?.required || []).length ? h("span", { class: "mute" }, "No recognised skills in this job posting.") : null);
}

function copilotActionCard(action, run, skip) {
  const labels = { tailor_resume: "Tailor resume", prepare_application: "Prepare application", open_job: "Open job", save_job: "Add to shortlist" };
  return h("div", { class: "card", style: "margin-top:8px" }, h("div", { class: "row sp" },
    h("div", {}, h("b", {}, labels[action.type] || action.type), h("div", { class: "mute" }, `Job #${action.job_id}`),
      action.instruction ? h("div", { class: "mute" }, action.instruction) : null),
    h("div", { class: "row" }, h("button", { class: "btn sm pri", onclick: () => run(action) }, "Approve"),
      h("button", { class: "btn sm", onclick: () => skip(action) }, "Skip"))));
}

PAGES.copilot = async () => {
  const [history, jobsData] = await Promise.all([
    api(`/api/copilot/history?thread=${encodeURIComponent(copilotThread)}`).catch(() => ({ messages: [] })),
    api("/api/jobs?limit=100&status=open&sort=newest").catch(() => ({ rows: [] })),
  ]);
  const jobs = jobsData.rows || [];
  const root = h("div", {});
  const messages = h("div", { class: "card", style: "height:min(56vh,620px);overflow:auto" });
  const input = h("textarea", { placeholder: "Ask about your jobs, pipeline, verified facts, or next steps…", rows: "3", maxlength: "4000" });
  const promptExamples = ["Find my best remote Python jobs", "Why is job 12 a weak match?", "What skills am I missing across my pipeline?", "What should I do today?"];
  const jobPicker = h("select", {}, [h("option", { value: "" }, "Choose a job…"), ...jobs.map((j) => h("option", { value: j.id }, `#${j.id} · ${j.title} — ${j.company}`))]);
  const instruction = h("textarea", { placeholder: "e.g. Make this more leadership-focused", rows: "2", maxlength: "500" });
  const previewBox = h("div", {});
  const renderPreview = (data) => {
    copilotTailoring = data;
    previewBox.replaceChildren(
      copilotCoverage(data.coverage_before), copilotCoverage(data.coverage_after),
      data.diff ? h("details", { class: "card", style: "margin-top:10px" }, h("summary", { style: "cursor:pointer" }, "Resume diff"), h("pre", { class: "rt" }, data.diff))
        : h("p", { class: "mute" }, "No text changes from the previous version."),
      data.sections?.length ? h("div", { class: "card", style: "margin-top:10px" }, data.sections.map((section) => h("div", {}, h("h4", {}, section.title),
        section.bullets.map((bullet) => h("div", { style: "margin:6px 0" }, h("div", {}, "• ", bullet.text),
          h("small", { class: "mute" }, `Fact IDs: ${(bullet.fact_ids || []).join(", ") || "missing"}`)))))) : null,
      data.missing_skills?.length ? h("div", { class: "warnbox", style: "margin-top:8px" }, `Skills without verified evidence: ${data.missing_skills.join(", ")}`) : null,
      data.warnings?.length ? h("div", { class: "warnbox", style: "margin-top:8px" }, data.warnings.map((w) => h("div", {}, w))) : null,
      data.evidence_ok ? tag("Evidence checks passed", "good") : tag("Evidence review needed", "bad"),
      h("button", { class: "btn pri", style: "margin-top:10px", disabled: !data.evidence_ok || !canWrite(), onclick: async () => {
        if (!await confirmBox("Save this validated resume as a new version?", "Save version")) return;
        const result = await act(() => post("/api/copilot/tailor/save", { job_id: data.job_id,
          title: `Tailored resume for job #${data.job_id}`, content: data.content, confirm: true }), "Resume version saved");
        if (result?.valid) toast(`Saved resume version #${result.id}`);
        else if (result) toast("Resume version did not pass validation", true);
      } }, "Save as resume version"));
  };
  const renderMessages = (items) => {
    messages.replaceChildren(...items.map((item) => h("div", { style: "padding:10px 0;border-bottom:1px solid var(--line)" },
      h("div", { class: "row sp" }, h("b", {}, item.role === "user" ? "You" : "Copilot"), h("small", { class: "mute" }, ago(item.created_at))),
      h("div", { style: "white-space:pre-wrap;margin-top:6px" }, item.content),
      item.role === "assistant" ? (item.meta?.actions || []).map((action) => copilotActionCard(action, runAction, skipAction)) : null)));
    messages.scrollTop = messages.scrollHeight;
  };
  const entries = history.messages || [];
  const skipAction = (action) => {
    const assistant = [...entries].reverse().find((item) => item.role === "assistant" && item.meta?.actions?.some((a) => a.type === action.type && a.job_id === action.job_id));
    if (assistant) assistant.meta.actions = assistant.meta.actions.filter((a) => !(a.type === action.type && a.job_id === action.job_id));
    renderMessages(entries);
  };
  const runAction = async (action) => {
    if (action.type === "tailor_resume") {
      jobPicker.value = String(action.job_id); instruction.value = action.instruction || "Tailor to this role.";
      document.querySelector("#live-tailor")?.scrollIntoView({ behavior: "smooth", block: "start" });
      await runTailor();
      return;
    }
    if (!await confirmBox(`Approve “${({ prepare_application: "prepare an application pack", open_job: "open this job", save_job: "add this job to your shortlist" })[action.type]}” for job #${action.job_id}?`, "Approve")) return;
    if (action.type === "prepare_application") {
      const out = await act(() => post(`/api/jobs/${action.job_id}/prepare`), "Application pack prepared");
      if (out) go("inbox");
    } else if (action.type === "open_job") {
      go("jobs"); setTimeout(() => { if (state.page === "jobs" && typeof jobDrawer === "function") jobDrawer(action.job_id); }, 300);
    } else if (action.type === "save_job") {
      const out = await act(() => post("/api/applications", { job_id: action.job_id }), "Job added to your application list");
      if (out && out.state === "DISCOVERED") {
        const moved = await act(() => post(`/api/applications/${out.id}/transition`, { to: "SHORTLISTED" }), "Job added to shortlist");
        if (moved) go("pipeline");
      } else if (out) go("pipeline");
    }
  };
  async function send(text = input.value) {
    const message = String(text || "").trim(); if (!message || !canWrite()) return;
    input.value = "";
    entries.push({ role: "user", content: message, created_at: new Date().toISOString(), meta: {} }); renderMessages(entries);
    const out = await act(() => post("/api/copilot/chat", { thread: copilotThread, message }));
    if (out?.assistant) { entries.push(out.assistant); renderMessages(entries); }
  }
  async function runTailor() {
    if (!jobPicker.value) { toast("Choose a job first", true); return; }
    const button = root.querySelector("#tailor-run"); if (button) button.disabled = true;
    const payload = { job_id: Number(jobPicker.value), instruction: instruction.value };
    if (copilotTailoring?.job_id === payload.job_id) payload.base_resume = copilotTailoring.content;
    const out = await act(() => post("/api/copilot/tailor/live", payload));
    if (out) renderPreview(out);
    if (button) button.disabled = false;
  }
  renderMessages(entries);
  root.append(pageHead("AI Copilot", "Ask about your jobs and evidence-backed profile. The copilot can only read data; actions stay proposals until you approve them."),
    h("div", { class: "grid g2", style: "align-items:start" },
      h("div", {}, messages,
        h("div", { class: "chips", style: "margin:10px 0" }, promptExamples.map((p) => h("button", { class: "btn sm", onclick: () => send(p) }, p))),
        field("Message", input),
        h("div", { class: "row sp", style: "margin-top:8px" }, h("button", { class: "btn", onclick: async () => {
          if (!await confirmBox("Delete this thread’s chat history?", "Delete", true)) return;
          const out = await act(() => del(`/api/copilot/history?thread=${encodeURIComponent(copilotThread)}&confirm=true`), "Chat history deleted");
          if (out) { entries.splice(0); renderMessages(entries); }
        } }, "Clear history"), h("button", { class: "btn pri", disabled: !canWrite(), onclick: () => send() }, "Send"))),
      h("div", { class: "card", id: "live-tailor" }, h("h2", { style: "margin-top:0" }, "Live tailoring"),
        h("p", { class: "mute" }, "Select a job and adjust emphasis. Only existing bullets tied to verified facts can be reordered; rewritten or unsupported claims are rejected."),
        field("Job", jobPicker), field("Instruction", instruction),
        h("button", { class: "btn pri", id: "tailor-run", disabled: !canWrite(), onclick: runTailor }, "Preview changes"),
        h("div", { style: "margin-top:12px" }, previewBox))));
  input.addEventListener("keydown", (event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); send(); } });
  return root;
};

function stopStatusTimer() {
  if (statusTimer) clearInterval(statusTimer);
  statusTimer = null;
  if (statusHashListener) window.removeEventListener("hashchange", statusHashListener);
  statusHashListener = null;
}

PAGES.status = async () => {
  stopStatusTimer();
  const root = h("div", {});
  let snapshot = null;
  let lastAt = "";
  const refresh = async (incremental = false) => {
    if (state.page !== "status") { stopStatusTimer(); return; }
    const path = incremental && lastAt ? `/api/status/live?since=${encodeURIComponent(lastAt)}` : "/api/status/live";
    const data = await api(path);
    if (snapshot && incremental) {
      const combined = [...(data.activity || []), ...(snapshot.activity || [])];
      const seen = new Set();
      data.activity = combined.filter((item) => { const key = `${item.at}|${item.kind}|${item.ref}|${item.summary}`; if (seen.has(key)) return false; seen.add(key); return true; })
        .sort((a, b) => b.at.localeCompare(a.at)).slice(0, 50);
    }
    snapshot = data;
    if (data.activity?.length) lastAt = data.activity[0].at;
    render();
  };
  const actionButton = (page) => h("button", { class: "btn sm", onclick: () => go(page) }, `Open ${page}`);
  const render = () => {
    if (!snapshot) return;
    const d = snapshot, a = d.ai || {}, q = d.queue || {}, agent = d.agent || {};
    root.replaceChildren(pageHead("Live status", `Operational snapshot · updated ${ago(d.generated_at)}`, h("button", { class: "btn", onclick: () => refresh(false) }, "Refresh")),
      h("div", { class: "grid g2" },
        h("div", { class: "card" }, h("h3", {}, "Worker & queue"), h("div", { class: "chips" },
          tag(agent.alive ? "Worker online" : "Worker offline", agent.alive ? "good" : "bad"), tag(agent.paused ? "Paused" : "Running", agent.paused ? "warn" : "good"),
          tag(`${q.depth || 0} queued`), tag(`${q.running || 0} running`), tag(`${(q.failed_recent || []).length} recent failures`, q.failed_recent?.length ? "bad" : "good")),
          (agent.workers || []).map((w) => h("div", { class: "row sp", style: "margin-top:6px" }, h("span", {}, `${w.name} · ${w.role}`),
            tag(!w.alive ? "offline" : w.paused ? "paused" : "online", !w.alive ? "bad" : w.paused ? "warn" : "good"))),
          (q.failed_recent || []).map((w) => h("div", { class: "mute" }, `${w.kind} failed ${ago(w.at)}`)),
          h("button", { class: "btn sm", style: "margin-top:8px", onclick: () => go("queue") }, "Open queue")),
        h("div", { class: "card" }, h("h3", {}, "AI health"), h("div", { class: "chips" },
          tag(a.enabled ? "AI enabled" : "AI off", a.enabled ? "good" : ""), tag(a.ready ? "Provider ready" : "No provider ready", a.ready ? "good" : "warn")),
          (a.providers || []).map((p) => h("div", { class: "row sp", style: "margin-top:6px" }, h("span", {}, `${p.id} · ${p.provider} · ${p.model}`),
            tag(!p.enabled ? "off" : p.cooldown ? "paused" : "ready", !p.enabled ? "" : p.cooldown ? "warn" : "good"))),
          h("div", { class: "mute", style: "margin-top:8px" }, a.last_call ? `Last AI call ${a.last_call.ok ? "succeeded" : "failed"} ${ago(a.last_call.at)} · ${a.last_call.purpose}` : "No AI calls recorded."),
          h("button", { class: "btn sm", style: "margin-top:8px", onclick: () => go("ai") }, "Open AI settings"))),
      h("div", { class: "grid g2", style: "margin-top:12px" },
        h("div", { class: "card" }, h("h3", {}, "Application funnel"),
          h("div", { class: "chips" }, Object.entries(d.funnel || {}).map(([key, value]) => tag(`${key.replaceAll("_", " ")}: ${value}`)))),
        h("div", { class: "card" }, h("h3", {}, "Today"),
          h("div", { class: "chips" }, Object.entries(d.today || {}).map(([key, value]) => tag(`${key.replaceAll("_", " ")}: ${value}`))),
          d.sync?.last_sweep ? h("div", { class: "mute", style: "margin-top:8px" }, `Last sync sweep ${ago(d.sync.last_sweep.finished_at)} · ${d.sync.last_sweep.new || 0} new jobs`) : null,
          h("div", { class: "mute", style: "margin-top:6px" }, (d.schedules || []).map((s) => `${s.name}: ${s.enabled ? ago(s.next_run_at) : "disabled"}`).join(" · ") || "No schedules configured."))),
      h("div", { class: "grid g2", style: "margin-top:12px;align-items:start" },
        h("div", { class: "card" }, h("div", { class: "row sp" }, h("h3", {}, "Needs your attention"), actionButton("inbox")),
          d.attention?.length ? d.attention.map((item) => h("div", { class: "row sp", style: "padding:7px 0;border-bottom:1px solid var(--line)" },
            h("span", {}, item.summary), h("button", { class: "btn sm", onclick: () => go(item.page) }, "Review"))) : empty("All clear", "No urgent attention items right now.")),
        h("div", { class: "card" }, h("h3", {}, "Recent activity"),
          d.activity?.length ? table([{ label: "When", render: (e) => ago(e.at) }, { label: "Activity", key: "summary" },
            { label: "Status", render: (e) => e.ok === true ? tag("ok", "good") : e.ok === false ? tag("failed", "bad") : tag("pending") }], d.activity)
            : empty("No recent activity", "Your operational events will appear here."))));
  };
  try { await refresh(false); } catch (error) { root.replaceChildren(empty("Status unavailable", error.message)); }
  state.onLive = () => refresh(false).catch(() => {});
  statusHashListener = () => { if (state.page !== "status") stopStatusTimer(); };
  window.addEventListener("hashchange", statusHashListener);
  statusTimer = setInterval(() => { if (state.page !== "status") { stopStatusTimer(); return; } refresh(true).catch(() => {}); }, 10000);
  return root;
};
