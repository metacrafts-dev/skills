// Completion reconciler: the durable, scan-based detector of botlink task
// completions. It never trusts file-watch events for state — every decision
// comes from a scan of <dataDir>/tasks/*/diffs/*.patch plus meta.json lifecycle
// state. Emits exactly-once pokes (sender "botlink" -> delegation createdBy)
// via store.seenCompletion dedupe that survives restarts.
import fs from "node:fs";
import path from "node:path";
import type { AgentDef, Store } from "./store.js";

export interface ReconcilerCfg {
  store: Store;
  dataDir: string;
  intervalMs?: number; // default 10_000
  epochMs: number; // deploy epoch: tasks created before this are ignored
  registry: () => Map<string, AgentDef>;
  wakeDeps?: { openCodeOrigin?: string };
}

export interface ReconcilerHandle {
  stop(): void;
}

const DEFAULT_INTERVAL_MS = 10_000;
// Unbounded-growth guard: only the N most recently modified task dirs are scanned.
const MAX_TASK_DIRS = 200;
const PATCH_RE = /^\d{8}-\d{6}-(.+?)(?:-[0-9a-f]{4})?\.patch$/;
const TERMINAL_RE = /^(completed|failed)$/i;
const SENDER = "botlink";
const STATUS_FILE = "meta.json";

interface Candidate {
  taskId: string;
  key: string; // completions dedupe key
  kind: "patch" | "harvest" | "status";
  sig: string; // size+mtime (or status:<state>); complete only when stable twice
  file: string; // patch filename (display)
  poster: string; // UNVERIFIED display data — never routed, never looked up
  state?: "completed" | "failed";
}

// Poster strings are unverified; keep them one-line and bounded for display.
function cleanPoster(p: string): string {
  return p.replace(/[\u0000-\u001f\u007f]+/g, " ").trim().slice(0, 120) || "unknown";
}

function safeReaddir(p: string): fs.Dirent[] {
  try {
    return fs.readdirSync(p, { withFileTypes: true });
  } catch {
    return [];
  }
}

function safeStat(p: string): fs.Stats | undefined {
  try {
    return fs.statSync(p);
  } catch {
    return undefined;
  }
}

