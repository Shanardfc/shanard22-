"use strict";
// Nexus dashboard. All dynamic text is escaped (transcripts are untrusted data).
const $ = (s, el = document) => el.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const tokenParam = new URLSearchParams(location.search).get("token");
if (tokenParam) document.cookie = `nexus_token=${tokenParam}; SameSite=Strict; path=/`;

async function api(path, opts = {}) {
  opts.headers = Object.assign({ "X-Nexus": "1" }, opts.headers || {});
  const r = await fetch(path, opts);
  const isJson = (r.headers.get("content-type") || "").includes("json");
  const data = isJson ? await r.json() : await r.text();
  if (!r.ok) throw new Error((data && data.detail) || r.statusText);
  return data;
}
const post = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const postForm = (path, obj) => { const f = new FormData(); Object.entries(obj).forEach(([k, v]) => f.append(k, v)); return api(path, { method: "POST", body: f }); };
const when = (iso) => iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "";
const KINDS = ["instruction", "task", "commitment", "appointment", "fact", "preference", "goal", "habit", "progress", "event", "lesson", "recommendation", "note"];

// ---------------------------------------------------------------- tabs
document.querySelectorAll("nav button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
function showTab(name) {
  document.querySelectorAll("nav button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.id === name));
  ({ home: loadHome, convs: loadConvs, memory: loadMemories, settings: loadSettings }[name] || (() => {}))();
}

// ---------------------------------------------------------------- home
function statusClass(s) {
  s = (s || "").toLowerCase();
  if (["connected", "ready"].includes(s)) return "good";
  if (["error"].includes(s)) return "critical";
  if (["busy", "pairing", "not configured", "not installed"].includes(s)) return "warning";
  return "";
}
async function loadHome() {
  const st = await api("/api/status");
  const s = st.stats;
  $("#tiles").innerHTML = [
    ["Conversations", s.conversations], ["Queued", s.pending], ["Open items", s.open_tasks], ["Memories", s.memories], ["Errors", s.errors],
  ].map(([l, v]) => `<div class="tile"><div class="v">${esc(v)}</div><div class="l">${esc(l)}</div></div>`).join("");
  $("#devices").innerHTML = st.devices.map((d) =>
    `<tr><td>${esc(d.device)}</td><td><span class="badge ${statusClass(d.status)}">${esc(d.status)}</span></td><td class="muted small-text">${esc(d.detail)}</td></tr>`).join("");
  $("#events").innerHTML = st.events.map((e) => `<div><span class="muted">${esc(when(e.ts))}</span> ${e.level === "error" ? "⚠️ " : ""}${esc(e.message)}</div>`).join("") || '<span class="muted">No activity yet.</span>';
  const pb = $("#pairBanner");
  if (st.telegram_pair_code) { pb.classList.remove("hidden"); pb.innerHTML = `Connect your iPhone: open your bot in Telegram and send <code>/start ${esc(st.telegram_pair_code)}</code>`; }
  else pb.classList.add("hidden");
  $("#pauseBanner").classList.toggle("hidden", !st.paused);

  const an = await api("/api/analyses?limit=8");
  $("#feedback").innerHTML = an.map((a) => `<div class="item clickable" data-conv="${a.conversation_id}">
      <div><b>${esc(a.title || "Conversation")}</b> <span class="meta">#${a.conversation_id} · ${esc(a.source)} · ${esc(when(a.started_at || a.created_at))} · importance ${esc(a.importance)} · ${esc(a.notify_status || "")}</span></div>
      <div class="msg">${esc(a.message)}</div></div>`).join("") || '<span class="muted">No feedback yet. Import a conversation to get started.</span>';
  document.querySelectorAll("#feedback .item").forEach((el) => el.addEventListener("click", () => { showTab("convs"); openConv(+el.dataset.conv); }));

  const items = await api("/api/memories?kind=instruction,task,commitment,appointment&status=open&limit=30");
  $("#openItems").innerHTML = items.map(memHtml).join("") || '<span class="muted">Nothing open.</span>';
  bindMemActions($("#openItems"), loadHome);
}
$("#resumeBtn").addEventListener("click", async () => { await postForm("/api/pause", { paused: false }); loadHome(); });
$("#summaryBtn").addEventListener("click", async () => {
  $("#summary").textContent = "Thinking…";
  try { const r = await api("/api/summary/today"); $("#summary").textContent = r.text || "Nothing to summarise yet today."; }
  catch (e) { $("#summary").textContent = "Error: " + e.message; }
});
$("#chatForm").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const msg = $("#chatInput").value.trim(); if (!msg) return;
  $("#chatInput").value = "";
  addBubble(msg, "me"); const thinking = addBubble("…", "ai");
  try { const r = await post("/api/chat", { message: msg }); thinking.textContent = r.reply; }
  catch (e) { thinking.textContent = "Error: " + e.message; }
});
function addBubble(text, who) { const d = document.createElement("div"); d.className = "bubble " + who; d.textContent = text; $("#chatLog").appendChild(d); $("#chatLog").scrollTop = 1e9; return d; }
document.querySelectorAll("[data-test]").forEach((b) => b.addEventListener("click", async () => {
  $("#testResult").textContent = "Testing…";
  try { const r = await api("/api/test/" + b.dataset.test, { method: "POST" }); $("#testResult").textContent = JSON.stringify(r); }
  catch (e) { $("#testResult").textContent = "❌ " + e.message; }
  loadHome();
}));

