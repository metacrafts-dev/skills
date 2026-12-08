// Completion reconciler tests (node:test, zero deps). Run after `npx tsc`:
//   node --test tests/reconciler.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const { startReconciler } = await import("../dist/mesh/reconciler.js");
const { openStore, loadRegistry } = await import("../dist/mesh/store.js");

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const mkdirs = (...parts) => fs.mkdirSync(path.join(...parts), { recursive: true });

// Fixture: botlink data dir (<dir>/botlink) + mesh store (<dir>/mesh-data).
function fixture() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "mesh-recon-"));
  const dataDir = path.join(dir, "botlink");
  mkdirs(dataDir, "tasks");
  // registry accessor is live; tests never depend on it for routing.
  const registry = () => loadRegistry(path.join(dir, "registry")).agents;
  const store = openStore(path.join(dir, "mesh-data"));
  return { dir, dataDir, registry, store };
}

function taskDir(dataDir, taskId) {
  const d = path.join(dataDir, "tasks", taskId);
  mkdirs(d, "diffs");
  return d;
}

function writePatch(dataDir, taskId, name, body = "diff --git a/x b/x\n") {
  const p = path.join(taskDir(dataDir, taskId), "diffs", name);
  fs.writeFileSync(p, body);
  return p;
}

// Start with epoch=0 and wait until `n` scans have happened; stop before assertions.
async function run(cfg, scans = 3, intervalMs = 25) {
  const h = startReconciler({ ...cfg, intervalMs });
  await sleep(intervalMs * scans + 20);
  h.stop();
}

const pokesTo = (store, who) => store.listPokes(who, { unreadOnly: false, limit: 200, after: 0 }).pokes;
const botlinkPokes = (store, who) => pokesTo(store, who).filter((p) => p.sender === "botlink");

test("patch present BEFORE start (downtime) → exactly one completion poke to creator", async () => {
  const { dataDir, registry, store } = fixture();
  const task = "20261208-downtime-task-aaaa";
  const name = "20261208-051737-gemini-web.patch";
  writePatch(dataDir, task, name);
  store.insertDelegation({ taskId: task, createdBy: "claude", recipient: null, title: "review" });

  await run({ store, dataDir, epochMs: 0, registry });

  const pokes = botlinkPokes(store, "claude");
  assert.equal(pokes.length, 1, "exactly one poke");
  assert.equal(pokes[0].sender, "botlink");
  assert.equal(pokes[0].taskId, task);
  assert.match(pokes[0].text, /\(unverified\)/);
  assert.match(pokes[0].text, /gemini-web \(unverified\)/);
  assert.match(pokes[0].text, /diff posted by/);
  assert.match(pokes[0].text, new RegExp(name.replace(/[.-]/g, "\\$&")));
});

test("re-scan → NO second poke (seenCompletion dedupe across reconciles)", async () => {
  const { dataDir, registry, store } = fixture();
  const task = "20261208-rescan-task-bbbb";
  writePatch(dataDir, task, "20261208-060000-spark.patch");
  store.insertDelegation({ taskId: task, createdBy: "claude", recipient: null, title: "t" });

  await run({ store, dataDir, epochMs: 0, registry }, 4);
  assert.equal(botlinkPokes(store, "claude").length, 1);
  // A second reconciler cycle (a restart) must not re-poke either.
  await run({ store, dataDir, epochMs: 0, registry }, 2);
  assert.equal(botlinkPokes(store, "claude").length, 1, "no duplicate after restart");
});

