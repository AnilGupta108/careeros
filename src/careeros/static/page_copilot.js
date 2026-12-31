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
  const canOperate = () => ["admin", "operator"].includes(state.user?.role);
  const workerAction = async (action) => {
    const r = await act(() => post(`/api/worker/${action}`, action === "pause" ? { reason: "user" } : {}), action === "pause" ? "Worker paused" : "Worker resumed");
    if (r) refresh(false).catch(() => {});
  };
  const retryJob = async (id) => { if (await act(() => post(`/api/queue/${id}/retry`), "Queued for retry")) refresh(false).catch(() => {}); };
  const retrySource = async (id) => { if (await act(() => post(`/api/sources/${id}/run`), "Source check queued")) refresh(false).catch(() => {}); };
  const bytes = (n) => n == null ? "–" : n >= 1e9 ? (n / 1e9).toFixed(2) + " GB" : n >= 1e6 ? (n / 1e6).toFixed(1) + " MB" : Math.round(n / 1e3) + " KB";
  const dur = (sec) => !sec ? "–" : sec >= 3600 ? `${+(sec / 3600).toFixed(1)}h` : sec >= 60 ? `${Math.round(sec / 60)}m` : `${sec}s`;
  const stat = (label, value, tone = "") => h("div", { class: "ops-stat" + (tone ? " " + tone : "") }, h("span", { class: "ops-l" }, label), h("b", { class: "num" }, value));
  const queueState = (q, agent) => {
    if (agent.paused) {
      const p = agent.pause || {}, who = p.reason === "autopilot" ? "Autopilot" : p.by ? `Paused by ${maskIdentity(p.by)}` : "Paused by user";
      return { label: "Paused", tone: "warn", note: `${who}${p.at ? " · " + ago(p.at) : ""}. Jobs stay queued until you resume.` };
    }
    if (!agent.alive) return { label: "Offline", tone: "bad", note: "No worker heartbeat in the last 90 s. Restart the service (Railway → Deployments → Restart)." };
    if (q.state === "running") return { label: "Processing", tone: "good", note: `${q.running} job(s) running now.` };
    return { label: "Idle", tone: "idle", note: "Worker online and waiting for work." };
  };
  const failureLog = (items) => h("details", { class: "ops-log" },
    h("summary", {}, icon("chevD"), `${items.length} failure${items.length === 1 ? "" : "s"} in the last 7 days`),
    items.map((f) => h("div", { class: "ops-log-row" },
      h("div", { class: "row sp" }, h("span", { class: "mono" }, `#${f.id} ${f.kind}`), h("span", { class: "mute num" }, `${ago(f.at)} · ${f.attempts} attempt${f.attempts === 1 ? "" : "s"}`)),
      f.error ? h("pre", { class: "ops-err" }, f.error) : h("div", { class: "mute" }, "No error message recorded."),
      canOperate() && f.retryable ? h("button", { class: "btn sm", onclick: () => retryJob(f.id) }, icon("refresh"), "Retry") : null)));
  const render = () => {
    if (!snapshot) return;
    const d = snapshot, a = d.ai || {}, q = d.queue || {}, agent = d.agent || {}, src = d.sources || {}, u = d.usage || {};
    const qs = queueState(q, agent), fails = q.failed_recent || [], failing = src.failing_list || [];
    const share = u.db_share == null ? null : Math.min(1, u.db_share), burnTone = share == null ? "" : share > 0.85 ? "bad" : share > 0.6 ? "warn" : "good";
    const workerCard = h("div", { class: "card ops" },
      h("div", { class: "row sp" }, h("h3", {}, "Worker & queue"), h("span", { class: "ops-state " + qs.tone }, qs.label)),
      h("div", { class: "ops-stats" },
        stat("Workers online", `${agent.online ?? 0}/${agent.total ?? 0}`, agent.alive ? "" : "bad"),
        stat("Queued", q.depth || 0), stat("Running", q.running || 0), stat("Failed · 7d", fails.length, fails.length ? "bad" : "")),
      h("p", { class: "mute ops-note" }, qs.note),
      (agent.workers || []).length ? h("div", { class: "ops-workers" }, agent.workers.map((w) => h("div", { class: "ops-worker" },
        h("span", { class: "mono ops-wn" }, w.name), h("span", { class: "mute ops-wr" }, w.current ? `running ${w.current}` : w.role),
        tag(!w.alive ? "offline" : w.paused ? "paused" : "online", !w.alive ? "bad" : w.paused ? "warn" : "good")))) : null,
      fails.length ? failureLog(fails) : null,
      h("div", { class: "row", style: "margin-top:10px" },
        canOperate() ? (agent.paused ? h("button", { class: "btn sm pri", onclick: () => workerAction("resume") }, icon("play"), "Resume")
          : h("button", { class: "btn sm", onclick: () => workerAction("pause") }, icon("pause"), "Pause")) : null,
        h("button", { class: "btn sm ghost", onclick: () => go("queue") }, "Open queue")));
    const aiCard = h("div", { class: "card ops" },
      h("div", { class: "row sp" }, h("h3", {}, "AI health"), h("span", { class: "ops-state " + (!a.enabled ? "idle" : a.ready ? "good" : "warn") }, !a.enabled ? "Off" : a.ready ? "Ready" : "Degraded")),
      (a.providers || []).length ? (a.providers || []).map((p) => h("div", { class: "ops-worker", style: "margin-top:6px" }, h("span", { class: "mono ops-wn" }, `${p.id} · ${p.model}`),
        tag(!p.enabled ? "off" : p.cooldown ? "paused" : "ready", !p.enabled ? "" : p.cooldown ? "warn" : "good")))
        : h("p", { class: "mute" }, "No AI provider configured. Job discovery and scoring still work without one."),
      h("div", { class: "mute", style: "margin-top:8px" }, a.last_call ? `Last call ${a.last_call.ok ? "succeeded" : "failed"} ${ago(a.last_call.at)} · ${a.last_call.purpose}` : "No AI calls recorded."),
      h("button", { class: "btn sm ghost", style: "margin-top:8px", onclick: () => go("ai") }, "Open AI settings"));
    const usageCard = h("div", { class: "card ops" },
      h("div", { class: "row sp" }, h("h3", {}, "Cost & quota"), u.low_resource ? tag("Low-resource profile", "info") : tag("Standard profile")),
      h("div", { class: "ops-l", style: "margin-top:6px" }, "Database storage"),
      h("div", { class: "meter " + burnTone, role: "meter", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": share == null ? "0" : String(Math.round(share * 100)), "aria-label": "Database storage used" },
        h("i", { style: `width:${share == null ? 0 : Math.max(2, share * 100)}%` })),
      h("div", { class: "ops-meter-foot mute num" }, h("span", {}, bytes(u.db_bytes)), h("span", {}, u.db_cap_bytes ? `cap ${bytes(u.db_cap_bytes)}` : "no cap set")),
      h("div", { class: "ops-stats", style: "margin-top:10px" },
        stat("Active jobs", (u.active_jobs ?? 0).toLocaleString()), stat("Source interval", dur(u.interval_seconds)),
        stat("Sweep every", dur(u.sweep_seconds)), stat("Parallel fetches", u.parallel_fetches ?? "–")),
      h("p", { class: "mute ops-note" }, "Real usage from this instance. Railway credit burn depends on CPU/RAM time; fewer workers and longer intervals keep it low."));
    const sourceCard = h("div", { class: "card ops" },
      h("div", { class: "row sp" }, h("h3", {}, "Source health"),
        h("div", { class: "chips" }, tag(`${src.enabled || 0} enabled`), tag(`${src.failing || 0} failing`, src.failing ? "bad" : "good"),
          src.circuit_open ? tag(`${src.circuit_open} circuit open`, "warn") : null)),
      failing.length ? table([
        { label: "Source", render: (r) => h("span", {}, h("b", {}, r.company || r.tenant), h("span", { class: "mute" }, ` · ${r.provider}`)) },
        { label: "Reason", render: (r) => h("span", { class: "ops-reason", title: r.last_error }, r.last_error || "Unknown error") },
        { label: "Fails", render: (r) => h("span", { class: "num" }, r.fail_count || 1) },
        { label: "Next try", render: (r) => r.circuit_open ? tag("circuit open", "warn") : h("span", { class: "mute num" }, r.next_run_at ? new Date(r.next_run_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "next sweep") },
        { label: "", render: (r) => canOperate() ? h("button", { class: "btn sm ghost", onclick: (e) => { e.stopPropagation(); retrySource(r.id); } }, "Retry") : null },
      ], failing) : empty("All sources healthy", "Every enabled source answered on its last check.", h("button", { class: "btn sm", onclick: () => go("sources") }, "Manage sources")),
      h("p", { class: "mute ops-note" }, "Failing sources back off exponentially (10 min, doubling); after 5 consecutive failures the circuit opens and the source is retried once a day."));
    const last = d.sync?.last_sweep;
    root.replaceChildren(pageHead("Live status", `Operational snapshot · updated ${ago(d.generated_at)}`, h("button", { class: "btn", onclick: () => refresh(false) }, icon("refresh"), "Refresh")),
      h("div", { class: "grid g3 ops-grid" }, workerCard, aiCard, usageCard),
      h("div", { class: "card ops", style: "margin-top:12px" },
        h("div", { class: "row sp" }, h("h3", {}, "Last sync sweep"), h("span", { class: "mute" }, last ? ago(last.finished_at) : "never")),
        last ? h("div", { class: "ops-stats wide" },
          stat("Sources checked", last.checked ?? 0), stat("Refreshed", last.synced ?? 0), stat("New jobs", last.new ?? 0, last.new ? "good" : ""),
          stat("Updated", last.updated ?? 0), stat("Duplicates skipped", last.duplicates ?? 0), stat("Errors", last.errors ?? 0, last.errors ? "bad" : ""),
          stat("Backing off", last.backing_off ?? 0, last.backing_off ? "warn" : ""), stat("Archived", last.archived ?? 0))
          : h("p", { class: "mute" }, "No sweep has finished yet.")),
      h("div", { style: "margin-top:12px" }, sourceCard),
      h("div", { class: "grid g2", style: "margin-top:12px" },
        h("div", { class: "card" }, h("h3", {}, "Application funnel"),
          h("div", { class: "ops-funnel" }, [["discovered", "Discovered"], ["matched", "Matched"], ["awaiting_approval", "Ready to approve"], ["submitted", "Submitted"], ["interview", "Interview"]]
            .map(([k, l]) => h("div", { class: "funnel-step" }, h("b", { class: "num" }, (d.funnel?.[k] ?? 0).toLocaleString()), h("span", {}, l))))),
        h("div", { class: "card" }, h("h3", {}, "Today"),
          h("div", { class: "chips" }, Object.entries(d.today || {}).map(([key, value]) => tag(`${key.replaceAll("_", " ")}: ${value}`))),
          h("div", { class: "mute", style: "margin-top:6px" }, (d.schedules || []).map((s) => `${s.name}: ${s.enabled ? ago(s.next_run_at) : "disabled"}`).join(" · ") || "No schedules configured."))),
      h("div", { class: "grid g2", style: "margin-top:12px;align-items:start" },
        h("div", { class: "card" }, h("div", { class: "row sp" }, h("h3", {}, "Needs your attention"), actionButton("inbox")),
          d.attention?.length ? d.attention.filter((i) => i.kind !== "source").concat(src.failing ? [{ summary: `${src.failing} source(s) failing — see Source health above`, page: "sources" }] : [])
            .map((item) => h("div", { class: "row sp", style: "padding:7px 0;border-bottom:1px solid var(--line)" },
              h("span", {}, item.summary), h("button", { class: "btn sm", onclick: () => go(item.page) }, "Review"))) : empty("All clear", "No urgent attention items right now.", h("button", { class: "btn sm", onclick: () => go("jobs") }, "Browse matches"))),
        h("div", { class: "card" }, h("h3", {}, "Recent activity"),
          d.activity?.length ? table([{ label: "When", render: (e) => ago(e.at) }, { label: "Activity", key: "summary" },
            { label: "Status", render: (e) => e.ok === true ? tag("ok", "good") : e.ok === false ? tag("failed", "bad") : tag("pending") }], d.activity)
            : empty("No recent activity", "Run autopilot to discover and prepare your first matches.", h("button", { class: "btn sm pri", onclick: runAutopilot }, "Run autopilot")))));
  };
  try { await refresh(false); } catch (error) { root.replaceChildren(empty("Status unavailable", error.message)); }
  state.onLive = () => refresh(false).catch(() => {});
  statusHashListener = () => { if (state.page !== "status") stopStatusTimer(); };
  window.addEventListener("hashchange", statusHashListener);
  statusTimer = setInterval(() => { if (state.page !== "status") { stopStatusTimer(); return; } refresh(true).catch(() => {}); }, 10000);
  return root;
};
