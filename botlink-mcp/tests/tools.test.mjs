// Mesh tools tests: registration visibility, honest delivery, caps, peek/ack.
// Run: npx tsc -p tsconfig.mesh.json && node --test tests/tools.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";

const { registerMeshTools, linkDelegationAndPoke, POKE_TOOL_NAMES } = await import("../dist/mesh/tools.js");
const { openStore, loadRegistry } = await import("../dist/mesh/store.js");
const { notify } = await import("../dist/mesh/wake.js");

function fixture() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "mesh-tools-"));
  fs.writeFileSync(
    path.join(dir, "agents.json"),
    JSON.stringify({
      agents: {
        claude: { token: "a".repeat(32), kind: "harness", hook: "claude", trust: "privileged" },
        opencode: { token: "b".repeat(32), kind: "harness", hook: "opencode", trust: "privileged", ocSession: "sess-1" },
        webbie: { token: "e".repeat(32), kind: "web", hook: "none", trust: "untrusted" },
        humanx: { token: "f".repeat(32), kind: "human", hook: "none" },
        laptop: { token: "c".repeat(32), kind: "remote", hook: "none", trust: "normal" },
      },
    })
  );
  const { agents } = loadRegistry(dir);
  const store = openStore(path.join(dir, "mesh-data"), (row) => notify(row.recipient, row));
  return { dir, registry: agents, store };
}

function fakeServer() {
  const tools = {};
  return {
    tools,
    registerTool(name, cfg, handler) {
      tools[name] = { cfg, handler };
    },
  };
}

test("registerMeshTools registers exactly the 7 poke tools", () => {
  const { registry, store } = fixture();
  const s = fakeServer();
  registerMeshTools(s, { store, registry, caller: registry.get("claude") });
  assert.deepEqual(Object.keys(s.tools).sort(), [...POKE_TOOL_NAMES].sort());
});

test("poke_send: honest delivery classes", async () => {
  const { registry, store } = fixture();
  const s = fakeServer();
  registerMeshTools(s, { store, registry, caller: registry.get("claude") });
  const send = s.tools.poke_send.handler;

  // boundary wake (claude hook, no push)
  const r1 = await send({ to: "claude", text: "note" }); // sender=claude to self
  assert.match(r1.content[0].text, /queued for claude/);
  assert.match(r1.content[0].text, /surfaced at next turn boundary \(claude hook\)/);

  // logged recipient (web) — wait: web-kind can never be sent to? canSend blocks WEB *senders*;
  // sending TO a web agent is allowed and labeled.
  const r2 = await send({ to: "webbie", text: "hi" });
  assert.match(r2.content[0].text, /will not react; a human must relay/);

  const r3 = await send({ to: "humanx", text: "hi" });
  assert.match(r3.content[0].text, /a human must relay/);

  const r4 = await send({ to: "laptop", text: "hi" });
  assert.match(r4.content[0].text, /poll-only/);
});

