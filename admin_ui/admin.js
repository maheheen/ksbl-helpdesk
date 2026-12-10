// Admin dashboard. Security notes:
//  * Every rule is enforced by the server (/api/admin/*). Hiding a button here is only for convenience.
//  * Questions in the log were typed by anonymous visitors, so they are untrusted: everything is put on the page
//    with textContent / createElement, never innerHTML, so a question like "<script>..." can never run here.
"use strict";
const $ = id => document.getElementById(id);
let me = null, tab = "unanswered";

async function api(path, opts = {}) {
  const r = await fetch(path, Object.assign({ headers: { "Content-Type": "application/json" }, credentials: "same-origin" }, opts));
  let data = {}; try { data = await r.json(); } catch (e) { }
  if (!r.ok) { const err = new Error(data.detail || "Something went wrong."); err.status = r.status; throw err; }
  return data;
}

// Small DOM helper: el("td", {class: "q"}, "text or", nodes...). Strings always become text nodes.
function el(tag, attrs = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") n.className = v; else if (k === "onclick") n.addEventListener("click", v); else n.setAttribute(k, v);
  }
  for (const k of kids.flat()) if (k !== null && k !== undefined) n.append(k instanceof Node ? k : String(k));
  return n;
}
const when = ts => ts ? new Date(ts * 1000).toLocaleString() : "";
const clip = (s, n) => (s || "").length > n ? s.slice(0, n) + "…" : (s || "");

// ---- session ----------------------------------------------------------------------------------------------
// This page is only served to signed-in admins. If the session ends (sign-out, 12-hour expiry, rights removed),
// go back to the helpdesk.
function leave() { location.replace("/"); }

async function start() {
  try { me = await api("/api/admin/me"); } catch (e) { return leave(); }
  $("who").replaceChildren("Signed in as ", el("b", {}, me.email), " (" + me.role + ")");
  loadOverview(); showTab(tab);
}

$("logout").addEventListener("click", async () => {
  try { await api("/api/auth/logout", { method: "POST" }); } catch (e) { }
  leave();
});

// ---- overview ---------------------------------------------------------------------------------------------
async function loadOverview() {
  let d; try { d = await api("/api/admin/overview"); } catch (e) { return handle(e); }
  const cards = [["Questions (total)", d.questions], ["Questions (last 24 h)", d.questions_24h],
    ["Unanswered", d.unanswered], ["👍 Helpful", d.thumbs_up], ["👎 Not helpful", d.thumbs_down],
    ["Suspicious", d.flagged], ["Avg. answer time", (d.avg_latency_ms / 1000).toFixed(1) + " s"],
    ["Knowledge chunks", d.index_chunks]];
  $("cards").replaceChildren(...cards.map(([l, n]) => el("div", { class: "card" }, el("div", { class: "num" }, n), el("div", { class: "lbl" }, l))));
  $("models").replaceChildren(...Object.entries(d.models || {}).map(([m, s]) =>
    el("span", { class: "pill " + (s === "available" ? "ok" : "busy"), title: s }, m.replace(/^groq:/, "Groq: ") + " · " + s)));
  if (!Object.keys(d.models || {}).length) $("models").append(el("span", { class: "empty" }, "No AI model configured: keyword-search mode."));
  $("llmError").textContent = d.llm_error ? "Last model error: " + clip(d.llm_error, 200) : "";
}

// ---- tabs -------------------------------------------------------------------------------------------------
document.querySelectorAll(".adm-tabs button").forEach(b => b.addEventListener("click", () => showTab(b.dataset.tab)));

function showTab(name) {
  tab = name;
  document.querySelectorAll(".adm-tabs button").forEach(b => { const on = b.dataset.tab === name; b.classList.toggle("on", on); b.setAttribute("aria-selected", on); });
  ({ unanswered: () => logTable("unanswered", "Questions the bot could not answer", "Add this information to KSBL's pages (then re-run the ingest script) so the bot can answer next time."),
     disliked: () => logTable("disliked", "Answers students marked as not helpful", "Check these answers for mistakes."),
     flagged: () => logTable("flagged", "Questions that looked like attempts to trick the AI", "The AI refuses these; they are listed so you can watch for abuse."),
     documents: documentsTab, users: usersTable, audit: auditTable, account: passwordForm })[name]();
}

function handle(e) {
  if (e.status === 401 || e.status === 403) return leave();            // session ended or rights removed
  $("tabBody").replaceChildren(el("p", { class: "adm-err" }, e.message));
}