function tryParse(s: string): Record<string, unknown> | null {
  try {
    const v = JSON.parse(s) as unknown;
    return v && typeof v === "object" ? (v as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

function readJson(p: string): Record<string, unknown> | null {
  try {
    return tryParse(fs.readFileSync(p, "utf8"));
  } catch {
    return null;
  }
}

// Ground truth (/opt/botlink/data/tasks): lifecycle is staged in events.jsonl
// (`{"state":"completed"|"failed"}`); meta.json carries model/root_dir today but
// may grow a status field. Accept a terminal state from whichever field holds
// it: an explicit status/state field, a `status` object, or the last lifecycle
// row of events.jsonl.
export function readTerminalState(taskDir: string): "completed" | "failed" | null {
  const meta = readJson(path.join(taskDir, STATUS_FILE));
  if (meta) {
    const nested = meta.status && typeof meta.status === "object" ? (meta.status as Record<string, unknown>) : {};
    for (const v of [meta.state, meta.status, nested.state, nested.status, meta.task_state]) {
      if (typeof v === "string" && TERMINAL_RE.test(v.trim())) return v.trim().toLowerCase() as "completed" | "failed";
    }
  }
  let lines: string[];
  try {
    lines = fs.readFileSync(path.join(taskDir, "events.jsonl"), "utf8").split("\n");
  } catch {
    return null;
  }
  let last: "completed" | "failed" | null = null; // last terminal row wins
  for (const line of lines) {
    if (!line.trim()) continue;
    const st = tryParse(line)?.state;
    if (typeof st === "string" && TERMINAL_RE.test(st.trim())) last = st.trim().toLowerCase() as "completed" | "failed";
  }
  return last;
}

// One pass over the data dir: collects every candidate and its stability
// signature. No state decisions are made here.
function collectCandidates(dataDir: string): Candidate[] {
  const tasksDir = path.join(dataDir, "tasks");
  // Bounded set: the 200 most recently modified task dirs (newest first).
  const dirs = safeReaddir(tasksDir)
    .filter((d) => d.isDirectory())
    .map((d) => {
      const full = path.join(tasksDir, d.name);
      return { name: d.name, full, mtime: safeStat(full)?.mtimeMs ?? 0 };
    })
    .sort((a, b) => b.mtime - a.mtime)
    .slice(0, MAX_TASK_DIRS);

  const out: Candidate[] = [];
  for (const task of dirs) {
    const taskId = task.name;
    // Patch diffs.
    const diffsDir = path.join(task.full, "diffs");
    for (const f of safeReaddir(diffsDir)) {
      if (!f.isFile() || !f.name.endsWith(".patch")) continue;
      const m = PATCH_RE.exec(f.name);
      if (!m) continue; // unrecognized names are not completions (never guessed)
      const st = safeStat(path.join(diffsDir, f.name));
      if (!st) continue; // vanished mid-scan
      const poster = cleanPoster(m[1]);
      out.push({
        taskId,
        key: `${taskId}/${f.name}`,
        kind: /^pr\d+/i.test(poster) ? "harvest" : "patch",
        sig: `${st.size}:${st.mtimeMs}`,
        file: f.name,
        poster,
      });
    }
    // Lifecycle transition (covers empty-draft 409s and failed tasks w/o patch).
    const state = readTerminalState(task.full);
    if (state) {
      out.push({ taskId, key: `${taskId}/status:${state}`, kind: "status", sig: `status:${state}`, file: STATUS_FILE, poster: "", state });
    }
  }
  return out;
}

function textFor(taskId: string, fresh: Candidate[]): string {
  const harvest = fresh.filter((c) => c.kind === "harvest");
  const patches = fresh.filter((c) => c.kind === "patch");
  const statuses = fresh.filter((c) => c.kind === "status");

  // Harvest batches coalesce over their patches, with the lifecycle change.
  if (harvest.length) {
    const parts = [`harvest batch on ${taskId}: ${harvest.length} new patch(es) (posters: display-only, unverified)`];
    if (patches.length) parts.push(`${patches.length} other patch(es)`);
    for (const s of statuses) parts.push(`task is ${s.state}`);
    return parts.join("; ");
  }
  if (patches.length + statuses.length > 1) {
    // Multiple new items, same task, same scan: ONE coalesced poke.
    const parts: string[] = [];
    if (patches.length) {
      const posters = [...new Set(patches.map((c) => c.poster))].join(", ");
      parts.push(`${patches.length} new patch(es) (posters: display-only, unverified) — ${posters}`);
    }
    for (const s of statuses) parts.push(`task is ${s.state}`);
    return `completions on ${taskId}: ${parts.join("; ")}`;
  }
  if (statuses.length) return `task ${taskId} is ${statuses[0].state}`;
  const c = patches[0];
  return `diff posted by ${c.poster} (unverified) on ${taskId} — ${c.file}`;
}

// One full scan. `seenSigs` carries stability signatures between scans.
function runScan(cfg: ReconcilerCfg, seenSigs: Map<string, string>): void {
  const candidates = collectCandidates(cfg.dataDir);

  const byTask = new Map<string, Candidate[]>();
  for (const c of candidates) {
    let arr = byTask.get(c.taskId);
    if (!arr) byTask.set(c.taskId, (arr = []));
    arr.push(c);
  }

  // Forget signatures for files that vanished so a recreated file is re-checked.
  const present = new Set(candidates.map((c) => c.key));
  for (const k of seenSigs.keys()) if (!present.has(k)) seenSigs.delete(k);

  for (const [taskId, group] of byTask) {
    // A candidate is COMPLETE only when size+mtime are unchanged across two scans.
    const stable = group.filter((c) => seenSigs.get(c.key) === c.sig);
    for (const c of group) seenSigs.set(c.key, c.sig);
    if (stable.length === 0) continue; // not yet stable

    // First sight of a stable item is the only time it is fresh; the seen
    // record is written even when we do not poke, so files never re-scan.
    const fresh = stable.filter((c) => cfg.store.seenCompletion(c.key, c.kind));
    if (fresh.length === 0) continue;

    // Route ONLY via the delegation row; poster is never an identity and the
    // registry is never consulted for the poster.
    const delegation = cfg.store.getDelegation(taskId);
    if (!delegation || !(delegation.ts > cfg.epochMs)) continue; // pre-epoch / untracked: seen, no poke

    cfg.store.insertPoke({ sender: SENDER, recipient: delegation.createdBy, text: textFor(taskId, fresh), taskId });
  }
}

export function startReconciler(cfg: ReconcilerCfg): ReconcilerHandle {
  const intervalMs = Math.max(1, cfg.intervalMs ?? DEFAULT_INTERVAL_MS);
  const seenSigs = new Map<string, string>();
  let stopped = false;

  const scan = () => {
    if (stopped) return;
    try {
      runScan(cfg, seenSigs);
    } catch (err) {
      console.error(`[mesh] reconciler scan failed: ${String(err).split("\n")[0]}`); // never throw out of the loop
    }
  };

  scan(); // startup reconciliation: catches diffs that landed while the service was down
  const timer = setInterval(scan, intervalMs);
  if (typeof timer.unref === "function") timer.unref();

  return {
    stop() {
      stopped = true;
      clearInterval(timer);
    },
  };
}
