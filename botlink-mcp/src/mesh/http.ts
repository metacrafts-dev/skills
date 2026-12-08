// Mesh HTTP surface: /mesh/poll (cursor long-poll for hooks/pollers),
// /mesh/login (admin token -> fail-closed cookie), /mesh/state (hydration
// snapshot), /mesh/events (SSE with snapshot + Last-Event-ID replay),
// /mesh + /mesh/app.js + /mesh/app.css (dashboard). Routes MUST be registered
// before the catch-all botlink proxy — ordering is load-bearing.
import { randomBytes, timingSafeEqual } from "node:crypto";
import express, { type Express, Request, Response } from "express";
import type { AgentDef, Store } from "./store.js";
import { isValidAgentName } from "./store.js";
import { resolveIdentity } from "./identity.js";
import { registerWaiter, wrapUntrusted } from "./wake.js";

export const MESH_PATH_RE = /^\/mesh$|^\/mesh\/[a-z0-9._-]+$/;

export interface MeshHttpDeps {
  securityOff?: boolean; // BOTLINK_MESH_SECURITY=off: dashboard fail-open
  store: Store;
  registry: () => Map<string, AgentDef>;
  adminToken: string;
  basePath: string;
  sseRingMax?: number;
  sseClientMax?: number;
}

export interface MeshEvent {
  id: number;
  type: string;
  data: unknown;
}

export interface MeshHttpHandle {
  publish(type: string, data: unknown): void;
}

const SESSION_TTL_MS = 12 * 60 * 60 * 1000;
const SESSION_CAP = 50;
const POLL_MAX_WAIT_S = 45;

function constEq(a: string, b: string): boolean {
  const ba = Buffer.from(a);
  const bb = Buffer.from(b);
  return ba.length === bb.length && ba.length > 0 && timingSafeEqual(ba, bb);
}