async function logTable(kind, title, hint) {
  const body = $("tabBody");
  body.replaceChildren(el("p", { class: "empty" }, "Loading…"));
  let d; try { d = await api("/api/admin/" + kind + "?limit=200"); } catch (e) { return handle(e); }
  const head = el("h2", {}, title, el("span", { class: "hint" }, hint));
  if (!d.items.length) return body.replaceChildren(head, el("p", { class: "empty" }, "Nothing here yet."));
  body.replaceChildren(head, el("p", { class: "hint" }, "The log is anonymous: it does not record who asked."),
    el("table", { class: "grid" },
      el("thead", {}, el("tr", {}, el("th", {}, "When"), el("th", {}, "Question"), el("th", {}, "Answer given"), el("th", {}, "Answered by"))),
      el("tbody", {}, d.items.map(r => el("tr", {},
        el("td", { class: "when" }, when(r.ts)), el("td", { class: "q" }, r.question),
        el("td", { class: "a" }, clip(r.answer, 300)), el("td", { class: "when" }, (r.mode || "").replace(/^rag:/, "")))))));
}

async function usersTable() {
  const body = $("tabBody");
  let d; try { d = await api("/api/admin/users"); } catch (e) { return handle(e); }
  const owner = me.role === "owner";
  const hint = owner ? "As an owner you can make admins and disable any account except owners."
                     : "As an admin you can disable student accounts. Only an owner can make admins.";
  const rows = d.items.map(u => {
    const self = u.email === me.email, acts = [];
    if (!self && u.role !== "owner") {
      if (owner) acts.push(el("button", { class: "adm-btn small", type: "button", onclick: () => setRole(u, u.role === "admin" ? "user" : "admin") },
        u.role === "admin" ? "Remove admin" : "Make admin"));
      if (owner && u.role === "admin") acts.push(el("button", { class: "adm-btn small", type: "button", onclick: () => resetLink(u) }, "Password reset link"));
      if (owner || u.role === "user") acts.push(el("button", { class: "adm-btn small" + (u.disabled ? "" : " danger"), type: "button", onclick: () => setStatus(u, !u.disabled) },
        u.disabled ? "Enable" : "Disable"));
    }
    return el("tr", {},
      el("td", {}, u.email, self ? " (you)" : ""),
      el("td", {}, el("span", { class: "badge " + u.role }, u.role === "user" ? "student" : u.role), u.disabled ? el("span", { class: "badge off" }, "disabled") : "",
        u.verified ? "" : el("span", { class: "badge off", title: "Has not opened a link sent to this email yet, so it may not be who it says. Only verified accounts can be made admins." }, "email not verified")),
      el("td", { class: "when" }, when(u.created)), el("td", { class: "act" }, acts));
  });
  body.replaceChildren(el("h2", {}, "Users", el("span", { class: "hint" }, hint)),
    el("table", { class: "grid" }, el("thead", {}, el("tr", {}, el("th", {}, "Email"), el("th", {}, "Role"), el("th", {}, "Joined"), el("th", {}, "Actions"))),
      el("tbody", {}, rows)));
}

async function setRole(u, role) {
  const text = role === "admin" ? `Make ${u.email} an admin? They will be able to see the dashboard and disable student accounts.`
                                : `Remove admin rights from ${u.email}?`;
  if (!confirm(text)) return;
  try { await api(`/api/admin/users/${u.id}/role`, { method: "POST", body: JSON.stringify({ role }) }); } catch (e) { alert(e.message); }
  usersTable(); loadOverview();
}

// Admins never reset by email. The owner makes a one-time link and gives it to the admin in person.
async function resetLink(u) {
  if (!confirm(`Create a one-time password reset link for ${u.email}? Give it to them in person or over a channel you trust.`)) return;
  let d; try { d = await api(`/api/admin/users/${u.id}/reset-link`, { method: "POST" }); } catch (e) { return alert(e.message); }
  const box = el("input", { class: "secret", readonly: "", value: d.link, "aria-label": "Reset link" });
  const note = el("div", { class: "secret-box" },
    el("b", {}, "One-time reset link for " + u.email),
    el("p", {}, `Works once and expires in ${d.expires_minutes} minutes. It is shown only now. Anyone with this link can set the password, so share it only with ${u.email}.`),
    box, el("button", { class: "adm-btn small", type: "button", onclick: () => { box.select(); navigator.clipboard && navigator.clipboard.writeText(d.link); } }, "Copy"));
  $("tabBody").prepend(note); box.select();
}

