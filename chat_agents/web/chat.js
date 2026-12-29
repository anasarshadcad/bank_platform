/* The chat page. The server streams one JSON object per line: "step" while the agents work, then "answer", "dashboard" or "error". */
const $ = id => document.getElementById(id);
const KEY = "bank-chats", KEEP_CHATS = 15, KEEP = 20;
let chats = [], turns = [], dashboards = [], busy = false, mode = "chat", session = newSession();
// chats are kept in this browser, newest first: { id, title, turns }. The id is also the session in Langfuse.
try {
  chats = JSON.parse(localStorage.getItem(KEY)) || [];
  const old = JSON.parse(localStorage.getItem("bank-chat")); // from the version that knew only one chat
  if (old?.length) chats.unshift({ id: session, title: old[0].question, turns: old });
  localStorage.removeItem("bank-chat");
} catch { /* a private window: chats are just not remembered */ }

function newSession() { return Date.now().toString(36) + Math.random().toString(36).slice(2, 8); }
function remember() {
  const i = chats.findIndex(x => x.id === session), now = { id: session, title: turns[0]?.question, turns: turns.slice(-KEEP) };
  if (i >= 0) { now.title = chats[i].title; chats[i] = now; } else if (turns.length) chats.unshift(now);
  chats.length = Math.min(chats.length, KEEP_CHATS);
  save();
  drawChats();
}
function save() {
  const text = () => JSON.stringify(chats, (key, value) => (key === "view" ? undefined : value));
  for (let tries = 0; tries < KEEP_CHATS; tries++) {
    try { return localStorage.setItem(KEY, text()); } catch { if (chats.length < 2) return; chats.pop(); } // full: the oldest chat goes
  }
}
const atEnd = () => $("log").scrollHeight - $("log").scrollTop - $("log").clientHeight < 80;
const toEnd = () => { $("log").scrollTop = $("log").scrollHeight; };

/* ---------- one turn: the question, the steps and the reply ---------- */
function drawTurn(t) {
  const box = el("article", { class: "turn" });
  box.append(el("p", { class: "mine" }, t.question));
  const steps = el("details", { class: "steps" }), list = el("ol");
  steps.open = !t.reply;
  steps.append(el("summary"), list);
  box.append(steps);
  const reply = el("div", { class: "reply" });
  box.append(reply);
  t.view = { box, steps, list, reply };
  t.steps.forEach(s => list.append(el("li", {}, s)));
  title(t);
  if (t.reply) { drawReply(t); drawThumbs(t); }
  $("log").append(box);
  return t;
}
function title(t) {
  const s = t.view.steps.querySelector("summary"), last = t.steps.at(-1);
  const r = t.reply || {}, used = r.tokens ? `, ${r.tokens.toLocaleString("en-CA")} tokens` + (r.cost ? `, $${r.cost.toFixed(r.cost < 0.1 ? 4 : 2)}` : "") : "";
  s.textContent = t.reply ? `${t.steps.length} steps, ${t.seconds}s${used}` : last ? last.slice(0, 110) : "Thinking";
  s.classList.toggle("working", !t.reply);
  t.view.steps.hidden = Boolean(t.reply) && !t.steps.length;
}

