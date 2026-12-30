"use strict";
// Cloud & costs control plane. Uses mcIcon/mcTip/mcEmpty/mcId from the Email region of pages.js (loaded earlier).

const CLOUD_FIELDS = {
  supabase_storage: [["endpoint", "S3 endpoint", "url"], ["region", "Region (e.g. us-east-1)", "text"], ["bucket", "Bucket", "text"], ["access_key_id", "S3 access key ID", "password"], ["secret_access_key", "S3 secret access key", "password"]],
  r2: [["account_id", "Cloudflare account ID", "text"], ["bucket", "Bucket", "text"], ["access_key_id", "R2 access key ID", "password"], ["secret_access_key", "R2 secret access key", "password"]],
  resend: [["api_key", "Resend API key", "password"], ["from_address", "Verified from address", "email"]],
  sentry: [["dsn", "Sentry DSN", "password"]],
  supabase: [["project_url", "Project URL", "url"], ["anon_key", "Anon/public key", "password"]],
};
const CLOUD_ICON = { supabase_storage: "database", r2: "cloud", resend: "mail", sentry: "activity", supabase: "database" };

// Published free-plan caps restated from the provider catalog (cloud.py). A cap is rendered only while the
// backend allowance text still contains its `match` phrase, so a changed catalog never shows a stale number.
// These are plan limits, never usage.
const CLOUD_CAPS = {
  supabase_storage: [["File storage", "1 GB", "1 GB file storage"], ["Egress", "5 GB", "5 GB egress"],
    ["Per-file limit", "≈ 50 MB", "about 50 MB", "Approximate per-file size limit; verify in the Supabase dashboard."], ["Inactivity", "Pauses after 1 week", "pause after one week"]],
  r2: [["Standard storage", "10 GB-month", "10 GB-month"], ["Class A operations", "1M / month", "1 million Class A"], ["Class B operations", "10M / month", "10 million Class B"],
    ["Internet egress", "Free", "egress is free", "Infrequent Access storage has separate pricing."]],
  resend: [["Emails", "3,000 / month", "3,000 emails per month", "Daily and per-domain limits also apply; check the dashboard."]],
  sentry: [["Errors", "5,000", "5,000 errors"], ["Spans", "5M", "5 million spans", "Other event categories have separate quotas."]],
  supabase: [["Database", "500 MB", "500 MB database"], ["Egress", "5 GB", "5 GB egress"], ["Cached egress", "5 GB", "5 GB cached egress"],
    ["File storage", "1 GB", "1 GB file storage"], ["Active projects", "Up to 2", "up to 2 active projects"]],
};

function healthState(p) {
  if (!p.configured) return { cls: "off", label: "not configured" };
  if (p.last_health_ok == null) return { cls: "unk", label: "unchecked" };
  const stale = p.last_health_at && Date.now() - Date.parse(p.last_health_at) > 5 * 60000;
  if (!p.last_health_ok) return { cls: "bad", label: /paused/i.test(p.last_health_reason || "") ? "paused" : "broken" };
  return stale ? { cls: "unk", label: "healthy (stale)" } : { cls: "good", label: "healthy" };
}
function paintDot(el, p) {
  const s = healthState(p);
  el.className = `mc-dot ${s.cls}`; el.title = `${s.label}${p.last_health_reason ? ` · ${p.last_health_reason}` : ""}`;
  el.setAttribute("role", "img"); el.setAttribute("aria-label", `${p.name} ${s.label}`);
}
function cloudStatus(p) {
  if (p.enabled) return { label: "Enabled", cls: "good" };
  if (p.configured) return { label: "Disabled", cls: "" };
  return { label: "Not configured", cls: "off" };
}
const cloudPill = (s) => h("span", { class: `mc-pill ${s.cls}` }, h("span", { class: "mc-pill-dot", "aria-hidden": "true" }), s.label);
// Short, truthful summaries of the catalog's billing text; the full sentences are always shown beside them.
function billingFlags(p) {
  const card = /not verified/i.test(p.card) ? "Card requirement not verified" : /may be required/i.test(p.card) ? "Billing account may be required" : "Card terms: see details";
  const over = /caps apply/i.test(p.overage) ? "Free plan caps apply" : /billed/i.test(p.overage) ? "Overage billed at published rates"
    : /rejected|dropped|blocked/i.test(p.overage) ? "Over-quota usage may be blocked" : "Overage terms: see details";
  return [card, over];
}
function lastChecked(note) {
  const m = /last checked:\s*(.+)$/i.exec(note || "");
  return m ? { lead: note.slice(0, m.index).replace(/[;,\s]+$/, ""), value: m[1].trim() } : { lead: note || "", value: null };
}
const capsFor = (id, allowance) => (CLOUD_CAPS[id] || []).filter(([, , match]) => (allowance || "").toLowerCase().includes(match.toLowerCase()));