async function setStatus(u, disabled) {
  if (!confirm(disabled ? `Disable ${u.email}? They are signed out and cannot sign in until enabled again.` : `Enable ${u.email} again?`)) return;
  try { await api(`/api/admin/users/${u.id}/status`, { method: "POST", body: JSON.stringify({ disabled }) }); } catch (e) { alert(e.message); }
  usersTable();
}

async function auditTable() {
  const body = $("tabBody");
  let d; try { d = await api("/api/admin/audit"); } catch (e) { return handle(e); }
  const names = { make_admin: "made admin", remove_admin: "removed admin", disable: "disabled", enable: "enabled",
    add_document: "added document", hide_document: "hid document", show_document: "showed document", delete_document: "deleted document", reindex: "re-indexed" };
  const head = el("h2", {}, "Audit log", el("span", { class: "hint" }, "every change to roles, accounts and documents, newest first"));
  if (!d.items.length) return body.replaceChildren(head, el("p", { class: "empty" }, "No changes yet."));
  body.replaceChildren(head, el("table", { class: "grid" },
    el("thead", {}, el("tr", {}, el("th", {}, "When"), el("th", {}, "Who"), el("th", {}, "Did"), el("th", {}, "To"))),
    el("tbody", {}, d.items.map(a => el("tr", {}, el("td", { class: "when" }, when(a.ts)), el("td", {}, a.actor),
      el("td", {}, names[a.action] || a.action), el("td", {}, a.target))))));
}

function passwordForm() {
  const body = $("tabBody");
  body.replaceChildren(el("h2", {}, "Change my password"), $("pwTemplate").content.cloneNode(true));
  if (me.role === "owner") recoverySection(body);
  $("pwForm").addEventListener("submit", async e => {
    e.preventDefault(); $("pwMsg").textContent = "";
    try {
      await api("/api/auth/password", { method: "POST", body: JSON.stringify({ current_password: $("pwCur").value, new_password: $("pwNew").value }) });
      $("pwMsg").textContent = "Password changed. Your other devices have been signed out.";
      $("pwCur").value = $("pwNew").value = "";
    } catch (err) { $("pwMsg").textContent = err.message; }
  });
}

start();

// Owners recover a forgotten password with one-time codes saved earlier (never by email).
async function recoverySection(body) {
  let left = 0; try { left = (await api("/api/admin/recovery-codes")).remaining; } catch (e) { }
  const pw = el("input", { type: "password", autocomplete: "current-password", maxlength: "200", "aria-label": "Your password" });
  const msg = el("p", { class: "adm-msg", role: "status" });
  const out = el("div");
  const form = el("form", { class: "pw-form" },
    el("p", {}, `You have ${left} unused recovery code${left === 1 ? "" : "s"}. If you forget your password, one code lets you set a new one on the sign-in page ("Forgot password?" then "use a recovery code"). Creating new codes cancels the old ones.`),
    el("label", {}, "Your password (to confirm it is you)", pw),
    el("button", { class: "adm-btn", type: "submit" }, left ? "Create new codes" : "Create recovery codes"), msg);
  form.addEventListener("submit", async e => {
    e.preventDefault(); msg.textContent = "";
    try {
      const d = await api("/api/admin/recovery-codes", { method: "POST", body: JSON.stringify({ password: pw.value }) });
      pw.value = "";
      out.replaceChildren(el("div", { class: "secret-box" },
        el("b", {}, "Your recovery codes. Save them now: they are shown only once."),
        el("p", {}, "Keep them offline (printed, or in a password manager), not in your email. Each works once."),
        el("pre", { class: "codes" }, d.codes.join("\n")),
        el("button", { class: "adm-btn small", type: "button", onclick: () => navigator.clipboard && navigator.clipboard.writeText(d.codes.join("\n")) }, "Copy all")));
    } catch (err) { msg.textContent = err.message; }
  });
  body.append(el("h2", { class: "spaced" }, "Recovery codes", el("span", { class: "hint" }, "owners only")), form, out);
}