/* One answer that cannot be drawn must not stop the rest of the page. */
function drawReply(t) {
  try {
    if (typeof CHARTS === "undefined") throw new Error("web/charts.js is an older version than web/chat.js. Replace it, then press Ctrl+F5.");
    drawAnswer(t);
  } catch (e) {
    console.error(e);
    t.view.draw = null;
    t.view.reply.append(el("p", { class: "problem" }, "This answer could not be drawn. " + e.message));
  }
}
function drawAnswer(t) {
  const r = t.reply, box = t.view.reply;
  box.replaceChildren();
  if (r.type === "error") return box.append(el("p", { class: "problem" }, r.text));
  if (r.type === "dashboard") {
    const pages = r.pages || [];
    if (pages.length > 1) {
      box.append(el("p", {}, `Your dashboard is ready, with ${pages.length} pages and ${r.panels.length} panels:`));
      const list = el("ul");
      for (const p of pages) list.append(el("li", {}, `${p.title}: ${p.panels.join(", ") || "empty"}`));
      box.append(list);
    } else box.append(el("p", {}, `Your dashboard is ready, with ${r.panels.length} panels: ${r.panels.join(", ")}.`));
    if (r.skipped.length) box.append(el("p", { class: "muted" }, `Left out, because I had no answer I could trust: ${r.skipped.map(s => s.title).join(", ")}.`));
    return box.append(el("a", { class: "button", href: "/view/" + encodeURIComponent(r.id) }, "Open " + r.title));
  }
  box.append(el("p", { class: r.status === "answered" || r.status === "chat" ? "" : "problem" }, r.answer));
  if (!r.result || !r.chart) return;
  if (r.chart.note) box.append(el("p", { class: "muted" }, r.chart.note));

  const card = el("div", { class: "card" }), top = el("div", { class: "top" }), tools = el("div", { class: "tools" }), body = el("div", { class: "body" });
  let sql = false;
  const draw = () => {
    if (sql) body.replaceChildren(el("pre", {}, r.sql)); else drawChart(body, r.chart, r.result);
  };
  const possible = r.chart.possible || [];
  if (!possible.includes("table")) possible.push("table");
  if (possible.length > 1) {
    const pick = el("select", { "aria-label": "Kind of chart" });
    for (const c of possible) pick.append(el("option", { value: c }, CHARTS[c]));
    pick.value = r.chart.type;
    pick.onchange = () => { r.chart.type = pick.value; r.chart.note = null; sql = false; show.setAttribute("aria-pressed", false); draw(); remember(); };
    tools.append(pick);
  }
  const show = el("button", { "aria-pressed": false }, "SQL");
  show.onclick = () => { sql = !sql; show.setAttribute("aria-pressed", sql); draw(); };
  const pin = el("button", {}, "Pin");
  pin.onclick = () => choosePin(t, pin, card);
  tools.append(show, pin);
  top.append(el("h2", {}, r.chart.title), tools);
  card.append(top, body);
  box.append(card);
  t.view.draw = draw;
  if (box.isConnected) draw();
}

/* ---------- thumbs: only when the server keeps traces in Langfuse ---------- */
function drawThumbs(t) {
  const r = t.reply;
  if (!r.trace_id) return;
  const box = el("div", { class: "thumbs" });
  for (const [good, sign, label] of [[true, "👍", "Good answer"], [false, "👎", "Wrong or not helpful"]]) {
    const b = el("button", { "aria-label": label, title: label, "aria-pressed": t.good === good }, sign);
    b.onclick = async () => {
      try { await call("/feedback", { trace_id: r.trace_id, good }); } catch (e) { b.title = e.message; return; }
      t.good = good;
      [...box.children].forEach(x => x.setAttribute("aria-pressed", x === b));
      remember();
    };
    box.append(b);
  }
  t.view.box.append(box);
}

