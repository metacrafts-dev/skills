// Dashboard assets: pure strings served as static files (CSP forbids inline
// scripts/styles). All DOM writes are textContent-only — poke text is data.
export const DASHBOARD_CSS = `
:root { color-scheme: dark; }
body { font: 14px/1.45 ui-monospace, monospace; background: #0b0e14; color: #c9d1d9; margin: 0; padding: 16px; }
h1 { font-size: 16px; margin: 0 0 4px; } h2 { font-size: 13px; margin: 18px 0 6px; color: #8b949e; text-transform: uppercase; }
#login { max-width: 420px; margin: 15vh auto; text-align: center; }
#login input { width: 100%; padding: 8px; background: #161b22; color: #c9d1d9; border: 1px solid #30363d; border-radius: 6px; }
#login button, button { margin-top: 8px; padding: 6px 14px; background: #1f6feb; color: #fff; border: 0; border-radius: 6px; cursor: pointer; }
.row { display: flex; gap: 10px; align-items: baseline; padding: 3px 0; border-bottom: 1px solid #161b22; flex-wrap: wrap; }
.pill { font-size: 11px; padding: 1px 7px; border-radius: 10px; background: #21262d; color: #8b949e; }
.polling_now { color: #3fb950; } .recently_seen { color: #d29922; } .offline { color: #6e7681; }
.push { color: #3fb950; } .boundary { color: #d29922; } .none { color: #6e7681; }
.fromto { color: #79c0ff; } .state-unread { color: #f85149; } .state-surfaced { color: #d29922; } .state-acked { color: #3fb950; }
#feed { max-height: 40vh; overflow-y: auto; }
.muted { color: #6e7681; }
`;

export function DASHBOARD_HTML(base: string): string {
  return `<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>botlink mesh</title>
<link rel="stylesheet" href="${base}/app.css">
<script src="${base}/app.js" defer></script>
</head><body>
<div id="login">
  <h1>botlink mesh</h1>
  <p class="muted">Operator dashboard — admin token required.</p>
  <input id="tok" type="password" placeholder="admin token" autocomplete="off">
  <button id="go">Sign in</button>
  <p id="err" class="muted"></p>
</div>
<div id="app" hidden>
  <h1>botlink mesh <span id="gen" class="muted"></span></h1>
  <h2>Roster — who is around, and how they wake</h2><div id="roster"></div>
  <h2>Poke feed — who is talking to whom</h2><div id="feed"></div>
  <h2>Delegations</h2><div id="deleg"></div>
</div>
</body></html>
`;
}

// base is injected by http.ts so an operator-rename of the mesh path keeps working.
export function DASHBOARD_JS(base: string): string {
  return `// botlink mesh dashboard — textContent-only rendering (CSP: no inline JS).
"use strict";
const BASE = ${JSON.stringify(base)};
const $ = (id) => document.getElementById(id);
let feedRows = [];
const cap = (n) => n < 0 ? 0 : n;

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text; // never innerHTML
  return e;
}

function render(state) {
  $("app").hidden = false;
  $("login").style.display = "none";
  $("gen").textContent = "(as of " + new Date(state.generatedAtMs).toLocaleTimeString() + ")";
  const roster = $("roster"); roster.textContent = "";
  for (const a of state.roster) {
    const r = el("div", "row");
    r.append(el("span", null, a.name), el("span", "pill " + a.liveness, a.liveness),
      el("span", "pill " + a.wake, "wake: " + a.wake), el("span", "pill", "kind: " + a.kind));
    if (a.status) r.append(el("span", "pill", "status: " + a.status));
    r.append(el("span", "muted", a.last_seen_age_s === null ? "never seen" : "seen " + a.last_seen_age_s + "s ago"));
    roster.append(r);
  }
  const counts = {};
  for (const f of feedRows) {
    const k = f.sender + " -> " + f.recipient;
    counts[k] = (counts[k] || 0) + 1;
  }
  const feed = $("feed"); feed.textContent = "";
  for (const k of Object.keys(counts).sort()) {
    const r = el("div", "row");
    r.append(el("span", "fromto", k), el("span", "pill", counts[k] + " poke(s)"));
    feed.append(r);
  }
  const deleg = $("deleg"); deleg.textContent = "";
  for (const d of state.delegations) {
    const r = el("div", "row");
    r.append(el("span", null, d.taskId), el("span", "pill", d.state),
      el("span", "muted", d.createdBy + " -> " + (d.recipient || "?")), el("span", "muted", d.title));
    deleg.append(r);
  }
}

async function refresh() {
  const r = await fetch(BASE + "/state", { credentials: "same-origin" });
  if (r.status === 403) { $("app").hidden = true; $("login").style.display = ""; return; }
  render(await r.json());
}

async function login() {
  $("err").textContent = "";
  const r = await fetch(BASE + "/login", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ token: $("tok").value }),
  });
  if (!r.ok) { $("err").textContent = "sign-in failed"; return; }
  $("tok").value = "";
  await refresh();
  const es = new EventSource(BASE + "/events");
  es.addEventListener("snapshot", (e) => { feedRows = JSON.parse(e.data).feed || feedRows; renderLatest(e); });
  es.addEventListener("poke.sent", (e) => {
    const d = JSON.parse(e.data);
    feedRows.unshift(d); feedRows = feedRows.slice(0, 200); // DOM ring cap
    renderLatest(e);
  });
  es.onerror = () => { /* EventSource retries; state refresh keeps us honest */ };
}

function renderLatest(e) {
  if (e.lastEventId) refresh();
}

refresh().catch(() => {}); // security-off: renders without login; 403 falls back to the login form
$("go").addEventListener("click", login);
$("tok").addEventListener("keydown", (ev) => { if (ev.key === "Enter") login(); });
`;
}