test("poke_send: push to opencode is real, wrapped, and honestly reported", async (t) => {
  const { registry, store } = fixture();
  const pushes = [];
  let srv;
  const origin = await new Promise((resolve) => {
    srv = http.createServer((req, res) => {
      let body = "";
      req.on("data", (c) => (body += c));
      req.on("end", () => {
        pushes.push({ url: req.url, body: JSON.parse(body) });
        res.writeHead(200, { "content-type": "application/json" });
        res.end("{}");
      });
    });
    srv.listen(0, "127.0.0.1", () => resolve(`http://127.0.0.1:${srv.address().port}`));
  });
  t.after(() => srv.close());
  const s = fakeServer();
  registerMeshTools(s, { store, registry, caller: registry.get("claude"), openCodeOrigin: origin });
  const r = await s.tools.poke_send.handler({ to: "opencode", text: 'x"$(touch /tmp/pwned)"\nnext' });
  assert.match(r.content[0].text, /woken via push \(opencode session sess-1\)/);
  assert.equal(pushes.length, 1);
  assert.match(pushes[0].url, /\/api\/session\/sess-1\/prompt$/);
  assert.equal(pushes[0].body.delivery, "steer");
  assert.match(pushes[0].body.text, /\[UNTRUSTED MESSAGE from agent 'claude'/);
  assert.match(pushes[0].body.text, /touch \/tmp\/pwned/); // data still there, framed
  assert.equal(fs.existsSync("/tmp/pwned"), false, "poke text is data, never executed");
});

test("poke_send: oversized text rejected; unknown recipient rejected", async () => {
  const { registry, store } = fixture();
  const s = fakeServer();
  registerMeshTools(s, { store, registry, caller: registry.get("claude") });
  const r1 = await s.tools.poke_send.handler({ to: "opencode", text: "x".repeat(8193) });
  assert.equal(r1.isError, true);
  const r2 = await s.tools.poke_send.handler({ to: "nope", text: "x" });
  assert.equal(r2.isError, true);
});

test("poke_inbox: peek-only, budget pagination with has_more, my_pending", async () => {
  const { registry, store } = fixture();
  const s = fakeServer();
  registerMeshTools(s, { store, registry, caller: registry.get("opencode") });
  // 6 pokes of ~8 KB from claude: 48 KB total > 40 KB budget
  for (let i = 0; i < 6; i++) store.insertPoke({ sender: "claude", recipient: "opencode", text: "m".repeat(8000) });
  store.insertDelegation({ taskId: "20261208-t1", createdBy: "opencode", recipient: "claude", title: "outbound" });
  const r = await s.tools.poke_inbox.handler({ unread_only: true, limit: 20, after: 0 });
  const payload = JSON.parse(r.content[0].text);
  assert.equal(payload.has_more, true, "budget forces pagination");
  assert.ok(payload.pokes.length >= 4 && payload.pokes.length < 6, `fit ${payload.pokes.length} under budget`);
  for (const p of payload.pokes) assert.match(p.text, /\[UNTRUSTED MESSAGE/); // framing intact
  const all = store.listPokes("opencode", { unreadOnly: false, limit: 100, after: 0 }).pokes;
  assert.equal(all.length, 6, "no rows lost to pagination");
  assert.deepEqual(payload.my_pending.map((d) => d.taskId), ["20261208-t1"]);
  // peek-only: everything still unread
  assert.equal(store.listPokes("opencode", { unreadOnly: true, limit: 10, after: 0 }).pokes.length, 6);
});

test("poke_ack then unread empty; reply scoping + dead-ends", async () => {
  const { registry, store } = fixture();
  const s = fakeServer();
  registerMeshTools(s, { store, registry, caller: registry.get("claude") });
  const seq = store.insertPoke({ sender: "opencode", recipient: "claude", text: "task done" });
  const ack = await s.tools.poke_ack.handler({ ids: [seq] });
  assert.match(ack.content[0].text, /^1 pokes acked$/);
  assert.equal(store.listPokes("claude", { unreadOnly: true, limit: 10, after: 0 }).pokes.length, 0);

  // reply to own-inbox poke works; replying to another agent's poke fails
  const seq2 = store.insertPoke({ sender: "opencode", recipient: "claude", text: "again" });
  const rep = await s.tools.poke_reply.handler({ poke_id: seq2, text: "thanks" });
  assert.match(rep.content[0].text, /reply #\d+ queued to opencode/);
  const foreign = store.insertPoke({ sender: "claude", recipient: "opencode", text: "for opencode only" });
  const rbad = await s.tools.poke_reply.handler({ poke_id: foreign, text: "sneak" });
  assert.equal(rbad.isError, true);

  // completion pokes (sender botlink) dead-end, stated
  const comp = store.insertPoke({ sender: "botlink", recipient: "claude", text: "diff posted by gemini-web on t1" });
  const rbot = await s.tools.poke_reply.handler({ poke_id: comp, text: "nice" });
  assert.equal(rbot.isError, true);
  assert.match(rbot.content[0].text, /dead-end/);
});

test("poke_wait resolves fast when a poke arrives; peek-only", async () => {
  const { registry, store } = fixture();
  const s = fakeServer();
  registerMeshTools(s, { store, registry, caller: registry.get("claude") });
  const started = Date.now();
  const p = s.tools.poke_wait.handler({ timeout_s: 25 });
  await new Promise((r) => setTimeout(r, 150));
  store.insertPoke({ sender: "opencode", recipient: "claude", text: "wake up" });
  const r = await p;
  assert.ok(Date.now() - started < 3000, "resolved on arrival, not after timeout");
  const payload = JSON.parse(r.content[0].text);
  assert.equal(payload.arrived.length, 1);
  assert.equal(store.listPokes("claude", { unreadOnly: true, limit: 10, after: 0 }).pokes.length, 1, "peek-only");
});

test("poke_agents roster: wake classes + liveness + pending counts", async () => {
  const { registry, store } = fixture();
  const s = fakeServer();
  registerMeshTools(s, { store, registry, caller: registry.get("claude") });
  store.insertDelegation({ taskId: "20261208-t2", createdBy: "claude", recipient: "opencode", title: "x" });
  const r = await s.tools.poke_agents.handler({});
  const roster = JSON.parse(r.content[0].text).agents;
  const by = Object.fromEntries(roster.map((a) => [a.name, a]));
  assert.equal(by.opencode.wake, "none", "no OPENCODE_ORIGIN configured -> honest 'none', not a promised wake");
  assert.equal(by.webbie.wake, "logged");
  assert.equal(by.humanx.wake, "logged");
  assert.equal(by.laptop.wake, "poll");
  assert.equal(by.opencode.pending_for_them, 1);
  assert.ok(!roster.some((a) => a.name === "botlink"), "system agent not in roster");
});

test("poke_status stores text; create_task `to` helper validates before recording", async () => {
  const { registry, store } = fixture();
  const s = fakeServer();
  registerMeshTools(s, { store, registry, caller: registry.get("claude") });
  const r = await s.tools.poke_status.handler({ text: "rewriting import map" });
  assert.equal(r.content[0].text, "status updated");
  assert.equal(store.listPresence().find((x) => x.agent === "claude").status, "rewriting import map");

  const deps = { store, registry, caller: registry.get("claude") };
  const bad = await linkDelegationAndPoke(deps, "nope", "t9", "http://x/t/9/tok/", "T");
  assert.match(bad, /delegation NOT recorded/);
  const sys = await linkDelegationAndPoke(deps, "botlink", "t9", "http://x/t/9/tok/", "T");
  assert.match(sys, /NOT recorded/);
  const good = await linkDelegationAndPoke(deps, "opencode", "20261208-t9", "https://botlink.bitrails.dev/t/20261208-t9/tok/", "Fix it");
  assert.match(good, /delegation recorded \(#\d+ to opencode\)/);
  assert.equal(store.getDelegation("20261208-t9").createdBy, "claude");
  assert.equal(store.listPokes("opencode", { unreadOnly: true, limit: 10, after: 0 }).pokes.length, 1);
});