export function registerMeshHttp(app: Express, deps: MeshHttpDeps): MeshHttpHandle {
  if (!MESH_PATH_RE.test(deps.basePath)) {
    throw new Error(`BOTLINK_MCP_MESH_PATH '${deps.basePath}' must match /mesh or /mesh/<segment> (reserved routes are off-limits)`);
  }
  const base = deps.basePath.endsWith("/") ? deps.basePath.slice(0, -1) : deps.basePath;
  const ring: MeshEvent[] = [];
  const ringMax = deps.sseRingMax ?? 500;
  const clientMax = deps.sseClientMax ?? 25;
  let sseSeq = 0;
  const clients = new Set<Response>();
  const sessions = new Map<string, number>(); // cookie -> expires

  const publish = (type: string, data: unknown) => {
    const ev: MeshEvent = { id: ++sseSeq, type, data };
    ring.push(ev);
    if (ring.length > ringMax) ring.splice(0, ring.length - ringMax);
    const frame = `id: ${ev.id}\nevent: ${type}\ndata: ${JSON.stringify(ev.data)}\n\n`;
    for (const c of clients) {
      try {
        c.write(frame);
      } catch {
        clients.delete(c);
      }
    }
  };

  // ---- auth helpers -------------------------------------------------------
  const sessionOk = (req: Request): boolean => {
    const raw = req.headers.cookie ?? "";
    const m = /(?:^|;\s*)botlink_mesh=([0-9a-f]{48})/.exec(String(raw));
    if (!m) return false;
    const exp = sessions.get(m[1]);
    if (!exp || exp < Date.now()) {
      sessions.delete(m[1]);
      return false;
    }
    return true;
  };
  const adminOk = (req: Request): boolean => {
    // Security-off mode is an explicit operator opt-in: the dashboard fails
    // open. Everything else (poke identity, ACLs) stays enforced.
    if (deps.securityOff) return true;
    if (!deps.adminToken) return false; // fail-closed always
    if (sessionOk(req)) return true;
    const auth = req.headers.authorization;
    if (typeof auth === "string") {
      const m = /^Bearer\s+(.+)$/i.exec(auth);
      if (m && constEq(m[1].trim(), deps.adminToken)) return true;
    }
    return false;
  };

  const harden = (res: Response) => {
    res.setHeader(
      "Content-Security-Policy",
      "default-src 'none'; script-src 'self' https://static.cloudflareinsights.com; style-src 'self'; connect-src 'self' https://static.cloudflareinsights.com; img-src 'self' https://static.cloudflareinsights.com data:"
    );
    res.setHeader("Referrer-Policy", "no-referrer");
    res.setHeader("Cache-Control", "no-store");
    res.setHeader("X-Frame-Options", "DENY");
    res.setHeader("X-Content-Type-Options", "nosniff");
  };

  const snapshot = () => {
    const presence = deps.store.listPresence();
    const now = Date.now();
    return {
      generatedAtMs: now,
      roster: [...deps.registry().values()]
        .filter((a) => a.kind !== "system")
        .map((a) => {
          const pr = presence.find((x) => x.agent === a.name);
          const age = pr ? now - pr.lastSeenMs : Number.POSITIVE_INFINITY;
          return {
            name: a.name,
            kind: a.kind,
            hook: a.hook,
            liveness: pr && pr.pollConn === 1 && age <= 90_000 ? "polling_now" : age <= 15 * 60_000 ? "recently_seen" : "offline",
            last_seen_age_s: Number.isFinite(age) ? Math.round(age / 1000) : null,
            status: pr?.status ?? null,
          };
        }),
      // metadata only: no poke text, no task tokens, ages server-side
      feed: deps.store.listFeed(50),
      delegations: deps.store.listRecentDelegations(50),
    };
  };

  // ---- routes -------------------------------------------------------------
  app.post(`${base}/login`, express.json({ limit: "64kb" }), (req: Request, res: Response) => {
    harden(res);
    const body = req.body as { token?: string } | undefined;
    const token = typeof body?.token === "string" ? body.token : "";
    if (!deps.adminToken || !constEq(token, deps.adminToken)) {
      res.status(403).json({ error: "forbidden" });
      return;
    }
    const sid = randomBytes(24).toString("hex");
    sessions.set(sid, Date.now() + SESSION_TTL_MS);
    if (sessions.size > SESSION_CAP) {
      const oldest = [...sessions.entries()].sort((a, b) => a[1] - b[1])[0];
      if (oldest) sessions.delete(oldest[0]);
    }
    res.setHeader("Set-Cookie", `botlink_mesh=${sid}; HttpOnly; Secure; SameSite=Strict; Path=${base}; Max-Age=${SESSION_TTL_MS / 1000}`);
    res.json({ ok: true });
  });

  app.get(`${base}/state`, (req: Request, res: Response) => {
    harden(res);
    if (!adminOk(req)) {
      res.status(403).json({ error: "forbidden" });
      return;
    }
    res.json(snapshot());
  });

  app.get(`${base}/events`, (req: Request, res: Response) => {
    harden(res);
    if (!adminOk(req)) {
      res.status(403).json({ error: "forbidden" });
      return;
    }
    if (clients.size >= clientMax) {
      res.status(503).json({ error: "too many sse clients" });
      return;
    }
    res.writeHead(200, {
      "content-type": "text/event-stream",
      "cache-control": "no-store",
      "x-accel-buffering": "no",
    });
    // Node's default 5-min requestTimeout kills SSE — disable it on this socket.
    res.socket?.setTimeout(0);
    res.write(`retry: 5000\n\n`);
    const lastId = Number(/^(\d+)$/.exec(String(req.headers["last-event-id"] ?? ""))?.[1] ?? 0);
    const replay = lastId > 0 ? ring.filter((e) => e.id > lastId) : [{ id: 0, type: "snapshot", data: snapshot() }];
    for (const ev of replay) res.write(`id: ${ev.id}\nevent: ${ev.type}\ndata: ${JSON.stringify(ev.data)}\n\n`);
    clients.add(res);
    const ka = setInterval(() => {
      try {
        res.write(`: keepalive\n\n`);
      } catch {
        /* closed */
      }
    }, 20_000);
    res.on("close", () => {
      clearInterval(ka);
      clients.delete(res);
    });
  });

  app.get(`${base}/poll`, async (req: Request, res: Response) => {
    harden(res);
    const reg = deps.registry();
    const id = resolveIdentity(
      { headers: req.headers as Record<string, unknown>, query: (req.query ?? {}) as Record<string, unknown> },
      reg
    );
    if (id.status === "invalid") {
      res.status(401).json({ error: "Unauthorized" });
      return;
    }
    if (id.status !== "agent") {
      res.status(401).json({ error: "poll needs an agent identity" });
      return;
    }
    const agent = id.agent;
    const after = Number(/^(\d+)$/.exec(String(req.query.after ?? "0"))?.[1] ?? 0);
    const waitS = Math.min(POLL_MAX_WAIT_S, Math.max(0, Number(/^\d+$/.exec(String(req.query.wait_s ?? "0"))?.[1] ?? 0)));
    const read = () =>
      deps.store.listPokes(agent.name, { unreadOnly: true, limit: 20, after }).pokes.map((p) => ({
        seq: p.seq,
        sender: p.sender,
        taskId: p.taskId,
        text: wrapUntrusted(p.sender, p.text),
      }));
    let rows = read();
    if (!rows.length && waitS > 0) {
      await new Promise<void>((resolve) => {
        const un = registerWaiter(agent.name, () => setTimeout(resolve, 120));
        rows = read(); // register-then-check: nothing slips between
        if (rows.length) {
          un();
          resolve();
          return;
        }
        setTimeout(() => {
          un();
          resolve();
        }, waitS * 1000);
      });
      rows = read();
    }
    deps.store.touchPresence(agent.name, true);
    const cursor = rows.length ? rows[rows.length - 1].seq : after;
    res.json({ pokes: rows, cursor, has_more: rows.length >= 20 });
  });

  app.get(`${base}/app.js`, (_req: Request, res: Response) => {
    harden(res);
    res.type("application/javascript").send(DASHBOARD_JS(base));
  });
  app.get(`${base}/app.css`, (_req: Request, res: Response) => {
    harden(res);
    res.type("text/css").send(DASHBOARD_CSS);
  });
  app.get(base, (_req: Request, res: Response) => {
    harden(res);
    res.type("text/html").send(DASHBOARD_HTML(base));
  });

  return { publish };
}

// dashboard assets live in dashboard.ts (pure strings; CSP forbids inline JS)
import { DASHBOARD_HTML, DASHBOARD_JS, DASHBOARD_CSS } from "./dashboard.js";

// isValidAgentName re-export guard: poll route validates via resolveIdentity,
// but a malformed `agent` query must 401, not crash — resolveIdentity handles it.
void isValidAgentName;