test("patch still growing between scans → no poke until stable, then exactly one", async () => {
  const { dataDir, registry, store } = fixture();
  const task = "20261208-growing-task-cccc";
  const file = writePatch(dataDir, task, "20261208-070000-neon.patch", "a");
  store.insertDelegation({ taskId: task, createdBy: "claude", recipient: null, title: "t" });

  const intervalMs = 80;
  const h = startReconciler({ store, dataDir, epochMs: 0, registry, intervalMs });
  try {
    // Append between each scan, so size/mtime never matches two consecutive
    // scans: scan 1 seen, scan 2 differs (seen), scan 3 differs (seen again).
    await sleep(intervalMs / 2);
    fs.appendFileSync(file, " b");
    await sleep(intervalMs);
    assert.equal(botlinkPokes(store, "claude").length, 0, "unstable file is never emitted");
    fs.appendFileSync(file, " c");
    await sleep(intervalMs);
    assert.equal(botlinkPokes(store, "claude").length, 0, "still unstable across two scans");
    // Stop changing it: two consecutive equal scans complete the candidate.
    await sleep(intervalMs * 3);
    const after = botlinkPokes(store, "claude");
    assert.equal(after.length, 1, "poked exactly once once stable");
    await sleep(intervalMs * 2);
    assert.equal(botlinkPokes(store, "claude").length, 1, "and never again");
  } finally {
    h.stop();
  }
});

test("pr-harvest filename → harvest batch, never 'diff posted'", async () => {
  const { dataDir, registry, store } = fixture();
  const task = "20261208-pr-harvest-task-dddd";
  writePatch(dataDir, task, "20261208-080000-pr123.patch", "pr diff");
  store.insertDelegation({ taskId: task, createdBy: "claude", recipient: null, title: "t" });

  await run({ store, dataDir, epochMs: 0, registry });

  const pokes = botlinkPokes(store, "claude");
  assert.equal(pokes.length, 1);
  assert.match(pokes[0].text, /harvest batch/);
  assert.doesNotMatch(pokes[0].text, /diff posted/);
});

test("two new patches, same task, same scan → ONE coalesced poke mentioning 2", async () => {
  const { dataDir, registry, store } = fixture();
  const task = "20261208-coalesce-task-eeee";
  writePatch(dataDir, task, "20261208-090000-spark.patch", "one");
  writePatch(dataDir, task, "20261208-090500-neon.patch", "two");
  store.insertDelegation({ taskId: task, createdBy: "claude", recipient: null, title: "t" });

  await run({ store, dataDir, epochMs: 0, registry });

  const pokes = botlinkPokes(store, "claude");
  assert.equal(pokes.length, 1, "one poke per task per scan");
  assert.match(pokes[0].text, /2 new patch\(es\)/);
  assert.match(pokes[0].text, /spark/);
  assert.match(pokes[0].text, /neon/);
});

test("failed task via meta.json (no patch) → one status poke", async () => {
  const { dataDir, registry, store } = fixture();
  const task = "20261208-failed-task-ffff";
  const d = taskDir(dataDir, task);
  fs.writeFileSync(path.join(d, "meta.json"), JSON.stringify({ state: "failed", model_hint: "spark" }));
  store.insertDelegation({ taskId: task, createdBy: "claude", recipient: null, title: "t" });

  await run({ store, dataDir, epochMs: 0, registry });

  const pokes = botlinkPokes(store, "claude");
  assert.equal(pokes.length, 1);
  assert.match(pokes[0].text, /failed/);
  assert.match(pokes[0].text, new RegExp(task));
});

test("delegation created BEFORE epochMs → no poke", async () => {
  const { dataDir, registry, store } = fixture();
  const task = "20261208-pre-epoch-task-9999";
  writePatch(dataDir, task, "20261208-100000-spark.patch");
  store.insertDelegation({ taskId: task, createdBy: "claude", recipient: null, title: "t" });
  // epoch in the future: the delegation (ts=now) predates it.
  await run({ store, dataDir, epochMs: Date.now() + 60_000, registry });
  assert.equal(botlinkPokes(store, "claude").length, 0);
});

test("no delegation at all → no poke, and the file is not re-emitted later", async () => {
  const { dataDir, registry, store } = fixture();
  const task = "20261208-untracked-task-1111";
  writePatch(dataDir, task, "20261208-110000-spark.patch");

  await run({ store, dataDir, epochMs: 0, registry });
  assert.equal(pokesTo(store, "claude").length, 0);

  // A delegation appearing later does NOT recreate the poke: it was seen.
  store.insertDelegation({ taskId: task, createdBy: "claude", recipient: null, title: "late" });
  await run({ store, dataDir, epochMs: 0, registry });
  assert.equal(pokesTo(store, "claude").length, 0, "seen recorded at first sight");
});