// ---------------------------------------------------------------- conversations
async function loadConvs() {
  const convs = await api("/api/conversations?limit=200");
  $("#convList").innerHTML = convs.map((c) => `<div class="item clickable" data-id="${c.id}">
     <div><b>${esc(c.title || "(untitled)")}</b></div>
     <div class="meta">#${c.id} · ${esc(c.source)} · ${esc(when(c.started_at || c.created_at))} · ${esc(c.status)}${c.importance ? " · imp " + esc(c.importance) : ""}</div></div>`).join("") || '<span class="muted">None yet.</span>';
  document.querySelectorAll("#convList .item").forEach((el) => el.addEventListener("click", () => openConv(+el.dataset.id)));
}
const li = (arr, f) => (arr && arr.length) ? "<ul>" + arr.map((x) => `<li>${f(x)}</li>`).join("") + "</ul>" : '<span class="muted">—</span>';
const t = (x, ...keys) => typeof x === "string" ? esc(x) : esc(keys.map((k) => x && x[k]).find(Boolean) || "");
async function openConv(id) {
  document.querySelectorAll("#convList .item").forEach((el) => el.classList.toggle("selected", +el.dataset.id === id));
  const c = await api("/api/conversations/" + id);
  const r = c.analysis ? c.analysis.result : null;
  let html = `<h2>${esc(c.title || "(untitled)")} <span class="meta">#${c.id}</span></h2>
    <div class="meta">${esc(c.source)} · ${esc(when(c.started_at || c.created_at))} · status ${esc(c.status)} · consent: ${esc(c.consent)}${c.error ? " · error: " + esc(c.error) : ""}</div>
    <div class="row gap">
      <button class="small ghost" id="reBtn">Re-analyse</button>
      <button class="small ghost" id="consentOk">Mark consent confirmed</button>
      <button class="small danger" id="consentNo">No consent → delete</button>
      <button class="small danger" id="delBtn">Delete permanently</button>
    </div>`;
  if (r) {
    html += `<div class="section">
      <h3>Message sent to you</h3><div class="item msg">${esc(c.analysis.message)}</div>
      <h3>Summary</h3><p>${esc(r.summary)}</p>
      <h3>Instructions you received</h3>${li(r.instructions, (i) => t(i, "text") + (i.from ? ` <span class="meta">from ${esc(i.from)}</span>` : "") + (i.due ? ` <span class="meta">due ${esc(i.due)}</span>` : ""))}
      <h3>Commitments</h3>${li(r.commitments, (i) => t(i, "text") + ` <span class="meta">${esc(i.owner === "me" ? "you" : (i.who || "other"))}${i.due ? ", due " + esc(i.due) : ""}</span>`)}
      <h3>Appointments</h3>${li(r.appointments, (i) => t(i, "text") + (i.when ? ` <span class="meta">${esc(i.when)}</span>` : ""))}
      <h3>Possible misunderstandings</h3>${li(r.possible_misunderstandings, (m) => `<b>Said:</b> ${t(m, "what_was_said")}<br><b>Could mean:</b> ${esc((m.possible_interpretations || []).join(" / "))}<br><b>Ask:</b> ${esc(m.suggested_clarification || "")}`)}
      <h3>Went well</h3>${li(r.went_well, (x) => esc(x))}
      <h3>Could improve</h3>${li(r.improvements, (i) => `${t(i, "moment")} → <b>${esc(i.suggestion)}</b>${i.better_phrasing ? `<br><i>“${esc(i.better_phrasing)}”</i>` : ""} <span class="meta">${esc(i.theme)}</span>`)}
      <h3>Facts (stated)</h3>${li(r.facts, (x) => esc(x))}
      <h3>Interpretations (AI's reading — may be wrong)</h3>${li(r.interpretations, (x) => esc(x))}
      <h3>Worth remembering</h3>${li(r.remember, (x) => t(x, "text"))}
      ${r.injection_flags ? `<h3>⚠️ Prompt-injection phrases detected (ignored)</h3><p>${esc(r.injection_flags.join(", "))}</p>` : ""}
    </div>`;
  }
  if (c.source_summary) html += `<div class="section"><h3>Device summary</h3><p class="msg">${esc(c.source_summary)}</p></div>`;
  html += `<div class="section"><h3>Transcript</h3><div class="transcript msg">${esc(c.transcript || "(deleted or not available)")}</div></div>`;
  $("#convDetail").innerHTML = html;
  $("#reBtn").onclick = async () => { await api(`/api/conversations/${id}/reanalyze`, { method: "POST" }); alert("Queued for re-analysis."); };
  $("#consentOk").onclick = async () => { await postForm(`/api/conversations/${id}/consent`, { consent: "confirmed" }); openConv(id); };
  $("#consentNo").onclick = async () => { if (confirm("Delete this recording and everything derived from it?")) { await postForm(`/api/conversations/${id}/consent`, { consent: "denied" }); $("#convDetail").innerHTML = "<p class='muted'>Deleted.</p>"; loadConvs(); } };
  $("#delBtn").onclick = async () => { if (confirm("Permanently delete this conversation, its analysis and derived memories?")) { await api(`/api/conversations/${id}`, { method: "DELETE" }); $("#convDetail").innerHTML = "<p class='muted'>Deleted.</p>"; loadConvs(); } };
}

