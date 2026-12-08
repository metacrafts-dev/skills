// Identity, ACL and rate-limit tests. Run: npx tsc -p tsconfig.mesh.json && node --test tests/identity.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const { resolveIdentity, canSend, canWake, UNTRUSTED_RATE_LIMIT } = await import("../dist/mesh/identity.js");
const { openStore, loadRegistry } = await import("../dist/mesh/store.js");

function registryWith(defs) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "mesh-id-"));
  fs.writeFileSync(path.join(dir, "agents.json"), JSON.stringify({ agents: defs }));
  return loadRegistry(dir);
}

const DEF = {
  claude: { token: "a".repeat(32), kind: "harness", hook: "claude", trust: "privileged" },
  opencode: { token: "b".repeat(32), kind: "harness", hook: "opencode", trust: "privileged" },
  laptop: { token: "c".repeat(32), kind: "remote", hook: "none", trust: "normal" },
  spam: { token: "d".repeat(32), kind: "remote", hook: "none", trust: "untrusted" },
  gemini: { token: "e".repeat(32), kind: "web", hook: "none", trust: "untrusted" },
};

test("omitted credentials => anonymous; any credential material must match or 401", () => {
  const reg = registryWith(DEF).agents;
  assert.deepEqual(resolveIdentity({ headers: {}, query: {} }, reg).status, "anon");
  // wrong token under a known name => invalid (401), never silent downgrade
  assert.equal(resolveIdentity({ headers: {}, query: { agent: "claude", t: "f".repeat(32) } }, reg).status, "invalid");
  // unknown agent name with any token => invalid
  assert.equal(resolveIdentity({ headers: {}, query: { agent: "ghost", t: "a".repeat(32) } }, reg).status, "invalid");
  // invalid agent name charset => invalid
  assert.equal(resolveIdentity({ headers: {}, query: { agent: "../evil", t: "a".repeat(32) } }, reg).status, "invalid");
  // token alone with no known match => invalid (material present, unresolvable)
  assert.equal(resolveIdentity({ headers: { "x-agent-token": "f".repeat(32) }, query: {} }, reg).status, "invalid");
  // valid bearer => agent
  const r = resolveIdentity({ headers: { authorization: `Bearer ${"a".repeat(32)}` }, query: {} }, reg);
  assert.equal(r.status, "agent");
  assert.equal(r.agent.name, "claude");
});

test("header preference and conflict rules", () => {
  const reg = registryWith(DEF).agents;
  // x-agent-token works
  assert.equal(resolveIdentity({ headers: { "x-agent-token": "b".repeat(32) }, query: {} }, reg).agent.name, "opencode");
  // header + query conflict => invalid even if both valid
  assert.equal(
    resolveIdentity({ headers: { "x-agent-token": "a".repeat(32) }, query: { agent: "opencode", t: "b".repeat(32) } }, reg).status,
    "invalid"
  );
  // malformed authorization header (not Bearer) with nothing else => invalid (material present)
  assert.equal(resolveIdentity({ headers: { authorization: "Basic zzz" }, query: {} }, reg).status, "invalid");
});

test("ACLs: web kind can never send; allowlists bind; untrusted is rate-limited and cannot wake privileged", () => {
  const reg = registryWith(DEF).agents;
  const store = openStore(fs.mkdtempSync(path.join(os.tmpdir(), "mesh-rate-")));
  const gemini = reg.get("gemini");
  const claude = reg.get("claude");
  const spam = reg.get("spam");
  const laptop = reg.get("laptop");

  // web (even identified) cannot poke_send at all
  assert.equal(canSend(gemini, claude, store).ok, false);
  // untrusted cannot wake privileged harnesses
  assert.equal(canWake(spam, claude).ok, false);
  // normal remote may wake a harness
  assert.equal(canWake(laptop, claude).ok, true);
  // rate limit: UNTRUSTED_RATE_LIMIT pokes/hour for untrusted senders
  for (let i = 0; i < UNTRUSTED_RATE_LIMIT; i++) store.insertPoke({ sender: "spam", recipient: "laptop", text: "x" });
  assert.equal(canSend(spam, laptop, store).ok, false, "11th poke in an hour denied");
  assert.equal(canSend(laptop, claude, store).ok, true, "normal sender unaffected");
});

test("canSendTo allowlist restricts even trusted senders", () => {
  const reg = registryWith({
    ...DEF,
    scoped: { token: "1".repeat(32), kind: "harness", hook: "claude", trust: "privileged", canSendTo: ["opencode"] },
  }).agents;
  const scoped = reg.get("scoped");
  assert.equal(canSend(scoped, reg.get("opencode"), openStore(fs.mkdtempSync(path.join(os.tmpdir(), "mesh-s-")))).ok, true);
  assert.equal(canSend(scoped, reg.get("claude"), openStore(fs.mkdtempSync(path.join(os.tmpdir(), "mesh-s2-")))).ok, false);
});


test("security-off mode: anonymous callers act as the built-in anon agent", () => {
  const reg = registryWith(DEF).agents;
  const r = resolveIdentity({ headers: {}, query: {} }, reg, { anonControl: true });
  assert.equal(r.status, "agent");
  assert.equal(r.agent.name, "anon");
  assert.equal(r.agent.trust, "untrusted");
  // anon control still respects the injection ACLs: cannot wake privileged harnesses
  const store = openStore(fs.mkdtempSync(path.join(os.tmpdir(), "mesh-anon-")));
  assert.equal(canWake(r.agent, reg.get("claude")).ok, false);
  // ...but may send (rate-limited as untrusted) and be replied to
  assert.equal(canSend(r.agent, reg.get("claude"), store, { anonControl: true }).ok, true);
  // with security ON (default) omitted creds stay anonymous, not anon
  assert.equal(resolveIdentity({ headers: {}, query: {} }, reg).status, "anon");
});