/* ---------- pin an answer to a dashboard ---------- */
function choosePin(t, button, card) {
  const open = card.querySelector(".pin");
  if (open) return open.remove();
  const form = el("form", { class: "pin" }), where = el("select", { "aria-label": "Dashboard" }), name = el("input", { "aria-label": "Name of the new dashboard", placeholder: "Name of the new dashboard", maxlength: 100 });
  for (const d of dashboards) where.append(el("option", { value: d.id }, d.title));
  where.append(el("option", { value: "" }, "New dashboard"));
  const page = el("select", { "aria-label": "Page" });
  const show = () => {
    const pages = dashboards.find(d => d.id === where.value)?.pages || [];
    name.hidden = Boolean(where.value);
    page.replaceChildren(...pages.map(p => el("option", { value: p.id }, p.title)));
    page.hidden = pages.length < 2;
  };
  show();
  where.onchange = () => { show(); if (!name.hidden) name.focus(); };
  const ok = el("button", {}, "Pin it");
  form.append(where, page, name, ok);
  form.onsubmit = async e => {
    e.preventDefault();
    ok.disabled = true;
    const r = t.reply;
    try {
      const d = await call("/dashboards/pin", { question: r.question_en || t.question, sql: r.sql, chart: r.chart, dashboard_id: where.value || null, page_id: page.value || null, title: name.value.trim() || "My dashboard" });
      const done = el("p", { class: "pin" }, "Pinned to ");
      done.append(el("a", { href: "/view/" + encodeURIComponent(d.id) + (page.value ? "#" + page.value : "") }, d.title));
      form.replaceWith(done);
      loadDashboards();
    } catch (error) {
      ok.disabled = false;
      form.querySelector(".problem")?.remove();
      form.append(el("span", { class: "problem" }, error.message));
    }
  };
  card.append(form);
}

async function call(url, body) {
  const r = await fetch(url, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : `The server answered with error ${r.status}`);
  return data;
}
async function loadDashboards() {
  try { dashboards = await call("/dashboards"); } catch { return; }
  $("dashboards").replaceChildren(...dashboards.map(d => el("a", { href: "/view/" + encodeURIComponent(d.id), title: d.request || d.title }, d.title)));
  if (!dashboards.length) $("dashboards").append(el("p", { class: "muted" }, "None yet. Ask for one in the chat."));
  $("boardlist").replaceChildren(...dashboards.map(d => {
    const a = el("a", { href: "/view/" + encodeURIComponent(d.id) }), pages = d.pages.length;
    a.append(el("b", {}, d.title), el("span", {}, `${pages} page${pages === 1 ? "" : "s"}, ${d.panels} panel${d.panels === 1 ? "" : "s"}`), el("time", {}, when(new Date(d.created_at))));
    return a;
  }));
  if (!dashboards.length) $("boardlist").append(el("p", { class: "muted" }, "No dashboards yet. Make an empty one here, or ask for one in the chat."));
}

$("blank").onclick = () => {
  const form = el("form", { class: "blank" }), name = el("input", { "aria-label": "Name of the new dashboard", placeholder: "Name, then Enter", maxlength: 60, required: "" });
  form.append(name);
  form.onsubmit = async e => {
    e.preventDefault();
    try { location.href = "/view/" + encodeURIComponent((await call("/dashboards/empty", { title: name.value.trim() || "My dashboard" })).id); } catch (error) { form.append(el("p", { class: "problem" }, error.message)); }
  };
  name.onkeydown = e => { if (e.key === "Escape") form.replaceWith($blank); };
  const $blank = $("blank");
  $blank.replaceWith(form);
  name.focus();
};