// ---- documents ----------------------------------------------------------------------------------------------
// Notices, circulars and handbooks added here are searched together with the website, so the bot can answer
// from them straight away. Hiding a document stops the bot using it; deleting removes it for good.
async function documentsTab() {
  const body = $("tabBody");
  let d; try { d = await api("/api/admin/documents"); } catch (e) { return handle(e); }
  const title = el("input", { type: "text", maxlength: "160", required: "", placeholder: "e.g. Fee schedule Spring 2027", "aria-label": "Title" });
  const cat = el("select", { "aria-label": "Category" }, d.categories.map(c => el("option", { value: c }, c)));
  const valid = el("input", { type: "text", maxlength: "60", placeholder: "optional, e.g. Spring 2027", "aria-label": "Valid for" });
  const file = el("input", { type: "file", accept: ".pdf,.docx,.txt,.md", required: "", "aria-label": "File" });
  const msg = el("p", { class: "adm-msg", role: "status" });
  const form = el("form", { class: "doc-form" },
    el("h3", {}, "Upload a new document"),
    el("label", { class: "wide" }, `1. Choose the file (PDF, Word, .txt or .md, up to ${d.max_mb} MB)`, file),
    el("label", {}, "2. Title", title), el("label", {}, "Category", cat), el("label", {}, "Valid for", valid),
    el("button", { class: "adm-btn", type: "submit" }, "⬆ Upload document"), msg);
  file.addEventListener("change", () => { if (file.files[0] && !title.value) title.value = file.files[0].name.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " "); });
  form.addEventListener("submit", async e => {
    e.preventDefault(); msg.textContent = ""; const f = file.files[0]; if (!f) return;
    if (f.size > d.max_mb * 1024 * 1024) { msg.textContent = "That file is too large."; return; }
    const btn = form.querySelector("button"); btn.disabled = true; msg.textContent = "Reading the file…";
    const q = new URLSearchParams({ title: title.value, category: cat.value, valid_for: valid.value, filename: f.name });
    try {
      const r = await fetch("/api/admin/documents?" + q, { method: "POST", credentials: "same-origin", body: f, headers: { "Content-Type": "application/octet-stream" } });
      let j = {}; try { j = await r.json(); } catch (x) { }
      if (!r.ok) throw Object.assign(new Error(j.detail || "Upload failed."), { status: r.status });
      documentsTab(); loadOverview();
    } catch (err) { if (err.status === 401) return leave(); msg.textContent = err.message; btn.disabled = false; }
  });
  const rows = d.items.map(x => el("tr", {},
    el("td", {}, x.status === "active" ? el("a", { href: `/documents/${x.id}/${encodeURIComponent(x.filename)}`, target: "_blank", rel: "noopener" }, x.title) : x.title,
      x.valid_for ? el("div", { class: "hint" }, x.valid_for) : null),
    el("td", {}, x.category),
    el("td", {}, el("span", { class: "badge " + (x.status === "active" ? "admin" : "off") }, x.status === "active" ? "live" : "hidden"),
      el("div", { class: "hint" }, x.embedded ? "smart + keyword search" : (x.embed_state || "keyword search only"))),
    el("td", { class: "when" }, x.n_chunks + (x.n_chunks === 1 ? " part" : " parts")),
    el("td", { class: "when" }, when(x.ts), el("div", {}, x.uploaded_by || "")),
    el("td", { class: "act" },
      el("button", { class: "adm-btn small", type: "button", onclick: () => docStatus(x, x.status === "active") }, x.status === "active" ? "Hide" : "Show"),
      el("button", { class: "adm-btn small danger", type: "button", onclick: () => docDelete(x) }, "Delete"))));
  body.replaceChildren(el("h2", {}, "Documents", el("span", { class: "hint" }, "added here, searched together with the website")),
    form,
    d.items.length ? el("table", { class: "grid" }, el("thead", {}, el("tr", {}, ["Title", "Category", "Status", "Size", "Added", ""].map(h => el("th", {}, h)))), el("tbody", {}, rows))
                   : el("p", { class: "empty" }, "No documents added yet."),
    el("p", {}, el("button", { class: "adm-btn small", type: "button", onclick: reindexNow }, "Re-index now"),
      el("span", { class: "hint" }, " rebuilds the search index and retries any document still on keyword search")),
    el("p", { class: "adm-msg", id: "docMsg", role: "status" }));
}
async function docStatus(x, hide) {
  try { await api(`/api/admin/documents/${x.id}/status`, { method: "POST", body: JSON.stringify({ hidden: hide }) }); } catch (e) { alert(e.message); }
  documentsTab();
}
async function docDelete(x) {
  if (!confirm(`Delete "${x.title}" for good? The bot will stop using it and the file is removed. This cannot be undone.`)) return;
  try { await api(`/api/admin/documents/${x.id}`, { method: "DELETE" }); } catch (e) { alert(e.message); }
  documentsTab(); loadOverview();
}
async function reindexNow() {
  let r; try { r = await api("/api/admin/reindex", { method: "POST" }); } catch (e) { return alert(e.message); }
  $("docMsg").textContent = "Search index rebuilt" + (r.retried ? ` and ${r.retried} document(s) are being embedded again.` : ".");
}
