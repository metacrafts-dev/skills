#!/usr/bin/env node
// parity.mjs — golden recorder/checker for botlink-mcp builds.
// Boots <build>/server.js on a scratch port with an isolated env and runs a
// deterministic request set; `--record` writes test/goldens.json, `--check`
// compares a fresh run against it. Goldens capture the DEPLOYED surface only
// (tools, instructions, auth matrix, body limits, proxy passthrough); mesh
// behavior is tested separately (tests/), not here.
// Usage: node scripts/parity.mjs --build <distDir> --port <p> --record|--check
import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import process from "node:process";

const args = process.argv.slice(2);
function arg(name) {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : undefined;
}
const BUILD = path.resolve(arg("--build") ?? "");
const PORT = Number(arg("--port") ?? 8793);
const MODE = args.includes("--record") ? "record" : args.includes("--check") ? "check" : null;
if (!BUILD || !MODE || !fs.existsSync(path.join(BUILD, "server.js"))) {
  console.error("usage: parity.mjs --build <distDir> --port <p> --record|--check");
  process.exit(2);
}
const GOLDENS = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..", "test", "goldens.json");
const AUTH_TOKEN = `parity-${randomBytes(24).toString("hex")}`;

// ---- volatile-value normalization (must be total, or goldens never match) --
function normalize(s) {
  return s
    .replace(/\b[0-9a-f]{32}\b/g, "<hex32>")
    .replace(/\d{4}-\d{2}-\d{2}T[\d:.]+Z?/g, "<iso>")
    .replace(/\b20\d{6}-\d{6}\b/g, "<ts>")
    .replace(/127\.0\.0\.1:\d+/g, "127.0.0.1:<port>")
    .replace(/localhost:\d+/g, "localhost:<port>")
    // stack frames embed install paths + line numbers — environmental, not behavior
    .replace(/\/(?:[\w.-]+\/)*node_modules\/[\w./@-]+\.js(?::\d+(?::\d+)?)?/g, "<frame>")
    .replace(/(?:file:\/\/)?\/(?:opt|root|home|tmp|usr)\/[\w./@-]+(?::\d+(?::\d+)?)?/g, "<path>");
}
function stable(v) {
  // sort object keys so schema serialization is order-independent
  if (Array.isArray(v)) return v.map(stable);
  if (v && typeof v === "object") {
    return Object.fromEntries(Object.keys(v).sort().map((k) => [k, stable(v[k])]));
  }
  return typeof v === "string" ? normalize(v) : v;
}