/* ---------- sending ---------- */
async function send(text) {
  text = text.trim();
  if (text.length < 2 || busy) return;
  const dashboard = mode === "dashboard";
  setBusy(true);
  setMode("chat"); // the next message is usually a question about something, not another dashboard
  document.body.classList.remove("empty");
  grow();
  if (small()) showSide(false);
  const previous = turns.filter(t => t.reply?.type === "answer" && t.reply.question_en).slice(-3).map(t => t.reply.question_en);
  const shown = turns.filter(t => t.reply?.type === "answer" && t.reply.sql && t.reply.result).at(-1)?.reply;
  const last = shown && { question: shown.question_en || text, sql: shown.sql, title: shown.chart?.title };
  const t = { question: text, steps: [], reply: null, seconds: 0 }, start = performance.now();
  turns.push(t);
  drawTurn(t);
  toEnd();
  remember();
  setView("chat"); // puts this chat in the address, so that a reload opens it again
  const handle = event => {
    const follow = atEnd();
    if (event.type === "step") {
      t.steps.push(event.text);
      t.view.list.append(el("li", {}, event.text));
    } else {
      t.reply = event;
      t.seconds = ((performance.now() - start) / 1000).toFixed(1);
      t.view.steps.open = false;
      drawReply(t);
      drawThumbs(t);
      if (event.type === "dashboard") loadDashboards();
    }
    title(t);
    if (follow) toEnd();
  };
  try {
    const r = await fetch("/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message: text, previous, last, session, dashboard }) });
    if (!r.ok) throw new Error(`The server answered with error ${r.status}.`);
    const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
    let rest = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      const lines = (rest + value).split("\n");
      rest = lines.pop();
      lines.filter(Boolean).forEach(l => handle(JSON.parse(l)));
    }
    if (!t.reply) throw new Error("The connection was closed before the answer came.");
  } catch (e) {
    if (!t.reply) handle({ type: "error", text: e instanceof TypeError ? "The API cannot be reached. Is it running? uvicorn main:app --port 8001" : e.message });
  }
  remember();
  setBusy(false);
}
function setBusy(b) {
  busy = b;
  $("send").disabled = b;
  $("send").setAttribute("aria-label", b ? "Working" : "Send");
  if (!b) $("input").focus();
}

/* ---------- the empty page ---------- */
function hello() {
  $("log").replaceChildren();
  document.body.classList.add("empty");
  const h = new Date().getHours();
  $("greeting").textContent = h < 5 || h >= 17 ? "Good evening" : h < 12 ? "Good morning" : "Good afternoon";
}
document.querySelectorAll("[data-ask]").forEach(b => (b.onclick = () => { setMode("chat"); send(b.dataset.ask); }));

/* A chat's id starts with the moment it was started. */
const started = x => new Date(parseInt(x.id.slice(0, 8), 36));
function when(d) {
  const days = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 864e5), time = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return days === 0 ? `Today, ${time}` : days === 1 ? `Yesterday, ${time}` : d.toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" });
}
function drawRecent() {
  $("recent").hidden = !chats.length;
  $("more").hidden = chats.length <= 4;
  $("recent").querySelector("ul").replaceChildren(...chats.slice(0, 4).map(x => {
    const li = el("li"), b = el("button", { type: "button" });
    b.append(el("span", {}, x.title), el("time", {}, when(started(x))));
    b.onclick = () => openChat(x);
    li.append(b);
    return li;
  }));
}

/* ---------- chat or the list of dashboards ---------- */
function setView(v) {
  document.body.classList.toggle("gallery", v === "dashboards");
  document.querySelectorAll("[data-view]").forEach(b => b.setAttribute("aria-pressed", b.dataset.view === v));
  $("boards").classList.toggle("on", v === "dashboards");
  if (v === "dashboards") loadDashboards(); else turns.forEach(t => t.view?.draw?.());
  history.replaceState(null, "", v === "dashboards" ? "#dashboards" : turns.length ? "#" + session : location.pathname);
}
document.querySelectorAll("[data-view]").forEach(b => (b.onclick = () => setView(b.dataset.view)));
$("boards").onclick = e => { e.preventDefault(); if (small()) showSide(false); setView("dashboards"); };

function setMode(m) {
  mode = m;
  document.querySelectorAll("[data-mode]").forEach(b => b.setAttribute("aria-pressed", b.dataset.mode === m));
  $("input").placeholder = m === "chat" ? "Ask in English, Urdu or Roman Urdu" : "What should be on it? One topic, or: Page 1 Customers: pie chart of customers per province, table of ... Page 2 Loans: ...";
}
document.querySelectorAll("[data-mode]").forEach(b => (b.onclick = () => { setMode(b.dataset.mode); $("input").focus(); }));
setMode("chat");

