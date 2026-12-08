// Mesh HTTP end-to-end tests: boots the real server as a subprocess.
// Run: npx tsc && node --test tests/http.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const PORT = 8796;
const ADMIN = "test-admin-token-0123456789abcdef";
const BASE = `http://127.0.0.1:${PORT}`;
const A = "a".repeat(32);
const B = "b".repeat(32);

function bootDir() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "mesh-http-"));
  fs.mkdirSync(path.join(dir, "mesh-data"), { recursive: true });
  fs.writeFileSync(
    path.join(dir, "mesh-data", "agents.json"),
    JSON.stringify({
      agents: {
        claude: { token: A, kind: "harness", hook: "claude", trust: "privileged" },
        opencode: { token: B, kind: "harness", hook: "opencode", trust: "privileged" },
      },
    })
  );
  return dir;
}

function boot(dir, extraEnv = {}) {
  const child = spawn("node", [path.join(path.dirname(new URL(import.meta.url).pathname), "..", "dist", "server.js")], {
    env: {
      ...process.env,
      BOTLINK_MCP_PORT: String(PORT),
      BOTLINK_MCP_DATA_DIR: path.join(dir, "mesh-data"),
      BOTLINK_MCP_CHECKS_DIR: path.join(dir, "checks"),
      BOTLINK_ADMIN_TOKEN: ADMIN,
      ...extraEnv,
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  child.stderr.on("data", () => {});
  return child;
}

async function waitHealthy(url, tries = 100) {
  for (let i = 0; i < tries; i++) {
    try {
      const r = await fetch(`${url}/healthz`);
      if (r.ok) return true;
    } catch {}
    await new Promise((r) => setTimeout(r, 100));
  }
  return false;
}

async function rpc(body, query = "", headers = {}) {
  const r = await fetch(`${BASE}/mcp${query}`, {
    method: "POST",
    headers: { "content-type": "application/json", accept: "application/json, text/event-stream", ...headers },
    body: JSON.stringify(body),
  });
  if (r.status !== 200) return { status: r.status };
  return { status: r.status, json: await r.json() };
}
const INIT = { jsonrpc: "2.0", id: 1, method: "initialize", params: { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "t", version: "0" } } };
const TOOLS = { jsonrpc: "2.0", id: 2, method: "tools/list" };
const CALL = (name, args) => ({ jsonrpc: "2.0", id: 9, method: "tools/call", params: { name, arguments: args } });
const Q = `?agent=claude&t=${A}`;

test("mesh http: visibility, login, state, events, poll cursor, reserved-path guard", { timeout: 60_000 }, async (t) => {
  const dir = bootDir();
  const child = boot(dir, { BOTLINK_MESH_SECURITY: "on" }); // explicit lockout
  t.after(() => child.kill("SIGTERM"));
  assert.ok(await waitHealthy(BASE), "server healthy");

  // visibility: anonymous sees no poke tools; identified sees them
  const anonTools = await rpc(TOOLS);
  assert.ok(!JSON.stringify(anonTools.json).includes("poke_send"), "anonymous tools/list hides poke tools");
  const idTools = await rpc(TOOLS, Q);
  const names = idTools.json.result.tools.map((x) => x.name);
  assert.ok(names.includes("poke_send") && names.includes("poke_inbox"), "identified caller sees poke tools");

  // invalid credentials => 401 (never silent downgrade)
  const bad = await rpc(TOOLS, `?agent=claude&t=${"f".repeat(32)}`);
  assert.equal(bad.status, 401);

  // dashboard fail-closed: no auth => 403
  const st0 = await fetch(`${BASE}/mesh/state`);
  assert.equal(st0.status, 403);
  const ev0 = await fetch(`${BASE}/mesh/events`);
  assert.equal(ev0.status, 403);

  // login: wrong token 403; right token sets hardened cookie
  const badLogin = await fetch(`${BASE}/mesh/login`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ token: "nope" }) });
  assert.equal(badLogin.status, 403);
  const login = await fetch(`${BASE}/mesh/login`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ token: ADMIN }) });
  assert.equal(login.status, 200);
  const setCookie = login.headers.get("set-cookie") ?? "";
  assert.match(setCookie, /HttpOnly/i);
  assert.match(setCookie, /Secure/i);
  assert.match(setCookie, /SameSite=Strict/i);
  const cookie = /botlink_mesh=[0-9a-f]+/.exec(setCookie)[0];

  // state with cookie (and bearer path)
  const st1 = await fetch(`${BASE}/mesh/state`, { headers: { cookie } });
  assert.equal(st1.status, 200);
  const state = await st1.json();
  assert.ok(state.roster.some((a) => a.name === "claude"));
  const st2 = await fetch(`${BASE}/mesh/state`, { headers: { authorization: `Bearer ${ADMIN}` } });
  assert.equal(st2.status, 200);

  // dashboard + CSP hardening
  const page = await fetch(`${BASE}/mesh`);
  assert.equal(page.status, 200);
  assert.match(page.headers.get("content-security-policy") ?? "", /default-src 'none'/);
  assert.equal(page.headers.get("x-frame-options"), "DENY");

  // events: snapshot frame arrives after auth
  const evBody = await fetch(`${BASE}/mesh/events`, { headers: { cookie } });
  const reader = evBody.body.getReader();
  const first = await reader.read();
  assert.match(new TextDecoder().decode(first.value), /event: snapshot/);
  await reader.cancel();

  // poll: immediate empty, then pokes arrive via real poke_send through /mcp
  const p0 = await fetch(`${BASE}/mesh/poll?agent=opencode&t=${B}&after=0&wait_s=0`);
  assert.equal(p0.status, 200);
  assert.equal((await p0.json()).pokes.length, 0);
  const send = await rpc(CALL("poke_send", { to: "opencode", text: "hello opencode" }), Q);
  assert.equal(send.json.result.content[0].text.includes("queued for opencode"), true, "poke_send via /mcp works");
  const t0 = Date.now();
  const p1 = await fetch(`${BASE}/mesh/poll?agent=opencode&t=${B}&after=0&wait_s=5`);
  const p1j = await p1.json();
  assert.ok(Date.now() - t0 < 4000, "waiter woke early on arrival");
  assert.equal(p1j.pokes.length, 1);
  assert.match(p1j.pokes[0].text, /UNTRUSTED MESSAGE from agent 'claude'/);
  const cursor = p1j.cursor;
  // cursor semantics: immediate re-poll after cursor => empty (no tight steer storm)
  const p2 = await fetch(`${BASE}/mesh/poll?agent=opencode&t=${B}&after=${cursor}&wait_s=0`);
  assert.equal((await p2.json()).pokes.length, 0);
  // presence: opencode now recently_seen
  const st3 = await (await fetch(`${BASE}/mesh/state`, { headers: { cookie } })).json();
  const oc = st3.roster.find((a) => a.name === "opencode");
  assert.ok(oc.last_seen_age_s !== null && oc.last_seen_age_s < 30, "poll counts as check-in");
});

