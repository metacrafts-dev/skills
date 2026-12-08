// Identity resolution + ACLs for the mesh. Fail-closed: any credential material
// that does not resolve is `invalid` (401) — never a silent downgrade to anon.
import { timingSafeEqual } from "node:crypto";
import type { AgentDef, Store } from "./store.js";
import { isValidAgentName } from "./store.js";

export const UNTRUSTED_RATE_LIMIT = 10; // pokes per hour per untrusted sender
const RATE_WINDOW_MS = 60 * 60 * 1000;

export type Resolved =
  | { status: "agent"; agent: AgentDef }
  | { status: "anon" }
  | { status: "invalid" };

function constEq(a: string, b: string): boolean {
  const ba = Buffer.from(a);
  const bb = Buffer.from(b);
  return ba.length === bb.length && ba.length > 0 && timingSafeEqual(ba, bb);
}

function tokenFromHeaders(headers: Record<string, unknown>): string | null {
  const xt = headers["x-agent-token"];
  if (typeof xt === "string" && xt.length > 0) return xt;
  const auth = headers["authorization"];
  if (typeof auth === "string") {
    const m = /^Bearer\s+(.+)$/i.exec(auth);
    if (m) return m[1].trim();
    return ""; // non-Bearer authorization material present (never silently ignored)
  }
  return null;
}

export function resolveIdentity(
  req: { headers: Record<string, unknown>; query: Record<string, unknown> },
  registry: Map<string, AgentDef>,
  opts?: { anonControl?: boolean }
): Resolved {
  const headerTok = tokenFromHeaders(req.headers ?? {});
  const qAgent = typeof req.query?.agent === "string" ? req.query.agent : null;
  const qTok = typeof req.query?.t === "string" ? req.query.t : null;

  if (headerTok !== null && qTok !== null) return { status: "invalid" }; // two credential sources
  let token: string | null = null;
  if (headerTok !== null) token = headerTok;
  else if (qAgent !== null || qTok !== null) token = qTok ?? "";

  if (token === null) {
    // Security-off mode: unauthenticated callers get the built-in "anon"
    // identity (see and control with no tokens, non-spoofable, rate-limited).
    if (opts?.anonControl) {
      const anon = registry.get("anon");
      if (anon) return { status: "agent", agent: anon };
    }
    return { status: "anon" };
  }
  if (token.length === 0) return { status: "invalid" };

  // Header credential: resolve by token; a query `agent=` is TARGETING, not a
  // credential — it must name the same agent or the request is invalid.
  if (headerTok !== null) {
    for (const a of registry.values()) {
      if (a.token && constEq(a.token, token)) {
        if (qAgent !== null && (!isValidAgentName(qAgent) || a.name !== qAgent)) return { status: "invalid" };
        return { status: "agent", agent: a };
      }
    }
    return { status: "invalid" };
  }

  // Query credential (URL-only connectors): both name and token required.
  if (qAgent === null) {
    return { status: "invalid" };
  }
  if (!isValidAgentName(qAgent)) return { status: "invalid" };
  const def = registry.get(qAgent);
  if (!def || !def.token || !constEq(def.token, token)) return { status: "invalid" };
  return { status: "agent", agent: def };
}

export function canSend(
  from: AgentDef,
  to: AgentDef,
  store: Pick<Store, "pokeCountBySender">,
  opts?: { anonControl?: boolean }
): { ok: boolean; reason?: string } {
  if (from.kind === "web" && !(opts?.anonControl && from.name === "anon")) {
    return { ok: false, reason: "web-kind agents cannot send pokes" };
  }
  if (to.kind === "system") return { ok: false, reason: "system agents are not poke targets" };
  if (from.canSendTo && !from.canSendTo.includes(to.name)) return { ok: false, reason: `sender is restricted to: ${from.canSendTo.join(", ")}` };
  if (from.trust === "untrusted" && store.pokeCountBySender(from.name, Date.now() - RATE_WINDOW_MS) >= UNTRUSTED_RATE_LIMIT) {
    return { ok: false, reason: `rate limit: ${UNTRUSTED_RATE_LIMIT} pokes/hour for untrusted senders` };
  }
  return { ok: true };
}

export function canWake(from: AgentDef, to: AgentDef): { ok: boolean; reason?: string } {
  if (to.kind !== "harness" && to.kind !== "remote") return { ok: false, reason: "recipient is not wakeable" };
  if (from.canWake) return from.canWake.includes(to.name) ? { ok: true } : { ok: false, reason: "sender wake list excludes recipient" };
  if (from.trust === "untrusted" && to.trust === "privileged") return { ok: false, reason: "untrusted senders cannot wake privileged harnesses" };
  return { ok: true };
}