PAGES.cloud = async () => {
  if (state.user.role !== "admin") return mcEmpty("lock", "Administrator access required", "Cloud settings are restricted to administrators.");
  let status, deployment;
  try { [status, deployment] = await Promise.all([api("/api/admin/cloud"), api("/api/admin/cloud/deployment")]); }
  catch (e) {
    return h("div", { class: "mc-page" }, pageHead("Cloud & costs", "Optional providers are off by default. No paid service is enabled automatically."),
      h("div", { class: "card" }, mcEmpty("alert", "Could not load cloud settings", e.message, h("button", { class: "btn sm", onclick: () => refresh() }, mcIcon("refresh"), "Try again"))));
  }
  const providers = Object.entries(status.providers || {});
  const dots = {};
  const summary = h("div", { class: "mc-live", id: "cloud-live", "aria-live": "polite" });
  const paintAll = () => {
    for (const d of Object.values(dots)) paintDot(d.dot, d.p);
    summary.replaceChildren(h("span", { class: "mc-eyebrow" }, mcIcon("activity"), "Live service health"),
      h("div", { class: "mc-live-chips" }, Object.values(dots).map((d) => {
        const s = healthState(d.p), chip = h("span"); paintDot(chip, d.p);
        return h("span", { class: "mc-live-chip", title: d.p.last_health_reason || s.label }, chip, h("span", {}, d.p.name), h("span", { class: "mc-live-s" }, s.label));
      })), h("span", { class: "mc-hint" }, "Auto-refreshes every 30 s"));
  };
  const poll = async () => {
    if (!document.getElementById("cloud-live")) return clearInterval(timer);
    try {
      const r = await post("/api/admin/cloud/health-all", {});
      for (const [id, p] of Object.entries(r.providers)) if (dots[id]) dots[id].p = p;
      paintAll();
    } catch { /* keep last known state */ }
  };
  const timer = setInterval(poll, 30000);

  const providerCards = providers.map(([id, p]) => {
    const fieldsDef = CLOUD_FIELDS[id] || [];
    const inputs = Object.fromEntries(fieldsDef.map(([key, label, type]) => [key,
      h("input", { id: mcId(`mc-cf-${id}-${key}`), type, class: type === "password" ? "mc-mono" : null, autocomplete: type === "password" ? "new-password" : "off", spellcheck: "false",
        placeholder: type === "password" ? "Enter to set or rotate; never returned" : "", value: type === "password" ? "" : p.configuration?.[key] || "" })]));
    const save = async () => {
      const body = Object.fromEntries(fieldsDef.map(([key]) => [key, inputs[key].value]));
      const result = await act(() => put(`/api/admin/cloud/providers/${id}`, body), "Configuration saved. Secret values are stored in the Vault and will not be shown again.");
      if (result) refresh();
    };
    const test = async (sendTest = false) => {
      if (sendTest && !(await confirmBox("Send a sanitized Sentry test event to the configured project?", "Send test event"))) return;
      const r = await act(() => post(`/api/admin/cloud/providers/${id}/health`, sendTest ? { send_test_event: true, confirm: true } : {}), "Health check completed");
      if (r) refresh();
    };
    const changeEnabled = async () => {
      const enabling = !p.enabled;
      if (enabling && !(await confirmBox(`Enable ${p.name}? This permits CareerOS to use this provider when the related action is requested.`, "Enable provider"))) return;
      const r = await act(() => post(`/api/admin/cloud/providers/${id}/enabled`, { enabled: enabling }), enabling ? "Provider enabled" : "Provider disabled");
      if (r) refresh();
    };
    const sw = h("button", { type: "button", class: "mc-switch" + (p.enabled ? " on" : ""), role: "switch", "aria-checked": String(!!p.enabled), "aria-label": `${p.enabled ? "Disable" : "Enable"} ${p.name}`,
      title: status.kill_switch && !p.enabled ? "The global kill switch is active; clear it before enabling providers." : p.enabled ? "Disable provider" : "Enable provider",
      onclick: async () => { sw.disabled = true; sw.setAttribute("aria-busy", "true"); await changeEnabled(); sw.disabled = false; sw.removeAttribute("aria-busy"); } },
      h("span", { class: "mc-switch-k", "aria-hidden": "true" }));
    const dot = h("span"); dots[id] = { dot, p };
    paintDot(dot, p);
    const hs = healthState(p);
    const st = cloudStatus(p);
    const caps = capsFor(id, p.allowance);
    const [cardFlag, overFlag] = billingFlags(p);
    const checked = lastChecked(p.verification_note);

    const authPanel = id !== "supabase" ? null : (() => {
      const em = h("input", { type: "email", placeholder: "Supabase user email", autocomplete: "off" }), pw = h("input", { type: "password", class: "mc-mono", placeholder: "Password (not stored)", autocomplete: "new-password" });
      const out = h("p", { class: "mc-hint", "aria-live": "polite" }, "Uses the Project URL and anon key above, then Enable. New Supabase users get a local account automatically.");
      const signup = h("input", { type: "checkbox" }), admins = h("textarea", { rows: 2, class: "mc-mono", placeholder: "admin@example.com (one per line)", "aria-label": "Admin emails" });
      const accessState = h("span", { class: "mc-hint" }, "Loading access rules…");
      api("/api/admin/cloud/supabase-access").then((a) => { signup.checked = a.self_signup; admins.value = a.admin_emails.join("\n"); accessState.textContent = ""; })
        .catch((e) => { accessState.textContent = `Could not load access rules: ${e.message}`; });
      const access = h("div", { class: "mc-sub-sec" }, h("div", { class: "mc-eyebrow" }, "Who gets in, and with which role"), accessState,
        h("label", { class: "mc-check" }, signup, "Allow self sign-up (new accounts are Viewer = read-only)"),
        field("Admin emails (these get full admin access when they sign in)", admins),
        h("div", { class: "mc-actions" }, h("button", { class: "btn sm", onclick: async () => { await act(() => put("/api/admin/cloud/supabase-access", { self_signup: signup.checked, admin_emails: admins.value }), "Access rules saved"); } }, "Save access rules")),
        h("p", { class: "mc-hint" }, "Promote a user to Operator (can use the tools) or change any role on the Users page."));
      return h("details", { class: "mc-disclosure mc-subpanel" }, h("summary", {}, mcIcon("chevron", "mc-chev"), mcIcon("key"), "Supabase sign-in (Auth)",
          h("span", { class: `mc-pill ${p.enabled ? "good" : "off"}` }, h("span", { class: "mc-pill-dot", "aria-hidden": "true" }), p.enabled ? "Active" : "Not active")),
        h("div", { class: "mc-subpanel-body" },
          h("p", { class: "mc-hint" }, p.enabled ? "Active: the login page shows “Sign in with Supabase”." : "Not active yet: Save, Check health and Enable this card first."),
          h("div", { class: "grid g2" }, field("Test email", em), field("Test password", pw)),
          h("div", { class: "mc-actions" }, h("button", { class: "btn sm", onclick: async () => {
            const r = await act(() => post("/api/admin/cloud/supabase-auth-test", { email: em.value, password: pw.value }));
            if (r) { out.textContent = (r.ok ? "OK: " : "Not ready: ") + r.reason; pw.value = ""; }
          } }, "Test Supabase sign-in")), out, access));
    })();

    const secretKey = (key) => key.includes("key") || key === "dsn" || key === "secret_access_key";
    return h("article", { class: "card mc-pc" + (p.enabled ? " is-on" : ""), "aria-labelledby": `mc-pc-${id}` },
      h("header", { class: "mc-pc-head" },
        h("span", { class: "mc-pc-icon" }, mcIcon(CLOUD_ICON[id] || "cloud")),
        h("div", { class: "mc-pc-title" }, h("h3", { id: `mc-pc-${id}` }, p.name), h("p", { class: "mc-sub" }, `${p.kind} · ${p.purpose}`)),
        h("div", { class: "mc-pc-ctl" }, cloudPill(st), sw)),
      h("div", { class: "mc-pc-meta" },
        h("span", { class: "mc-meta-i" }, dot, `Health: ${hs.label}`),
        h("span", { class: "mc-meta-i" }, h("span", { class: "mc-badge mono-badge" }, `Free-tier classification: ${p.classification}`),
          mcTip("Free-tier classification recorded in the CareerOS provider catalog. It is not a live check of your account.", "About the free-tier classification")),
        extLink(p.pricing_url, "Official pricing")),
      h("section", { class: "mc-caps", "aria-label": `${p.name} free-plan caps` },
        h("div", { class: "mc-caps-h" }, h("span", { class: "mc-eyebrow" }, "Free-plan caps"),
          mcTip("Published plan limits from the provider catalog, not your usage. CareerOS does not read usage totals; the provider dashboard is the source of truth.", "About free-plan caps")),
        caps.length ? h("dl", { class: "mc-caps-grid" }, caps.map(([label, value, , note]) => h("div", { class: "mc-cap" },
          h("dt", {}, label, note ? mcTip(note, `${label} caveat`) : null), h("dd", {}, value)))) : null,
        h("p", { class: "mc-caps-note" }, p.allowance)),
      h("div", { class: "mc-risk", role: "note" },
        h("div", { class: "mc-risk-h" }, mcIcon("alert"), h("b", {}, "Billing risk"), h("span", { class: "mc-risk-flags" }, h("span", { class: "mc-flag" }, cardFlag), h("span", { class: "mc-flag" }, overFlag))),
        h("dl", { class: "mc-risk-d" }, h("dt", {}, "Card"), h("dd", {}, p.card), h("dt", {}, "Past quota"), h("dd", {}, p.overage))),
      h("div", { class: "mc-verify" }, h("span", {}, checked.lead || "Verify manually"),
        h("span", { class: "mc-stamp" }, "Last checked: ", checked.value || "Not verified")),
      h("details", { class: "mc-disclosure mc-creds", open: !p.configured }, h("summary", {}, mcIcon("chevron", "mc-chev"), mcIcon("key"), "Configuration & credentials"),
        h("div", { class: "grid g2 mc-cfields" }, fieldsDef.map(([key, label]) => h("div", {},
          h("label", { class: "f", for: inputs[key].id }, label, secretKey(key) ? h("span", { class: "mc-wo" }, mcIcon("lock"), "secret, write-only") : null), inputs[key]))),
        h("div", { class: "mc-actions" }, h("button", { class: "btn pri", onclick: save }, "Save configuration"),
          h("button", { class: "btn", onclick: () => test(false) }, mcIcon("activity"), "Check health"),
          id === "sentry" ? h("button", { class: "btn", onclick: () => test(true) }, "Send test event") : null)),
      h("footer", { class: "mc-pc-foot" },
        h("span", {}, p.last_health_at ? `Last health check ${ago(p.last_health_at)}: ${p.last_health_ok ? "healthy" : "failed"}${p.last_health_reason ? ` · ${p.last_health_reason}` : ""}` : "No health check recorded."),
        h("span", { class: "mc-meta-i" }, `Usage: ${p.usage}`, mcTip("No service usage totals are fabricated. Provider dashboards remain the source of truth for quotas and charges.", "About usage"))),
      authPanel);
  });
  paintAll(); setTimeout(poll, 800);

  const enabledCount = providers.filter(([, p]) => p.enabled).length;
  const killed = !!status.kill_switch;
  const ksState = killed ? { cls: "bad", title: "Kill switch active", sub: "All cloud providers are blocked and their enable toggles were cleared. Clearing the kill switch keeps providers disabled; re-enable them individually." }
    : enabledCount ? { cls: "warn", title: `${enabledCount} provider${enabledCount === 1 ? "" : "s"} enabled`, sub: "Disabling all cloud turns off every provider now and clears all provider enable toggles. Re-enable providers individually." }
      : { cls: "good", title: "All optional providers disabled", sub: "Disabling all cloud turns off every provider now and clears all provider enable toggles. Re-enable providers individually." };
  let armTimer = null;
  const ksLabel = killed ? "Clear kill switch" : "Disable all cloud";
  const ksBtn = h("button", { type: "button", class: "btn mc-danger" + (killed ? " is-killed" : ""), "aria-live": "polite", onclick: async () => {
    const disable = !killed;
    if (disable && !ksBtn.classList.contains("armed")) {
      ksBtn.classList.add("armed"); ksBtn.replaceChildren(mcIcon("alert"), "Confirm? Click again");
      armTimer = setTimeout(() => { ksBtn.classList.remove("armed"); ksBtn.replaceChildren(mcIcon("power"), ksLabel); }, 4000);
      return;
    }
    clearTimeout(armTimer); ksBtn.classList.remove("armed"); ksBtn.replaceChildren(mcIcon("power"), ksLabel);
    if (disable && !(await confirmBox("Disable all cloud providers now? Their enabled toggles will also be cleared.", "Disable all", true))) return;
    ksBtn.disabled = true;
    const r = await act(() => post("/api/admin/cloud/kill-switch", { disabled: disable }), disable ? "All cloud providers disabled" : "Kill switch cleared; providers remain disabled");
    ksBtn.disabled = false;
    if (r) refresh();
  } }, mcIcon("power"), ksLabel);
  const killBar = h("section", { class: `mc-kill ${ksState.cls}`, "aria-label": "Global cloud kill switch" },
    h("span", { class: "mc-kill-icon" }, mcIcon(killed ? "alert" : enabledCount ? "cloud" : "checkCircle")),
    h("div", { class: "mc-kill-main" },
      h("div", { class: "mc-kill-title" }, h("span", { class: "mc-eyebrow" }, "Global cloud kill switch"), h("b", {}, ksState.title),
        h("span", { class: "mc-badge info" }, mcIcon("shield"), "No fabricated usage"),
        mcTip("No service usage totals are fabricated. Provider dashboards remain the source of truth for quotas and charges. No paid service is enabled automatically.", "About cloud cost data")),
      h("p", { class: "mc-sub" }, ksState.sub)),
    ksBtn);

  const to = h("input", { type: "email", placeholder: "Recipient email", "aria-label": "Send test email to" });
  const last = deployment.last_backup;
  const spec = (k, v, mono = true) => h("div", { class: "mc-spec" }, h("dt", {}, k), h("dd", { class: mono ? "mc-num" : null }, v));
  return h("div", { class: "mc-page mc-cloud" },
    pageHead("Cloud & costs", "Optional providers are off by default. No paid service is enabled automatically."),
    killBar,
    summary,
    providers.length ? h("div", { class: "mc-pc-grid" }, providerCards) : h("div", { class: "card" }, mcEmpty("cloud", "No cloud providers defined", "The provider catalog returned no entries.")),
    h("div", { class: "mc-cloud-lower" },
      h("section", { class: "card mc-ext" }, h("h3", {}, mcIcon("send"), "External actions", h("span", { class: "mc-badge" }, "confirmation required")),
        h("p", { class: "mc-hint" }, "System email is not wired to Resend. This page exposes only an administrator-requested test email."),
        h("div", { class: "mc-inline-form" }, h("label", { class: "f" }, "Send test email to"), h("div", { class: "mc-ext-row" }, to, h("button", { class: "btn pri", onclick: async () => {
          if (!to.value || !(await confirmBox(`Send a test email to ${to.value}?`, "Send email"))) return;
          await act(() => post("/api/admin/cloud/send-test-email", { to: to.value, confirm: true }), "Email request accepted by provider");
        } }, "Send test email"))),
        h("div", { class: "mc-ext-sep" }),
        h("div", { class: "mc-ext-row" }, h("div", {}, h("b", {}, "Offsite backup"), h("p", { class: "mc-hint" }, "Uploads the latest local database backup to your enabled offsite storage. The backup includes unencrypted application data.")),
          h("button", { class: "btn", onclick: async () => {
            if (!(await confirmBox("Upload the latest local database backup to your enabled offsite storage (Supabase Storage or Cloudflare R2)? The backup includes unencrypted application data.", "Upload backup"))) return;
            const r = await act(() => post("/api/admin/cloud/upload-latest-backup", { confirm: true }), "Backup uploaded to offsite storage"); if (r) refresh();
          } }, mcIcon("cloud"), "Upload latest backup to offsite storage"))),
      h("section", { class: "card mc-deploy" }, h("h3", {}, mcIcon("server"), "Deployment status"),
        h("dl", { class: "mc-spec-grid" },
          spec("App version", deployment.version), spec("Uptime", `${deployment.uptime_seconds} seconds`),
          spec("Database size", deployment.database_bytes == null ? "unavailable" : `${deployment.database_bytes} bytes`),
          spec("Worker", h("span", { class: `mc-pill ${deployment.worker?.alive ? "good" : "bad"}` }, h("span", { class: "mc-pill-dot", "aria-hidden": "true" }), deployment.worker?.alive ? "alive" : "not alive"), false),
          spec("Secure cookies", deployment.secure_cookies ? "on" : "off"),
          spec("Redirect base HTTPS", deployment.redirect_base_https ? "yes" : "no")),
        h("div", { class: "mc-spec mc-spec-wide" }, h("dt", {}, "Last backup"), h("dd", { class: "mc-num" }, last ? `${last.name} · ${ago(last.at)} · ${last.bytes} bytes · local ${last.local_result} · R2 ${last.r2_result}` : "none recorded")))),
    h("div", { class: "mc-note warn mc-pg" }, mcIcon("alert"), h("span", {}, status.postgres_note)));
};