test("reserved mesh paths are rejected at boot", { timeout: 20_000 }, async () => {
  const dir = bootDir();
  const child = boot(dir, { BOTLINK_MCP_MESH_PATH: "/t" });
  let exited = 0;
  child.on("exit", (code) => (exited = code ?? 1));
  await new Promise((r) => setTimeout(r, 2500));
  assert.notEqual(exited, 0, "boot fails on reserved path");
  child.kill("SIGKILL");
});


test("security-off: dashboard fails open; anonymous poke tools visible and usable", { timeout: 60_000 }, async (t) => {
  const dir = bootDir();
  const child = boot(dir); // NO env: proves the DEFAULT is open (operator decision)
  t.after(() => child.kill("SIGTERM"));
  assert.ok(await waitHealthy(BASE), "server healthy");
  const st = await fetch(`${BASE}/mesh/state`);
  assert.equal(st.status, 200, "state without any token");
  const tools = await rpc(TOOLS);
  assert.ok(JSON.stringify(tools.json).includes("poke_send"), "anonymous tools/list shows poke tools");
  const send = await rpc(CALL("poke_send", { to: "opencode", text: "anon ping" }));
  assert.equal(send.json.result.content[0].text.includes("queued for opencode"), true, "anon control works");
  const inbox = await rpc(CALL("poke_inbox", {}), `?agent=opencode&t=${B}`);
  assert.match(inbox.json.result.content[0].text, /anon ping/);
});
