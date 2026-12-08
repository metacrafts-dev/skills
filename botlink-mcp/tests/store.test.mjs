// Mesh store + registry tests (node:test, zero deps). Run: node --test tests/store.test.mjs
// (imports the compiled dist — build with `npx tsc` first)
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const { openStore, loadRegistry, isValidAgentName, NAME_RE } = await import("../dist/mesh/store.js");

function tmp() {
  return fs.mkdtempSync(path.join(os.tmpdir(), "mesh-store-"));
}

test("agent name validation", () => {
  for (const bad of ["../x", "a/b", ".hidden", "A", "a".repeat(65), "", "a b", "a$b"]) {
    assert.equal(isValidAgentName(bad), false, `should reject ${JSON.stringify(bad)}`);
  }
  for (const good of ["a", "claude", "claude-orchard-1", "agy-2", "opencode_1", "a.b.c", "x".repeat(64)]) {
    assert.equal(isValidAgentName(good), true, `should accept ${JSON.stringify(good)}`);
  }
  assert.match("claude-orchard-1", NAME_RE);
});

test("pokes: insert, peek (unread = unacked), ack advances only via ack", () => {
  const dir = tmp();
  const s = openStore(dir);
  const a = s.insertPoke({ sender: "claude", recipient: "opencode", text: "hello", taskId: null });
  const b = s.insertPoke({ sender: "claude", recipient: "opencode", text: "world", taskId: null });
  assert.equal(b, a + 1);
  let { pokes, hasMore } = s.listPokes("opencode", { unreadOnly: true, limit: 10, after: 0 });
  assert.equal(pokes.length, 2);
  assert.deepEqual(pokes.map((p) => p.state), ["unread", "unread"]);
  s.ackPokes("opencode", [a]);
  ({ pokes, hasMore } = s.listPokes("opencode", { unreadOnly: true, limit: 10, after: 0 }));
  assert.deepEqual(pokes.map((p) => p.seq), [b]); // acked one no longer unread
  ({ pokes } = s.listPokes("opencode", { unreadOnly: false, limit: 10, after: 0 }));
  assert.equal(pokes.find((p) => p.seq === a).state, "acked"); // row kept, no pruning
});

test("concurrent interleaved writes lose nothing", async () => {
  const s = openStore(tmp());
  const ops = [];
  for (let i = 0; i < 5; i++) ops.push(() => s.insertPoke({ sender: "claude", recipient: "agy", text: `m${i}` }));
  ops.push(() => s.listPokes("agy", { unreadOnly: true, limit: 10, after: 0 }));
  ops.push(() => s.ackPokes("agy", [1, 2]));
  ops.push(() => s.insertPoke({ sender: "agy", recipient: "claude", text: "reply" }));
  // fire all in the same tick; store calls are synchronous => serialized by SQLite
  const seqs = ops.slice(0, 5).map((op) => op()); // 5 inserts -> seq numbers
  const listed = ops[5]();
  const acked = ops[6]();
  ops[7](); // reply insert
  assert.equal(seqs.every((n) => typeof n === "number"), true);
  assert.equal(listed.pokes.length >= 0, true);
  assert.equal(acked, 2);
  const all = s.listPokes("agy", { unreadOnly: false, limit: 100, after: 0 }).pokes;
  assert.equal(all.length, 5); // all five agy-bound pokes survive
  assert.equal(all.filter((p) => p.state === "acked").length, 2);
  assert.equal(s.listPokes("claude", { unreadOnly: true, limit: 10, after: 0 }).pokes.length, 1);
});

test("listPokes pagination: after-cursor, limit, has_more", () => {
  const s = openStore(tmp());
  for (let i = 0; i < 5; i++) s.insertPoke({ sender: "claude", recipient: "opencode", text: `m${i}` });
  const p1 = s.listPokes("opencode", { unreadOnly: true, limit: 2, after: 0 });
  assert.deepEqual(p1.pokes.map((p) => p.seq), [1, 2]);
  assert.equal(p1.hasMore, true);
  const p2 = s.listPokes("opencode", { unreadOnly: true, limit: 2, after: 2 });
  assert.deepEqual(p2.pokes.map((p) => p.seq), [3, 4]);
  assert.equal(p2.hasMore, true);
  const p3 = s.listPokes("opencode", { unreadOnly: true, limit: 2, after: 4 });
  assert.deepEqual(p3.pokes.map((p) => p.seq), [5]);
  assert.equal(p3.hasMore, false);
});