/* ---------- the panel with all chats and dashboards ---------- */
const small = () => innerWidth <= 760;
function showSide(open) {
  document.body.classList.toggle("closed", !open);
  $("open").setAttribute("aria-expanded", open);
  if (!small()) try { localStorage.setItem("bank-side", open ? "open" : ""); } catch { /* a private window */ }
}
$("open").onclick = () => { showSide(document.body.classList.contains("closed")); turns.forEach(t => t.view?.draw?.()); };
$("more").onclick = e => { e.stopPropagation(); showSide(true); };
document.addEventListener("click", e => { if (small() && !e.target.closest("#side, #open")) showSide(false); });
try { showSide(!small() && localStorage.getItem("bank-side") === "open"); } catch { showSide(false); }

function drawChats() {
  $("chats").replaceChildren(...chats.map(x => {
    const row = el("div", { class: "chat-row" + (x.id === session ? " on" : "") }), name = el("button", { class: "name", title: x.title }, x.title), drop = el("button", { class: "drop", "aria-label": "Delete this chat", title: "Delete" }, "✕");
    name.onclick = () => openChat(x);
    drop.onclick = e => {
      e.stopPropagation();
      if (busy) return;
      if (drop.textContent === "✕") { drop.textContent = "Delete?"; setTimeout(() => (drop.textContent = "✕"), 4000); return; }
      chats = chats.filter(y => y !== x);
      save();
      if (x.id === session) startNew(); else drawChats();
    };
    row.append(name, drop);
    return row;
  }));
  if (!chats.length) $("chats").append(el("p", { class: "muted" }, "Your chats will be listed here."));
  drawRecent();
}
function openChat(x) {
  if (busy) return;
  session = x.id;
  turns = x.turns;
  $("log").replaceChildren();
  document.body.classList.remove("empty");
  turns.forEach(t => { if (!t.reply) t.reply = { type: "error", text: "This question was interrupted. Ask it again." }; drawTurn(t); });
  turns.forEach(t => t.view.draw?.());
  if (small()) showSide(false);
  drawChats();
  setView("chat");
  toEnd();
}
function startNew() {
  if (busy) return;
  turns = [];
  session = newSession();
  hello();
  drawChats();
  setView("chat");
  if (small()) showSide(false);
  input.focus();
}
/* The page is new after Ctrl+F5, the server only after a restart. Say so when the two do not match. */
function checkServer() {
  call("/health").then(h => {
    $("model").textContent = h.llm.split(" / ").pop();
    $("status").hidden = false;
    const old = !h.charts || !h.pages || typeof CHARTS === "undefined" || Object.keys(CHARTS).some(k => !h.charts.includes(k));
    $("stale").hidden = !(old || h.restart_needed);
    $("stale").textContent = h.restart_needed ? "The Python files changed after the server started. Stop uvicorn with Ctrl+C and start it again."
      : "The server and this page are different versions. Replace all the files of the last update, then restart uvicorn and press Ctrl+F5.";
  }).catch(() => { $("status").hidden = true; /* the next question shows the error */ });
}
checkServer();
addEventListener("focus", checkServer);

const input = $("input");
const grow = () => { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight + 2, 160) + "px"; };
input.addEventListener("input", grow);
input.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("form").requestSubmit(); } });
$("form").onsubmit = e => { e.preventDefault(); if (busy) return; const text = input.value; input.value = ""; grow(); send(text); };
$("form").addEventListener("click", e => { if (!e.target.closest("button")) input.focus(); });
$("new").onclick = startNew;

const asked = chats.find(x => "#" + x.id === location.hash), list = location.hash === "#dashboards";
if (asked) openChat(asked); else { hello(); drawChats(); if (list) setView("dashboards"); }
loadDashboards();
let width = innerWidth, timer;
addEventListener("resize", () => { if (innerWidth !== width) { width = innerWidth; clearTimeout(timer); timer = setTimeout(() => turns.forEach(t => t.view?.draw?.()), 100); } });
