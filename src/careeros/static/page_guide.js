"use strict";
// "Guide": a plain-language, illustrated manual for admins and users. Pure client-side content; no network calls and no stored secrets.
// Progress ticks are kept in this browser only (localStorage "careeros.guide.v1").
(() => {
  const KEY = "careeros.guide.v1";
  const loadDone = () => { try { const v = JSON.parse(localStorage.getItem(KEY) || "[]"); return new Set(Array.isArray(v) ? v.filter((x) => typeof x === "string").slice(0, 200) : []); } catch { return new Set(); } };
  const saveDone = (s) => { try { localStorage.setItem(KEY, JSON.stringify([...s])); } catch { /* storage blocked: ticks last for this tab only */ } };

  // ---- tiny "screenshots": real-looking widgets drawn with the app's own styles, so they always match the current theme ----
  const mb = (label, kind = "") => h("span", { class: "gd-mb " + kind }, label);
  const mchip = (label, on) => h("span", { class: "gd-chip" + (on ? " on" : "") }, label);
  const mfield = (label, value) => h("div", { class: "gd-f" }, h("div", { class: "gd-fl" }, label), h("div", { class: "gd-fv" }, value));
  const mwin = (title, ...body) => h("div", { class: "gd-win", "aria-hidden": "true" }, h("div", { class: "gd-wh" }, h("i"), h("i"), h("i"), h("b", {}, title)), h("div", { class: "gd-wb" }, ...body));
  const mrow = (...kids) => h("div", { class: "gd-mrow" }, ...kids);
  const callout = (n, text) => h("div", { class: "gd-co" }, h("b", {}, n), h("span", {}, text));

  const VIS = {
    signin: () => mwin("CareerOS · Sign in", h("div", { class: "seg" }, h("button", { class: "on", type: "button", tabindex: "-1" }, "User"), h("button", { type: "button", tabindex: "-1" }, "Admin")), mfield("Username", "your-name"), mfield("Password", "••••••••••"), mrow(mb("Sign in", "pri"))),
    login: () => mwin("CareerOS · Create the admin account", mfield("Username", "your-name"), mfield("Password", "••••••••••"), mrow(mb("Create account", "pri"))),
    cloud: () => mwin("Cloud", mrow(h("span", { class: "tag good" }, "Cloud · Production"), h("span", { class: "tag" }, "Database 306 MB / 500 MB")), h("div", { class: "gd-bar" }, h("i", { style: "width:61%" }))),
    ai: () => mwin("AI & APIs", mfield("Provider", "Gemini"), mfield("API key", "•••••••••••• (hidden)"), mrow(mb("Save", "pri"), mb("Test"), h("span", { class: "tag good" }, "ready"))),
    oauth: () => mwin("Email · Connect", h("div", { class: "seg" }, h("button", { class: "on", type: "button", tabindex: "-1" }, "OAuth"), h("button", { type: "button", tabindex: "-1" }, "App password")), mrow(mb("Connect Gmail", "pri"), mb("Connect Outlook"))),
    sources: () => mwin("Sources", mrow(h("span", { class: "tag good" }, "Greenhouse · on"), h("span", { class: "tag good" }, "Lever · on"), h("span", { class: "tag" }, "Custom site · off")), mrow(mb("Add source", "pri"), mb("Import catalog"))),
    users: () => mwin("Users", mrow(h("b", {}, "asha"), h("span", { class: "tag" }, "operator")), mrow(h("b", {}, "ravi"), h("span", { class: "tag" }, "viewer")), mrow(mb("Add user", "pri"))),
    backups: () => mwin("Backups", mrow(mb("Create backup", "pri"), h("span", { class: "mute small" }, "Safe copy of all data · never deletes anything"))),
    status: () => mwin("Live status", mrow(h("span", { class: "tag good" }, "Idle"), h("span", { class: "gd-num" }, "Workers online 2/2"), h("span", { class: "gd-num" }, "Queued 0")), mrow(mb("Pause"), mb("Open queue"))),
    facts: () => mwin("Profile & facts", mrow(h("span", { class: "tag good" }, "verified"), h("span", {}, "5 years of Python")), mrow(h("span", { class: "tag warn" }, "needs check"), h("span", {}, "Led a team of 8")), mrow(mb("Upload resume", "pri"), mb("Verify"))),
    prefs: () => mwin("Preferences", mfield("Target role", "Backend Engineer"), mfield("Location", "India · Remote"), mfield("Salary floor", "₹ 18,00,000 / year")),
    hunt: () => mwin("Job hunt", h("div", { class: "gd-chips" }, mchip("Python", 1), mchip("FastAPI", 1), mchip("Remote", 1), mchip("India")), mrow(mb("Search", "pri"))),
    jobs: () => mwin("Jobs", h("div", { class: "gd-split" }, h("div", { class: "gd-list" }, mrow(h("b", {}, "Backend Engineer"), h("span", { class: "gd-score" }, "86")), mrow(h("span", { class: "mute small" }, "Data Engineer"), h("span", { class: "gd-score lo" }, "61"))),
      h("div", { class: "gd-detail" }, h("b", {}, "Why 86?"), h("div", { class: "gd-bar" }, h("i", { style: "width:86%" })), mrow(mb("Approve", "pri"), mb("Skip"))))),
    studio: () => mwin("Resume Studio", h("div", { class: "gd-diff" }, h("div", { class: "del" }, "− Built web services"), h("div", { class: "add" }, "+ Built FastAPI services handling 2M requests/day"))),
    inbox: () => mwin("Approvals", mrow(h("b", {}, "Backend Engineer · Acme"), h("span", { class: "tag warn" }, "awaiting you")), mrow(mb("A Approve", "pri"), mb("E Edit"), mb("R Reject"), mb("S Skip"))),
    outreach: () => mwin("Outreach · Preview", h("div", { class: "gd-mail" }, "To: recruiter@example.com", h("br"), "Hi Priya, I saw the Backend role…"), mrow(mb("Send after approval", "pri"), h("span", { class: "mute small" }, "Daily cap 5"))),
    pipeline: () => mwin("Pipeline", mrow(mchip("Shortlisted", 1), mchip("Approved"), mchip("Submitted"), mchip("Interview"))),
    look: () => mwin("Appearance & device", mrow(mchip("Light"), mchip("Dark", 1), mchip("Indigo", 1), mchip("Teal")), mrow(mb("Reset to defaults"))),
  };

  // ---- the step-by-step journeys ----
  // where = route id the "Open" button jumps to. who: "admin" | "user".
  const ADMIN = [
    { id: "a1", t: "Create the admin account", where: null, vis: "login", plain: "The very first time you open CareerOS it asks you to make an account. Whoever makes it becomes the Admin, the boss of the workspace.",
      do: ["Type a username and a long password you can remember.", "Click Create account.", "Write the password somewhere safe. Nobody can read it back for you."], tip: "Never share the admin password in chat or email." },
    { id: "a2", t: "Check where it is running", where: "cloud", vis: "cloud", plain: "The Cloud page tells you if the app is Local (on your computer) or Cloud · Production (on the internet), and how full the database is.",
      do: ["Open Cloud from the left menu (Admin section).", "Look at the label and the storage bar. If the bar is nearly full, old jobs can be archived.", "The sidebar shows the same label, so you can trust it."], tip: "Green means good, amber means look soon, red means act now." },
    { id: "a3", t: "Add an AI key (optional)", where: "ai", vis: "ai", plain: "AI writes tailored resumes and cover letters. It is optional: job search and scoring work without it.",
      do: ["Open AI & APIs.", "Pick a provider, paste its API key, click Save.", "Click Test. You should see ready."], tip: "Keys are stored hidden in the Vault and are never shown again." },
    { id: "a4", t: "Register mail, GitHub and LinkedIn sign-in (optional)", where: "mail", vis: "oauth", plain: "To let users connect their own mailbox with one click, the admin registers the app once with Google, Microsoft, GitHub or LinkedIn and pastes the public client ID.",
      do: ["Open Email, GitHub or LinkedIn and expand 'Set up OAuth app (one-time, admin)'.", "Copy the redirect address shown with the Copy button into the provider's website.", "Paste the client ID back here and Save."], tip: "The redirect address must match this site's real address exactly. If a page warns about a host mismatch, fix CAREEROS_MAIL_REDIRECT_BASE." },
    { id: "a5", t: "Choose job sources", where: "sources", vis: "sources", plain: "Sources are the websites and job boards CareerOS reads. The app checks them every few hours (6 h by default on the cloud) to stay cheap and polite.",
      do: ["Open Sources.", "Switch sources on or off. Failing ones back off automatically and are retried later.", "Admins can import a catalog of company boards within the storage limit."], tip: "More sources is not better. A few good ones beat hundreds of broken ones." },
    { id: "a6", t: "Add people and set roles", where: "users", vis: "users", plain: "Each person gets a private workspace. Viewer = read only, Operator = can work, Admin = everything.",
      do: ["Open Users and click Add user.", "Choose a role.", "Use 'view as' to help someone. It is read-only and recorded in the audit log."], tip: "Give the lowest role that does the job." },
    { id: "a7", t: "Protect your data", where: "backups", vis: "backups", plain: "Backups are safe copies. The Audit log lists who did what and when.",
      do: ["Open Backups and click Create backup before big changes.", "Open Audit log to review activity."], tip: "CareerOS never deletes your data on its own. It only marks old jobs as stale." },
    { id: "a8", t: "Watch the health of the system", where: "status", vis: "status", plain: "Live status is the control room: are workers alive, is the queue moving, did anything fail, and how much of the free quota is used.",
      do: ["Open Live status.", "'Paused' means a person (or autopilot) paused the queue. Click Resume to continue.", "If something failed, open the failure list and click Retry."], tip: "Worker online comes from a real heartbeat, not a guess." },
  ];
  const USER = [
    { id: "u1", t: "Sign in", where: null, vis: "signin", plain: "Use the account your admin made for you, or create one if sign-up is on. On the sign-in screen choose the User tab.", do: ["Enter username and password.", "Click Sign in."], tip: "New accounts start as Viewer. Ask the admin for Operator if you need to make changes." },
    { id: "u2", t: "Add your resume and verify your facts", where: "profile", vis: "facts", plain: "Facts are true things about you: skills, jobs, degrees. CareerOS only uses facts you have verified, so it can never invent experience for you.",
      do: ["Open Profile & facts.", "Upload your resume or add facts by hand.", "Check each fact. Verified ones turn green."], tip: "Fix or delete wrong facts now. Everything later is built on them." },
    { id: "u3", t: "Say what you want", where: "prefs", vis: "prefs", plain: "Tell CareerOS your target role, where you can work, and the lowest salary you accept. These are hard rules: a job in the wrong place never gets a high score.",
      do: ["Open Preferences.", "Fill in role, location (for example India or Remote) and salary floor.", "Add companies or sites you never want to hear from (blocklist)."], tip: "You can change this any time. Scores update." },
    { id: "u4", t: "Find jobs", where: "hunt", vis: "hunt", plain: "Job hunt is a precise search. Type skills or companies and press Enter to make chips.",
      do: ["Open Job hunt.", "Add chips for skills, companies, role and location.", "Click Search."], tip: "Everything here only searches. Nothing is applied for yet." },
    { id: "u5", t: "Read the matches", where: "jobs", vis: "jobs", plain: "Jobs shows a list on the left and details on the right. The score ring explains itself: skills, experience, location, salary and freshness.",
      do: ["Use the filter chips and Saved views to narrow the list.", "Click a job to see its Match breakdown and missing skills.", "Click Approve to prepare an application, or Skip."], tip: "Long lists are paged, so the page stays fast even with thousands of jobs." },
    { id: "u6", t: "Tailor your resume", where: "studio", vis: "studio", plain: "Resume Studio rewrites your resume for one job. Red lines are removed, green lines are added. Only verified facts are used.",
      do: ["Open Resume Studio.", "Pick a job and look at the difference.", "Edit anything you do not like."], tip: "The AI is optional. You can always edit by hand." },
    { id: "u7", t: "Approve (the most important step)", where: "inbox", vis: "inbox", plain: "Approvals is your review deck. Nothing is ever sent or submitted until you approve it. One company gets at most one active application.",
      do: ["Open Approvals.", "Press A to approve, E to edit, R to reject, S to skip. J and K move between cards.", "Approve your first 3 to finish the starter checklist."], tip: "Clicking a button on a website is never treated as proof of submission. You confirm it." },
    { id: "u8", t: "Connect a mailbox and reach out (optional)", where: "mail", vis: "outreach", plain: "Connect your email to send polite notes to recruiters. Outreach shows a preview, respects a daily limit, and skips anyone on the do-not-contact list.",
      do: ["Open Email and click Connect (OAuth) or use an App password.", "Open Outreach. If it says 'Mailbox not connected', click Set up email to jump straight to Email.", "Check the preview and click Send."], tip: "Nothing is sent until you press Send yourself, and the preview shows exactly what will go out." },
    { id: "u9", t: "Track everything", where: "pipeline", vis: "pipeline", plain: "Pipeline shows each application as a card moving from Shortlisted to Interview.", do: ["Open Pipeline.", "Click a card and choose the next stage as things happen.", "Check Command center for your priorities."], tip: "Command center keeps real numbers: Discovered, Matched, Ready to approve, Submitted, Interview." },
    { id: "u10", t: "Make it yours", where: "mysettings", vis: "look", plain: "Appearance & device sets dark mode, accent colour, text size, menu order and what Command center shows. It follows your account to any device.", do: ["Open Appearance & device.", "Change anything. It saves instantly.", "Use Reset if you want the defaults back."], tip: "Turn on Mask sign-in name before sharing screenshots." },
  ];

  // ---- reference: every page ----
  const PAGES_REF = [
    ["home", "Command center", "Your daily summary: what needs you first, 4 key numbers, best matches, setup checklist.", "Review and Approve on a match; checklist links."],
    ["hunt", "Job hunt", "Build a precise search with chips.", "Search; chips for skills, companies, location."],
    ["inbox", "Approvals", "Review deck. Nothing leaves without you.", "Approve (A), Edit (E), Reject (R), Skip (S), next/previous (J/K)."],
    ["mail", "Email", "Connect a mailbox and see sync health.", "OAuth or App password tabs; Connect; Copy."],
    ["outreach", "Outreach", "Write and preview messages to recruiters.", "Preview, Send after approval; daily cap; do-not-contact list."],
    ["copilot", "AI Copilot", "Ask questions in plain words about your jobs and next steps.", "Ask box; answers use the same job list as the Jobs page."],
    ["status", "Live status", "Workers, queue, failures, AI health, quota.", "Pause / Resume, Open queue, Retry, Refresh."],
    ["github", "GitHub", "Connect GitHub to show projects as evidence.", "Connect; Copy; OAuth or token."],
    ["linkedin", "LinkedIn", "Connect LinkedIn profile data you allow.", "Connect; step cards."],
    ["jobs", "Jobs", "Searchable, paged list with a detail pane.", "Filter chips, Saved views, Approve, Skip."],
    ["pipeline", "Pipeline", "Board of applications by stage.", "Click a card, then pick the next stage."],
    ["profile", "Profile & facts", "Your verified facts.", "Upload resume, add fact, Verify."],
    ["prefs", "Preferences", "Role, location, salary, blocklist.", "Save."],
    ["studio", "Resume Studio", "Tailored resume with a visible diff.", "Edit, accept changes."],
    ["resumes", "Resumes", "All resume versions.", "Download, set default."],
    ["mysettings", "Appearance & device", "Theme, colour, layout, shortcuts.", "Toggles; Reset."],
    ["sources", "Sources", "Where jobs come from.", "Add, on/off, import catalog (admin)."],
    ["queue", "Queue & schedules", "Background work and when it runs.", "Retry, Pause, schedule."],
    ["integrations", "Integrations", "Other tools connected to CareerOS.", "Connect, Test."],
    ["credentials", "Vault", "Hidden storage for keys. Values are never shown.", "Add, Replace."],
    ["cloud", "Cloud", "Where it runs and storage use. (Admin)", "Settings for cloud services."],
    ["ai", "AI & APIs", "AI providers and job-source API keys. (Admin)", "Save, Test, reorder fallback."],
    ["data", "Data browser", "Read-only look at tables. (Admin)", "Pick a table."],
    ["sql", "SQL console", "Advanced read queries. (Admin)", "Run. Use with care."],
    ["users", "Users", "People and roles. (Admin)", "Add user, change role, View as."],
    ["settings", "Settings", "Workspace-wide options. (Admin)", "Save."],
    ["audit", "Audit log", "Who did what. (Admin)", "Filter."],
    ["backups", "Backups", "Safe copies of your data. (Admin)", "Create, download."],
  ];

  const WORDS = [
    ["Fact", "One true thing about you (a skill, job or degree). Verified facts are the only ones used."],
    ["Match score", "0 to 100. It is split into skills, experience, location, salary and freshness so you see why."],
    ["Hard rule", "A must-have, such as location. Breaking it caps the score; it can never be 100."],
    ["Source", "A job board or company careers page CareerOS reads."],
    ["Sweep", "One round of checking all sources. Runs every few hours, not every second."],
    ["Worker", "A helper running in the background. 'Online' means it sent a heartbeat recently."],
    ["Queue", "The to-do line for background work. Paused means someone paused it on purpose."],
    ["Autopilot", "Optional automation for finding and preparing work. It still stops for your approval."],
    ["Approval", "Your yes. Without it nothing is sent or submitted."],
    ["Daily cap", "A limit on how many messages or applications can go out per day."],
    ["Do-not-contact list", "Domains or people CareerOS must never message."],
    ["OAuth", "Signing in through Google, Microsoft, GitHub or LinkedIn without giving CareerOS your password."],
    ["App password", "A special password made just for one app, used when OAuth is not available."],
  ];

  const SHORT = [
    [[MOD_KEY], "Command palette: jump anywhere, approve top matches, pause autopilot, add a job link"],
    [["?"], "Open the shortcut cheat sheet"],
    [["g", "h"], "Go to Command center"], [["g", "j"], "Go to Jobs"], [["g", "i"], "Go to Approvals"], [["g", "p"], "Go to Pipeline"], [["g", "r"], "Go to Resumes"], [["g", "a"], "Go to Appearance & device"],
    [["A"], "Approvals: approve"], [["E"], "Approvals: edit"], [["R"], "Approvals: reject"], [["S"], "Approvals: skip"], [["J"], "Approvals: next card"], [["K"], "Approvals: previous card"],
    [["Esc"], "Close a dialog or the menu"],
  ];

  const LAYOUT_PARTS = [
    ["1", "Left menu", "Every page. On a phone or small window it opens with the menu button."],
    ["2", "Environment label", "Says Local or Cloud · Production so you know where you are."],
    ["3", "Search / Ctrl K", "Type to jump to a page or action."],
    ["4", "Moon / sun", "Switch between dark and light."],
    ["5", "Page area", "The page you picked. Main buttons are top right."],
    ["6", "Badge", "A number next to Approvals means that many items wait for you."],
  ];

  const JOURNEY = [["Sign in", "u1"], ["Facts", "u2"], ["Goals", "u3"], ["Find", "u4"], ["Match", "u5"], ["Tailor", "u6"], ["Approve", "u7"], ["Track", "u9"]];

  PAGES.guide = async () => {
    const role = state.user.role, isAdmin = role === "admin";
    const done = loadDone();
    let tab = isAdmin ? "admin" : "user", q = "";
    const body = h("div", { class: "gd-body" });
    const tabs = [["start", "Start here"], ["user", "User setup"], ["admin", "Admin setup"], ["pages", "Every page"], ["keys", "Shortcuts"], ["words", "Word list"]];
    const seg = h("div", { class: "seg gd-tabs", role: "tablist", "aria-label": "Guide sections" });
    const progress = (list) => `${list.filter((s) => done.has(s.id)).length} of ${list.length} steps done`;

    const stepCard = (s, n, list) => {
      const isDone = done.has(s.id);
      const card = h("article", { class: "card gd-step" + (isDone ? " done" : ""), id: "gd-" + s.id },
        h("div", { class: "gd-sh" }, h("span", { class: "gd-n" }, String(n)), h("h3", {}, s.t),
          h("label", { class: "gd-chk" }, h("input", { type: "checkbox", checked: isDone, onchange: (e) => { if (e.target.checked) done.add(s.id); else done.delete(s.id); saveDone(done); card.classList.toggle("done", e.target.checked); card.closest(".gd-body").querySelector(".gd-prog").textContent = progress(list); } }), h("span", {}, "Done"))),
        h("div", { class: "gd-cols" },
          h("div", {}, h("p", { class: "gd-plain" }, s.plain), h("ol", { class: "gd-do" }, s.do.map((x) => h("li", {}, x))),
            h("div", { class: "gd-tip" }, icon("spark"), h("span", {}, s.tip)),
            s.where && TITLES[s.where] ? h("button", { class: "btn pri sm", type: "button", onclick: () => go(s.where) }, "Open " + TITLES[s.where], icon("arrowR")) : null),
          h("div", { class: "gd-vis" }, VIS[s.vis](), h("div", { class: "gd-cap" }, "What you will see (example)"))));
      return card;
    };

    const journey = () => h("div", { class: "card gd-journey", role: "list", "aria-label": "Your path from zero to first application" },
      JOURNEY.map(([label, id], i) => [h("a", { class: "gd-jn" + (done.has(id) ? " done" : ""), role: "listitem", href: "#guide", onclick: (e) => { e.preventDefault(); tab = "user"; paint(); setTimeout(() => document.getElementById("gd-" + id)?.scrollIntoView({ behavior: "smooth", block: "start" }), 30); } },
        h("span", { class: "gd-n" }, String(i + 1)), h("span", {}, label)), i < JOURNEY.length - 1 ? h("span", { class: "gd-arrow", "aria-hidden": "true" }, icon("chevR")) : null]));

    const layout = () => h("div", { class: "card" }, h("h3", { style: "margin:0 0 4px" }, "The screen, in 6 pieces"), h("p", { class: "mute" }, "Every page uses the same frame, so once you know it you know the whole app."),
      h("div", { class: "gd-cols" },
        h("div", { class: "gd-frame", "aria-hidden": "true" },
          h("div", { class: "gd-fs" }, h("i", {}), h("i", {}), h("i", {}), h("i", {}), h("em", { class: "pin p1" }, "1"), h("em", { class: "pin p6" }, "6")),
          h("div", { class: "gd-fm" }, h("div", { class: "gd-ft" }, h("span", { class: "gd-fe" }, "Cloud · Production", h("em", { class: "pin p2" }, "2")), h("span", { class: "gd-fsr" }, "Search  Ctrl K", h("em", { class: "pin p3" }, "3")), h("span", { class: "gd-fmoon" }, "☾", h("em", { class: "pin p4" }, "4"))),
            h("div", { class: "gd-fp" }, h("div", {}), h("div", {}), h("em", { class: "pin p5" }, "5")))),
        h("div", { class: "gd-cos" }, LAYOUT_PARTS.map(([n, t, d]) => callout(n, `${t}: ${d}`)))));

    const safety = () => h("div", { class: "card gd-safe" }, icon("shield"), h("div", {},
      h("h3", { style: "margin:0 0 4px" }, "Three promises"),
      h("ul", { class: "gd-do plain" },
        h("li", {}, h("b", {}, "You approve everything."), " No email or application leaves without your yes."),
        h("li", {}, h("b", {}, "Only true facts."), " Resumes use facts you verified. Nothing is invented."),
        h("li", {}, h("b", {}, "Your data stays yours."), " Nothing is deleted automatically. Old jobs are only marked stale."))));

    const start = () => [
      h("div", { class: "card gd-hero" }, h("div", {}, h("h2", {}, "CareerOS in one minute"), h("p", {}, "CareerOS is your personal job-search helper. It finds jobs, scores how well each fits you, writes a tailored resume, and then asks you before doing anything. You are always in charge."),
        h("div", { class: "row", style: "gap:8px;flex-wrap:wrap" }, h("button", { class: "btn pri", type: "button", onclick: () => { tab = "user"; paint(); } }, "I am a user: start setup"), h("button", { class: "btn", type: "button", onclick: () => { tab = "admin"; paint(); } }, "I am the admin: start setup")))),
      h("h3", { class: "gd-h" }, "The whole journey"), journey(),
      h("h3", { class: "gd-h" }, "What CareerOS can do"),
      h("div", { class: "gd-feat" }, [["hunt", "Finds jobs", "Reads job boards on a calm schedule and removes duplicates."], ["target", "Scores fit", "Respects your location, salary and skills. Shows why."], ["studio", "Tailors resumes", "Rewrites for each job using only your verified facts."],
        ["inbox", "Asks first", "Approvals deck with one-key shortcuts."], ["outreach", "Reaches out", "Previewed messages, daily cap, do-not-contact list."], ["status", "Stays healthy", "Live status, retries, cost guardrails."]].map(([i, t, d]) => h("div", { class: "card gd-f1" }, icon(i), h("b", {}, t), h("span", {}, d)))),
      h("h3", { class: "gd-h" }, "Find your way around"), layout(), safety(),
    ];

    const steps = (list, title, intro) => [h("div", { class: "gd-intro" }, h("h2", {}, title), h("p", {}, intro), h("div", { class: "tag gd-prog" }, progress(list))),
      !isAdmin && list === ADMIN ? h("p", { class: "mc-note warn" }, "You are not an admin, so some of these pages are hidden for you. Read along so you know what your admin does.") : null,
      list.map((s, i) => stepCard(s, i + 1, list))];

    const pagesRef = () => {
      const ql = q.trim().toLowerCase();
      const rows = PAGES_REF.filter(([id, t, d, b]) => (isAdmin || !Prefs.ADMIN_PAGES.includes(id)) && (!ql || `${t} ${d} ${b}`.toLowerCase().includes(ql)));
      return [h("div", { class: "gd-intro" }, h("h2", {}, "Every page, every button"), h("p", {}, "Click a page name to open it."),
        h("input", { type: "search", class: "gd-q", placeholder: "Search pages or buttons…", value: q, "aria-label": "Search the guide", oninput: (e) => { q = e.target.value; const pos = e.target.selectionStart; paint(); const el = body.querySelector(".gd-q"); el.focus(); el.setSelectionRange(pos, pos); } })),
        rows.length ? h("div", { class: "gd-pg" }, rows.map(([id, t, d, b]) => h("div", { class: "card gd-p" }, h("div", { class: "gd-ph" }, icon(id), h("a", { href: "#" + id, onclick: (e) => { e.preventDefault(); go(id); } }, t)), h("p", {}, d), h("div", { class: "gd-btns" }, h("span", { class: "mute small" }, "Buttons: "), b))))
          : h("div", { class: "card gd-empty" }, h("b", {}, "Nothing matches that."), h("span", { class: "mute" }, "Try a shorter word like 'mail' or 'approve'."), h("button", { class: "btn sm", type: "button", onclick: () => { q = ""; paint(); } }, "Clear search"))];
    };

    const keys = () => [h("div", { class: "gd-intro" }, h("h2", {}, "Keyboard shortcuts"), h("p", {}, Prefs.get("shortcuts") ? "Single-key shortcuts are on." : "Single-key shortcuts are off. Turn them on in Appearance & device. Ctrl K always works.")),
      h("div", { class: "card" }, shortcutList(SHORT))];
    const words = () => [h("div", { class: "gd-intro" }, h("h2", {}, "Word list"), h("p", {}, "Short meanings for words you will see in the app.")),
      h("dl", { class: "card gd-words" }, WORDS.map(([w, d]) => [h("dt", {}, w), h("dd", {}, d)]))];

    function paint() {
      seg.replaceChildren(...tabs.map(([k, l]) => h("button", { type: "button", role: "tab", class: tab === k ? "on" : "", "aria-selected": String(tab === k), onclick: () => { tab = k; paint(); } }, l)));
      const view = { start, pages: pagesRef, keys, words,
        user: () => steps(USER, "User setup: from zero to your first application", "Follow the steps in order. Tick Done as you go. Each step has a button that opens the right page."),
        admin: () => steps(ADMIN, "Admin setup: get the workspace ready", "Do this once. After that, daily work is mostly watching Live status and adding people.") }[tab]();
      body.replaceChildren(...[].concat(view).flat().filter(Boolean));
    }
    paint();
    return h("div", { class: "guide" }, pageHead("Guide", "How CareerOS works, from zero to your first approved application. Written to be easy for anyone."), seg, body);
  };
})();