// ---- boot + helpers -------------------------------------------------------
function boot(env) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "parity-boot-"));
  const child = spawn("node", [path.join(BUILD, "server.js")], {
    env: {
      ...process.env,
      BOTLINK_MCP_PORT: String(PORT),
      BOTLINK_MCP_DATA_DIR: path.join(tmp, "mesh-data"),
      BOTLINK_MCP_CHECKS_DIR: path.join(tmp, "checks"),
      ...env,
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  child.stderr.on("data", () => {}); // boot logs stay out of goldens
  const url = `http://127.0.0.1:${PORT}`;
  const stop = () => child.kill("SIGTERM");
  return { url, stop };
}
async function waitHealthy(url) {
  for (let i = 0; i < 100; i++) {
    try {
      const r = await fetch(`${url}/healthz`);
      if (r.ok) return;
    } catch {}
    await new Promise((r) => setTimeout(r, 100));
  }
  throw new Error("server did not become healthy");
}
async function rpc(url, body, headers = {}) {
  const r = await fetch(`${url}/mcp`, {
    method: "POST",
    headers: { "content-type": "application/json", accept: "application/json, text/event-stream", ...headers },
    body: typeof body === "string" ? body : JSON.stringify(body),
  });
  const text = await r.text();
  let json = null;
  try {
    json = JSON.parse(text);
  } catch {}
  return { status: r.status, json: json ? stable(json) : normalize(text) };
}
const INIT = { jsonrpc: "2.0", id: 1, method: "initialize", params: { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "parity", version: "0.0.0" } } };
const TOOLS = { jsonrpc: "2.0", id: 2, method: "tools/list" };
const BOGUS = { jsonrpc: "2.0", id: 3, method: "no/such/method" };
const BIG_BOGUS = JSON.stringify({ jsonrpc: "2.0", id: 4, method: "no/such/method", params: { pad: "x".repeat(1_500_000) } });
const HUGE_BOGUS = JSON.stringify({ jsonrpc: "2.0", id: 5, method: "no/such/method", params: { pad: "x".repeat(25_000_000) } });
const BAD_CREATE = { jsonrpc: "2.0", id: 6, method: "tools/call", params: { name: "create_task", arguments: {} } };
const BAD_COMPLETE = { jsonrpc: "2.0", id: 7, method: "tools/call", params: { name: "complete_task", arguments: { url: "https://botlink.bitrails.dev/t/nope/deadbeefdeadbeefdeadbeefdeadbeef/" } } };

async function goldenSet(url, authed) {
  const out = {};
  const init = await rpc(url, INIT);
  out.initialize_serverInfo = init.json?.result?.serverInfo ?? init;
  const initFull = await rpc(url, INIT);
  out.instructions = initFull.json?.result?.instructions ?? null;
  const tools = await rpc(url, TOOLS);
  out.tool_names = tools.json?.result?.tools?.map((t) => t.name)?.sort() ?? null;
  out.tool_schemas = Object.fromEntries((tools.json?.result?.tools ?? []).map((t) => [t.name, { description: t.description, schema: t.inputSchema }]));
  out.bogus_method = await rpc(url, BOGUS);
  out.create_task_missing_args = await rpc(url, BAD_CREATE);
  out.complete_task_bogus_url = await rpc(url, BAD_COMPLETE);
  out.big_body = await rpc(url, BIG_BOGUS);
  out.huge_body = await rpc(url, HUGE_BOGUS);
  const h = await fetch(`${url}/help`);
  out.get_help = { status: h.status, ctype: (h.headers.get("content-type") ?? "").split(";")[0] };
  const p404 = await fetch(`${url}/t/nope/nope/diffs`, { method: "POST", body: "x" });
  out.proxied_diff_404 = { status: p404.status, body: normalize((await p404.text()).slice(0, 200)) };
  const hz = await fetch(`${url}/healthz`);
  out.healthz = { status: hz.status, body: await hz.text() };
  if (authed) {
    out.no_auth = await rpc(url, TOOLS);
    const keyed = await fetch(`${url}/mcp?key=${encodeURIComponent(AUTH_TOKEN)}`, {
      method: "POST",
      headers: { "content-type": "application/json", accept: "application/json" },
      body: JSON.stringify(TOOLS),
    });
    out.key_param = { status: keyed.status, tools: stable((await keyed.json())?.result?.tools?.map((t) => t.name) ?? null) };
    out.bearer = await rpc(url, TOOLS, { Authorization: `Bearer ${AUTH_TOKEN}` });
    out.bearer_wrong = await rpc(url, TOOLS, { Authorization: "Bearer wrong" });
  }
  return out;
}

async function runBoot(env, authed) {
  const b = boot(env);
  try {
    await waitHealthy(b.url);
    return await goldenSet(b.url, authed);
  } finally {
    b.stop();
    await new Promise((r) => setTimeout(r, 300));
  }
}

const run = {
  auth_off: await runBoot({ BOTLINK_MCP_BEARER_TOKEN: AUTH_TOKEN }, false), // live posture: token set, gate off
  auth_on: await runBoot({ BOTLINK_MCP_BEARER_TOKEN: AUTH_TOKEN, BOTLINK_MCP_AUTH: "on" }, true),
};

if (MODE === "record") {
  fs.mkdirSync(path.dirname(GOLDENS), { recursive: true });
  fs.writeFileSync(GOLDENS, JSON.stringify({ build: BUILD, recordedAt: new Date().toISOString(), cases: run }, null, 2));
  console.log(`recorded ${Object.keys(run).length} boots -> ${GOLDENS}`);
} else {
  const prev = JSON.parse(fs.readFileSync(GOLDENS, "utf8")).cases;
  const diffs = [];
  for (const bootName of Object.keys(prev)) {
    const flat = (obj, pre = "") =>
      Object.entries(obj ?? {}).flatMap(([k, v]) => (v && typeof v === "object" ? flat(v, `${pre}${k}.`) : [[`${pre}${k}`, v]]));
    const a = new Map(flat(prev[bootName]));
    const b = new Map(flat(run[bootName]));
    for (const [k, v] of a) if (JSON.stringify(b.get(k)) !== JSON.stringify(v)) diffs.push(`${bootName}.${k}: gold=${JSON.stringify(v)} got=${JSON.stringify(b.get(k))}`);
    for (const k of b.keys()) if (!a.has(k)) diffs.push(`${bootName}.${k}: new case (gold missing)`);
  }
  if (diffs.length) {
    console.error(`PARITY FAIL (${diffs.length} diffs)`);
    for (const d of diffs.slice(0, 40)) console.error("  " + d);
    process.exit(1);
  }
  console.log("PARITY OK: byte-identical to goldens");
}