// ---------------------------------------------------------------- memory
$("#memKind").innerHTML += KINDS.map((k) => `<option>${k}</option>`).join("");
$("#newKind").innerHTML = KINDS.map((k) => `<option ${k === "note" ? "selected" : ""}>${k}</option>`).join("");
$("#memKind").addEventListener("change", loadMemories); $("#memStatus").addEventListener("change", loadMemories);
function memHtml(m) {
  return `<div class="item" data-id="${m.id}">
    <div>${m.pinned ? "📌 " : ""}<b>${esc(m.kind)}</b> · <span class="content">${esc(m.content)}</span></div>
    <div class="meta">#${m.id}${m.who ? " · from " + esc(m.who) : ""}${m.due_at ? " · due " + esc(when(m.due_at)) : ""}${m.conversation_id ? " · conv #" + m.conversation_id : ""} · ${esc(m.status)}</div>
    ${m.details ? `<div class="meta">${esc(m.details)}</div>` : ""}
    <div class="actions">
      ${m.status === "open" ? '<button class="small ghost" data-act="done">Done</button>' : '<button class="small ghost" data-act="reopen">Reopen</button>'}
      <button class="small ghost" data-act="edit">Edit</button>
      <button class="small ghost" data-act="pin">${m.pinned ? "Unpin" : "Pin"}</button>
      <button class="small danger" data-act="del">Delete</button>
    </div></div>`;
}
function bindMemActions(root, reload) {
  root.querySelectorAll(".item[data-id]").forEach((el) => {
    const id = el.dataset.id;
    el.querySelectorAll("[data-act]").forEach((b) => b.addEventListener("click", async () => {
      const act = b.dataset.act;
      const content = el.querySelector(".content").textContent;
      const kind = el.querySelector("b").textContent;
      if (act === "del") { if (!confirm("Permanently delete this memory?")) return; await api("/api/memories/" + id, { method: "DELETE" }); }
      else if (act === "edit") { const v = prompt("Edit memory:", content); if (v === null) return; await api("/api/memories/" + id, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ kind, content: v }) }); }
      else {
        const body = { kind, content };
        if (act === "done") body.status = "done"; if (act === "reopen") body.status = "open";
        if (act === "pin") body.pinned = b.textContent === "Pin";
        await api("/api/memories/" + id, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      }
      reload();
    }));
  });
}
async function loadMemories() {
  const kind = $("#memKind").value, status = $("#memStatus").value;
  const mems = await api(`/api/memories?kind=${encodeURIComponent(kind)}&status=${encodeURIComponent(status)}`);
  $("#memList").innerHTML = mems.map(memHtml).join("") || '<span class="muted">Nothing here.</span>';
  bindMemActions($("#memList"), loadMemories);
}
$("#memAdd").addEventListener("submit", async (ev) => {
  ev.preventDefault(); const content = $("#newContent").value.trim(); if (!content) return;
  await post("/api/memories", { kind: $("#newKind").value, content, pinned: true }); $("#newContent").value = ""; loadMemories();
});
$("#searchForm").addEventListener("submit", async (ev) => {
  ev.preventDefault(); const q = $("#searchInput").value.trim(); if (!q) return;
  const r = await api("/api/search?q=" + encodeURIComponent(q));
  $("#searchResults").innerHTML = `<div class="section">
    <h3>Memories</h3>${li(r.memories, (m) => `<b>${esc(m.kind)}</b> ${esc(m.content)} <span class="meta">#${m.id}</span>`)}
    <h3>Conversations</h3>${li(r.conversations, (c) => `<a href="#" data-conv="${c.id}">#${c.id} ${esc(c.title || "(untitled)")}</a> <span class="meta">${esc(when(c.started_at || c.created_at))}</span>`)}
    <h3>Transcript matches</h3>${li(r.snippets, (s) => `<span class="meta">#${s.conversation_id} ${esc(s.title || "")}</span><br>…${esc(s.snippet)}…`)}</div>`;
  $("#searchResults").querySelectorAll("[data-conv]").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); showTab("convs"); openConv(+a.dataset.conv); }));
});

// ---------------------------------------------------------------- import
$("#fileForm").addEventListener("submit", async (ev) => {
  ev.preventDefault(); const f = $("#fileInput").files[0]; if (!f) return;
  $("#importResult").textContent = "Importing… (audio transcription can take a while)";
  const fd = new FormData(); fd.append("file", f); fd.append("source", $("#fileSource").value);
  try { const r = await api("/api/import/file", { method: "POST", body: fd }); $("#importResult").textContent = r.id ? `Queued as conversation #${r.id}.` : "Already imported."; }
  catch (e) { $("#importResult").textContent = "❌ " + e.message; }
});
$("#textForm").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try { const r = await post("/api/import/text", { text: $("#textBody").value, title: $("#textTitle").value || null, source: "manual", consent: "confirmed" });
    $("#importResult").textContent = `Queued as conversation #${r.id}. Analysis runs in the background.`; $("#textBody").value = ""; }
  catch (e) { $("#importResult").textContent = "❌ " + e.message; }
});