test("seenCompletion dedupes exactly once per key", () => {
  const s = openStore(tmp());
  assert.equal(s.seenCompletion("t1/20261208-051737-x.patch"), true);
  assert.equal(s.seenCompletion("t1/20261208-051737-x.patch"), false);
  assert.equal(s.seenCompletion("t1/other.patch"), true);
});

test("delegations: insert, get, state transitions, listOpen by creator", () => {
  const s = openStore(tmp());
  s.insertDelegation({ taskId: "20261208-foo", createdBy: "claude", recipient: "opencode", title: "Fix thing" });
  s.insertDelegation({ taskId: "20261208-bar", createdBy: "claude", recipient: "agy", title: "Other" });
  const d = s.getDelegation("20261208-foo");
  assert.equal(d.createdBy, "claude");
  assert.equal(d.state, "open");
  s.setDelegationState("20261208-foo", "replied");
  assert.equal(s.getDelegation("20261208-foo").state, "replied");
  const open = s.listOpenDelegationsCreatedBy("claude");
  assert.deepEqual(open.map((x) => x.taskId), ["20261208-bar"]);
  assert.equal(s.getDelegation("missing"), undefined);
});

test("pokeCountBySender counts within window", () => {
  const s = openStore(tmp());
  for (let i = 0; i < 3; i++) s.insertPoke({ sender: "spammy", recipient: "claude", text: "x" });
  s.insertPoke({ sender: "calm", recipient: "claude", text: "y" });
  assert.equal(s.pokeCountBySender("spammy", Date.now() - 60_000), 3);
  assert.equal(s.pokeCountBySender("calm", Date.now() - 60_000), 1);
  assert.equal(s.pokeCountBySender("spammy", Date.now() + 60_000), 0);
});

test("presence: touch + list with poll_conn", () => {
  const s = openStore(tmp());
  s.touchPresence("claude", true);
  s.touchPresence("agy");
  s.touchPresence("claude", false); // latest wins
  const rows = Object.fromEntries(s.listPresence().map((r) => [r.agent, r]));
  assert.equal(rows.claude.pollConn, 0);
  assert.equal(rows.agy.pollConn, 0);
  assert.ok(rows.claude.lastSeenMs > 0);
});

test("WAL mode is on", () => {
  const s = openStore(tmp());
  assert.equal(s.journalMode(), "wal");
});

test("registry: loads, validates entries, caches last-known-good across parse errors", () => {
  const dir = tmp();
  const regPath = path.join(dir, "agents.json");
  const good = {
    agents: {
      claude: { token: "a".repeat(32), kind: "harness", hook: "claude", trust: "privileged" },
      bad: { token: "../escape", kind: "harness" }, // invalid token+name -> skipped
      opencode: { token: "b".repeat(32), kind: "harness", hook: "opencode", ocSession: "sess-1" },
    },
  };
  fs.writeFileSync(regPath, JSON.stringify(good));
  const r1 = loadRegistry(dir);
  assert.equal(r1.error, undefined);
  assert.equal(r1.agents.size, 4); // claude + opencode + built-in botlink + anon
  assert.ok(r1.agents.has("botlink"));
  assert.equal(r1.agents.get("botlink").kind, "system");
  assert.equal(r1.agents.get("claude").trust, "privileged");
  assert.equal(r1.agents.get("opencode").ocSession, "sess-1");

  fs.writeFileSync(regPath, "{ this is not json"); // operator mid-edit
  const r2 = loadRegistry(dir);
  assert.ok(r2.error, "parse error reported");
  assert.equal(r2.agents.size, 4, "last-known-good registry survives");
  assert.ok(r2.agents.has("claude"));
});

test("registry: wrong-token 401 material is not silently accepted", () => {
  const dir = tmp();
  fs.writeFileSync(path.join(dir, "agents.json"), JSON.stringify({
    agents: { evil: { token: "../etc/passwd", kind: "harness" } },
  }));
  const r = loadRegistry(dir);
  assert.ok(!r.agents.has("evil"));
});
