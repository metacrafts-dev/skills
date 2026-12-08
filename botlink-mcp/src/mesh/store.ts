// Mesh store: SQLite (node:sqlite, WAL) for pokes/delegations/completions/presence,
// plus the agents.json registry loader with a last-known-good cache.
// All writes go through one synchronous connection — statements serialize.
import { DatabaseSync } from "node:sqlite";
import fs from "node:fs";
import path from "node:path";

export const NAME_RE = /^[a-z0-9][a-z0-9._-]{0,63}$/;
const TOKEN_RE = /^[0-9a-f]{32}$/;
// No path separators, no leading dots: an agent name can never traverse (process runs as root).
export function isValidAgentName(n: unknown): boolean {
  return typeof n === "string" && NAME_RE.test(n);
}

export type AgentKind = "harness" | "remote" | "web" | "human" | "system";
export type AgentHook = "claude" | "agy" | "opencode" | "none";
export type Trust = "privileged" | "normal" | "untrusted";

export interface AgentDef {
  name: string;
  token: string;
  kind: AgentKind;
  hook: AgentHook;
  trust: Trust;
  canSendTo?: string[];
  canWake?: string[];
  ocSession?: string;
  note?: string;
}

export interface PokeRow {
  seq: number;
  sender: string;
  recipient: string;
  text: string;
  taskId: string | null;
  state: "unread" | "surfaced" | "acked";
  ts: number;
}
export interface DelegationRow {
  taskId: string;
  createdBy: string;
  recipient: string | null;
  title: string;
  state: "open" | "replied" | "closed";
  ts: number;
}
export interface PresenceRow {
  agent: string;
  lastSeenMs: number;
  pollConn: number;
  status: string | null;
}
export interface ListOpts {
  unreadOnly?: boolean;
  limit?: number;
  after?: number;
}

export interface Store {
  journalMode(): string;
  insertPoke(p: { sender: string; recipient: string; text: string; taskId?: string | null }): number;
  listPokes(agent: string, o?: ListOpts): { pokes: PokeRow[]; hasMore: boolean };
  ackPokes(agent: string, seqs: number[]): number;
  getPoke(agent: string, seq: number): PokeRow | undefined;
  pokeCountBySender(sender: string, sinceMs: number): number;
  insertDelegation(d: { taskId: string; createdBy: string; recipient: string | null; title: string }): void;
  getDelegation(taskId: string): DelegationRow | undefined;
  setDelegationState(taskId: string, state: DelegationRow["state"]): void;
  listOpenDelegationsCreatedBy(agent: string): DelegationRow[];
  countOpenDelegationsByRecipient(agent: string): number;
  seenCompletion(key: string, kind?: string): boolean;
  touchPresence(agent: string, pollConn?: boolean): void;
  setStatus(agent: string, text: string): void;
  listPresence(): PresenceRow[];
  listFeed(limit: number): FeedRow[];
  listRecentDelegations(limit: number): DelegationRow[];
}

export interface FeedRow {
  seq: number;
  sender: string;
  recipient: string;
  state: string;
  ts: number;
  taskId: string | null;
  textLen: number;
}

const KINDS: AgentKind[] = ["harness", "remote", "web", "human", "system"];
const HOOKS: AgentHook[] = ["claude", "agy", "opencode", "none"];
const TRUSTS: Trust[] = ["privileged", "normal", "untrusted"];

// Built-in senders; kind "system" is never allowed from agents.json (no spoofing botlink).
export const SYSTEM_AGENTS: AgentDef[] = [
  { name: "botlink", token: "", kind: "system", hook: "none", trust: "privileged", note: "built-in sender of completion pokes" },
  // The anonymous door: only resolvable when BOTLINK_MESH_SECURITY=off.
  // Non-spoofable by construction — anonymous callers are "anon", never a named agent.
  { name: "anon", token: "", kind: "web", hook: "none", trust: "untrusted", note: "unauthenticated callers; only active with mesh security off" },
];