// ---------------------------------------------------------------- settings
const SETTINGS = [
  ["user_name", "Your name (helps identify you in transcripts)", "text"],
  ["notifications_enabled", "Notifications", ["1:On", "0:Off"]],
  ["min_importance", "Only notify at importance ≥", ["1", "2", "3", "4", "5"]],
  ["max_per_hour", "Max messages per hour", "number"],
  ["quiet_start", "Quiet hours start", "time"],
  ["quiet_end", "Quiet hours end", "time"],
  ["detail_level", "Detail on Telegram", ["full:Full (content in messages)", "brief:Brief (content stays on PC)"]],
  ["checkins_enabled", "Nexus texts you first", ["1:On", "0:Off"]],
  ["checkin_morning", "Morning check-in", "time"],
  ["checkins_per_day", "Max check-ins per day", "number"],
  ["checkin_gap_hours", "Text me after this many quiet hours", "number"],
  ["live_mode", "Live heads-ups during Bee conversations", ["0:Off", "1:On"]],
  ["live_max_per_hour", "Max live heads-ups per hour", "number"],
  ["daily_summary_enabled", "Daily summary", ["1:On", "0:Off"]],
  ["daily_summary_time", "Daily summary time", "time"],
  ["reminders_enabled", "Deadline reminders", ["1:On", "0:Off"]],
  ["verbosity", "Message length", ["short", "normal", "detailed"]],
  ["tone", "Personality", ["friend:Friend (casual, blunt, funny)", "coach:Coach (calmer mentor)"]],
  ["humor", "Humour", ["light", "playful", "off"]],
  ["accept_telegram_uploads", "Accept files sent to the bot", ["1:Yes", "0:No"]],
  ["keep_audio", "Keep original audio after transcription", ["1:Yes", "0:No (delete)"]],
  ["keep_transcripts_days", "Auto-delete raw transcripts after N days (0 = never)", "number"],
  ["bee_sync_todos", "Copy Bee todos into tasks", ["0:No", "1:Yes"]],
  ["processing_paused", "Processing", ["0:Running", "1:Paused"]],
];
async function loadSettings() {
  const s = await api("/api/settings");
  $("#settingsForm").innerHTML = SETTINGS.map(([k, label, type]) => {
    let input;
    if (Array.isArray(type)) input = `<select name="${k}">${type.map((o) => { const [v, l] = o.split(":"); return `<option value="${esc(v)}" ${String(s[k]) === v ? "selected" : ""}>${esc(l || v)}</option>`; }).join("")}</select>`;
    else input = `<input name="${k}" type="${type}" value="${esc(s[k])}">`;
    return `<label>${esc(label)}${input}</label>`;
  }).join("");
}
$("#saveSettings").addEventListener("click", async () => {
  const vals = {}; $("#settingsForm").querySelectorAll("[name]").forEach((el) => vals[el.name] = el.value);
  await post("/api/settings", vals); $("#settingsSaved").textContent = "Saved ✓"; setTimeout(() => $("#settingsSaved").textContent = "", 2000);
});

// ---------------------------------------------------------------- privacy
$("#wipeForm").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try { await postForm("/api/privacy/wipe", { confirm: $("#wipeConfirm").value }); alert("Everything was deleted."); location.reload(); }
  catch (e) { alert(e.message); }
});

loadHome();
setInterval(() => { if ($("#home").classList.contains("active")) loadHome().catch(() => {}); }, 15000);