export function openStore(dataDir: string, onInsert?: (row: PokeRow) => void): Store {
  fs.mkdirSync(dataDir, { recursive: true, mode: 0o700 });
  const db = new DatabaseSync(path.join(dataDir, "mesh.db"));
  db.exec("PRAGMA journal_mode = WAL");
  db.exec(`
    CREATE TABLE IF NOT EXISTS pokes(
      seq INTEGER PRIMARY KEY AUTOINCREMENT,
      sender TEXT NOT NULL, recipient TEXT NOT NULL, text TEXT NOT NULL,
      task_id TEXT, state TEXT NOT NULL DEFAULT 'unread', ts INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS delegations(
      task_id TEXT PRIMARY KEY, created_by TEXT NOT NULL, recipient TEXT,
      title TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'open', ts INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS completions(
      seen_key TEXT PRIMARY KEY, kind TEXT NOT NULL, ts INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS presence(
      agent TEXT PRIMARY KEY, last_seen_ms INTEGER NOT NULL, poll_conn INTEGER NOT NULL DEFAULT 0, status TEXT);
    CREATE INDEX IF NOT EXISTS pokes_recipient ON pokes(recipient, seq);
  `);
  const now = () => Date.now();
  const rowToPoke = (r: Record<string, unknown>): PokeRow => ({
    seq: r.seq as number,
    sender: r.sender as string,
    recipient: r.recipient as string,
    text: r.text as string,
    taskId: (r.task_id as string | null) ?? null,
    state: r.state as PokeRow["state"],
    ts: r.ts as number,
  });

  return {
    journalMode() {
      return (db.prepare("PRAGMA journal_mode").get() as { journal_mode: string }).journal_mode;
    },
    insertPoke(p) {
      const r = db
        .prepare("INSERT INTO pokes(sender, recipient, text, task_id, state, ts) VALUES(?, ?, ?, ?, 'unread', ?)")
        .run(p.sender, p.recipient, p.text, p.taskId ?? null, now());
      const seq = Number(r.lastInsertRowid);
      // Single choke point for wake-ups: no insert path can forget to notify.
      if (onInsert) onInsert({ seq, sender: p.sender, recipient: p.recipient, text: p.text, taskId: p.taskId ?? null, state: "unread", ts: Date.now() });
      return seq;
    },
    listPokes(agent, o = {}) {
      const after = o.after ?? 0;
      const limit = Math.max(1, Math.min(200, o.limit ?? 20));
      const where = o.unreadOnly === false ? "recipient = ? AND seq > ?" : "recipient = ? AND seq > ? AND state != 'acked'";
      const rows = db
        .prepare(`SELECT * FROM pokes WHERE ${where} ORDER BY seq ASC LIMIT ?`)
        .all(agent, after, limit + 1) as unknown as Record<string, unknown>[];
      const page = rows.slice(0, limit).map(rowToPoke);
      return { pokes: page, hasMore: rows.length > limit };
    },
    ackPokes(agent, seqs) {
      if (!seqs.length) return 0;
      const ph = seqs.map(() => "?").join(",");
      const r = db
        .prepare(`UPDATE pokes SET state = 'acked' WHERE recipient = ? AND seq IN (${ph}) AND state != 'acked'`)
        .run(agent, ...seqs);
      return Number(r.changes);
    },
    getPoke(agent, seq) {
      const r = db.prepare("SELECT * FROM pokes WHERE recipient = ? AND seq = ?").get(agent, seq) as
        | Record<string, unknown>
        | undefined;
      return r ? rowToPoke(r) : undefined;
    },
    pokeCountBySender(sender, sinceMs) {
      const r = db.prepare("SELECT COUNT(*) AS n FROM pokes WHERE sender = ? AND ts >= ?").get(sender, sinceMs) as {
        n: number;
      };
      return Number(r.n);
    },
    insertDelegation(d) {
      db.prepare("INSERT OR IGNORE INTO delegations(task_id, created_by, recipient, title, state, ts) VALUES(?, ?, ?, ?, 'open', ?)").run(
        d.taskId,
        d.createdBy,
        d.recipient,
        d.title,
        now()
      );
    },
    getDelegation(taskId) {
      const r = db.prepare("SELECT * FROM delegations WHERE task_id = ?").get(taskId) as Record<string, unknown> | undefined;
      if (!r) return undefined;
      return {
        taskId: r.task_id as string,
        createdBy: r.created_by as string,
        recipient: (r.recipient as string | null) ?? null,
        title: r.title as string,
        state: r.state as DelegationRow["state"],
        ts: r.ts as number,
      };
    },
    setDelegationState(taskId, state) {
      db.prepare("UPDATE delegations SET state = ? WHERE task_id = ?").run(state, taskId);
    },
    listOpenDelegationsCreatedBy(agent) {
      const rows = db.prepare("SELECT * FROM delegations WHERE created_by = ? AND state = 'open' ORDER BY ts ASC").all(agent) as unknown as Record<string, unknown>[];
      return rows.map((r) => ({
        taskId: r.task_id as string,
        createdBy: r.created_by as string,
        recipient: (r.recipient as string | null) ?? null,
        title: r.title as string,
        state: r.state as DelegationRow["state"],
        ts: r.ts as number,
      }));
    },
    countOpenDelegationsByRecipient(agent) {
      const r = db.prepare("SELECT COUNT(*) AS n FROM delegations WHERE recipient = ? AND state = 'open'").get(agent) as { n: number };
      return Number(r.n);
    },
    seenCompletion(key, kind = "patch") {
      const r = db.prepare("INSERT OR IGNORE INTO completions(seen_key, kind, ts) VALUES(?, ?, ?)").run(key, kind, now());
      return Number(r.changes) === 1;
    },
    touchPresence(agent, pollConn = false) {
      db.prepare(
        `INSERT INTO presence(agent, last_seen_ms, poll_conn, status) VALUES(?, ?, ?, NULL)
         ON CONFLICT(agent) DO UPDATE SET last_seen_ms = excluded.last_seen_ms, poll_conn = excluded.poll_conn`
      ).run(agent, now(), pollConn ? 1 : 0);
    },
    setStatus(agent, text) {
      db.prepare(
        `INSERT INTO presence(agent, last_seen_ms, poll_conn, status) VALUES(?, ?, 0, ?)
         ON CONFLICT(agent) DO UPDATE SET last_seen_ms = excluded.last_seen_ms, status = excluded.status`
      ).run(agent, now(), text.slice(0, 200));
    },
    listPresence() {
      const rows = db.prepare("SELECT * FROM presence").all() as unknown as Record<string, unknown>[];
      return rows.map((r) => ({
        agent: r.agent as string,
        lastSeenMs: r.last_seen_ms as number,
        pollConn: Number(r.poll_conn),
        status: (r.status as string | null) ?? null,
      }));
    },
    // Admin dashboard only: metadata, never poke text, never task tokens.
    listFeed(limit) {
      const rows = db
        .prepare("SELECT seq, sender, recipient, state, ts, task_id, length(text) AS text_len FROM pokes ORDER BY seq DESC LIMIT ?")
        .all(Math.max(1, Math.min(500, limit))) as unknown as Record<string, unknown>[];
      return rows.map((r) => ({
        seq: r.seq as number,
        sender: r.sender as string,
        recipient: r.recipient as string,
        state: r.state as string,
        ts: r.ts as number,
        taskId: (r.task_id as string | null) ?? null,
        textLen: Number(r.text_len ?? 0),
      }));
    },
    listRecentDelegations(limit) {
      const rows = db.prepare("SELECT * FROM delegations ORDER BY ts DESC LIMIT ?").all(Math.max(1, Math.min(500, limit))) as unknown as Record<string, unknown>[];
      return rows.map((r) => ({
        taskId: r.task_id as string,
        createdBy: r.created_by as string,
        recipient: (r.recipient as string | null) ?? null,
        title: r.title as string,
        state: r.state as DelegationRow["state"],
        ts: r.ts as number,
      }));
    },
  };
}

// ---- registry ------------------------------------------------------------

function toAgentDef(name: string, raw: Record<string, unknown>): AgentDef | null {
  if (!isValidAgentName(name)) return null;
  const token = typeof raw.token === "string" ? raw.token : "";
  if (!TOKEN_RE.test(token)) return null; // registry entries must carry a 32-hex token
  const kind = KINDS.includes(raw.kind as AgentKind) ? (raw.kind as AgentKind) : null;
  if (!kind || kind === "system") return null; // "system" is built-in only (no spoofing botlink)
  const arr = (v: unknown): string[] | undefined =>
    Array.isArray(v) && v.every((x) => isValidAgentName(x)) ? (v as string[]) : undefined;
  return {
    name,
    token,
    kind,
    hook: HOOKS.includes(raw.hook as AgentHook) ? (raw.hook as AgentHook) : "none",
    trust: TRUSTS.includes(raw.trust as Trust) ? (raw.trust as Trust) : "normal",
    canSendTo: arr(raw.canSendTo),
    canWake: arr(raw.canWake),
    ocSession: typeof raw.ocSession === "string" ? raw.ocSession : undefined,
    note: typeof raw.note === "string" ? raw.note.slice(0, 200) : undefined,
  };
}

export interface Registry {
  agents: Map<string, AgentDef>;
  error?: string; // set when the live file failed to parse and the cache was used
}

export function loadRegistry(dataDir: string, filePath?: string): Registry {
  fs.mkdirSync(dataDir, { recursive: true, mode: 0o700 });
  const regPath = filePath ?? path.join(dataDir, "agents.json");
  const cachePath = path.join(dataDir, "agents.cache.json");
  const agents = new Map<string, AgentDef>();
  for (const a of SYSTEM_AGENTS) agents.set(a.name, a);
  let raw: string;
  try {
    raw = fs.readFileSync(regPath, "utf8");
  } catch {
    return { agents }; // no registry file yet: built-ins only, not an error
  }
  try {
    const parsed = JSON.parse(raw) as { agents?: Record<string, Record<string, unknown>> };
    for (const [name, def] of Object.entries(parsed.agents ?? {})) {
      const a = toAgentDef(name, def);
      if (a) agents.set(name, a);
    }
    fs.writeFileSync(cachePath, JSON.stringify({ agents: Object.fromEntries([...agents.entries()].filter(([n]) => n !== "botlink")) }), {
      mode: 0o600,
    });
    fs.chmodSync(cachePath, 0o600);
    return { agents };
  } catch (err) {
    // Operator mid-edit or bad JSON: keep the last-known-good registry, log loudly.
    console.error(`[mesh] agents.json parse failed (${String(err)}); using last-known-good registry`);
    try {
      const cached = JSON.parse(fs.readFileSync(cachePath, "utf8")) as { agents?: Record<string, AgentDef> };
      for (const [name, def] of Object.entries(cached.agents ?? {})) if (isValidAgentName(name)) agents.set(name, def);
    } catch {
      /* no cache either: built-ins only */
    }
    return { agents, error: String(err) };
  }
}
