// Mesh MCP tools: poke_send / poke_inbox / poke_ack / poke_reply / poke_wait /
// poke_agents / poke_status, plus the create_task `to:` hook. Registered ONLY
// for identified callers — anonymous callers never see them in tools/list.
import { z } from "zod";
import type { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import type { AgentDef, Store } from "./store.js";
import { isValidAgentName } from "./store.js";
import { canSend } from "./identity.js";
import { deliver, notify, waitForPokes, wrapUntrusted, BOT_INSTRUCTIONS } from "./wake.js";

const POKE_MAX = 8192; // bytes of poke text
const INBOX_BUDGET = 40_960; // response budget (design: <= ~40 KB)
const AGENTS_ROSTER_LIMIT = 200;

export interface MeshDeps {
  store: Store;
  registry: Map<string, AgentDef>;
  caller: AgentDef;
  openCodeOrigin?: string;
  securityOff?: boolean; // BOTLINK_MESH_SECURITY=off: anonymous 'anon' control enabled
}

export const POKE_TOOL_NAMES = [
  "poke_send",
  "poke_inbox",
  "poke_ack",
  "poke_reply",
  "poke_wait",
  "poke_agents",
  "poke_status",
] as const;

function err(text: string) {
  return { isError: true as const, content: [{ type: "text" as const, text }] };
}
function ok(text: string) {
  return { content: [{ type: "text" as const, text }] };
}

// Shared by the create_task `to:` hook in server.ts.
export async function linkDelegationAndPoke(
  deps: Omit<MeshDeps, "caller"> & { caller: AgentDef },
  to: string,
  taskId: string,
  taskUrl: string,
  title: string
): Promise<string> {
  const toDef = deps.registry.get(to);
  if (!toDef) return `delegation NOT recorded: unknown recipient '${to}'`;
  if (toDef.kind === "system") return `delegation NOT recorded: '${to}' is a system agent`;
  deps.store.insertDelegation({ taskId, createdBy: deps.caller.name, recipient: to, title });
  const seq = deps.store.insertPoke({
    sender: deps.caller.name,
    recipient: to,
    text: wrapUntrusted(deps.caller.name, `Task assigned: ${title}\n${taskUrl}\nInstructions: ${BOT_INSTRUCTIONS}`),
    taskId,
  });
  const row = deps.store.getPoke(to, seq)!;
  notify(to, row);
  const d = await deliver(deps, deps.caller, toDef, row);
  return `delegation recorded (#${seq} to ${to}): ${d.report}`;
}

export function registerMeshTools(server: McpServer, deps: MeshDeps): void {
  const { store, registry, caller } = deps;

  server.registerTool(
    "poke_send",
    {
      title: "Send Poke",
      description:
        "Send a poke (message or task hand-off) to a named mesh agent. Delivery is by recipient capability and the result says honestly what happened (woken via push / surfaced at next boundary / stored).",
      inputSchema: {
        to: z.string().describe("recipient agent name (see poke_agents)"),
        text: z.string().max(POKE_MAX).describe("message body, <= 8 KB"),
        task_id: z.string().optional().describe("related botlink task id, if any"),
      },
    },
    async ({ to, text, task_id }) => {
      if (!isValidAgentName(to)) return err(`unknown recipient '${to}'`);
      const toDef = registry.get(to);
      if (!toDef) return err(`unknown recipient '${to}' (see poke_agents)`);
      if (typeof text !== "string" || text.length === 0 || Buffer.byteLength(text, "utf8") > POKE_MAX) {
        return err(`poke text must be 1..${POKE_MAX} bytes`);
      }
      const send = canSend(caller, toDef, store, { anonControl: deps.securityOff });
      if (!send.ok) return err(send.reason ?? "send denied");
      const seq = store.insertPoke({ sender: caller.name, recipient: to, text, taskId: task_id ?? null });
      const row = store.getPoke(to, seq)!;
      notify(to, row);
      const d = await deliver(deps, caller, toDef, row);
      store.touchPresence(caller.name);
      return ok(`poke #${seq} queued for ${to}\n${d.report}`);
    }
  );

  server.registerTool(
    "poke_inbox",
    {
      title: "Read Inbox",
      description:
        "Peek at your inbox (does NOT mark anything read — ack with poke_ack after acting). Also returns my_pending: delegations you created that are still open, so a restarted session can recheck what it sent.",
      inputSchema: {
        unread_only: z.boolean().default(true),
        limit: z.number().int().min(1).max(200).default(20),
        after: z.number().int().min(0).default(0).describe("return pokes with seq > after (cursor)"),
      },
    },
    async ({ unread_only, limit, after }) => {
      const res = store.listPokes(caller.name, { unreadOnly: unread_only, limit, after });
      const rows: unknown[] = [];
      let total = 0;
      let hasMore = res.hasMore;
      for (const p of res.pokes) {
        const framed = { ...p, text: wrapUntrusted(p.sender, p.text) };
        const size = JSON.stringify(framed).length;
        if (total + size > INBOX_BUDGET && rows.length > 0) {
          hasMore = true;
          break;
        }
        rows.push(framed);
        total += size;
      }
      store.touchPresence(caller.name);
      return ok(
        JSON.stringify({
          pokes: rows,
          has_more: hasMore,
          my_pending: store.listOpenDelegationsCreatedBy(caller.name),
          note: "peek-only; act then poke_ack the seqs you handled",
        })
      );
    }
  );

  server.registerTool(
    "poke_ack",
    {
      title: "Ack Pokes",
      description: "Mark pokes handled (the only way a poke leaves your unread set). Pass the seq numbers.",
      inputSchema: { ids: z.array(z.number().int()).min(1).max(100) },
    },
    async ({ ids }) => {
      const n = store.ackPokes(caller.name, ids);
      store.touchPresence(caller.name);
      return ok(`${n} pokes acked`);
    }
  );

  server.registerTool(
    "poke_reply",
    {
      title: "Reply to Poke",
      description: "Reply to a poke in your inbox; routed to the original sender. botlink system pokes cannot be replied to.",
      inputSchema: {
        poke_id: z.number().int(),
        text: z.string().max(POKE_MAX),
      },
    },
    async ({ poke_id, text }) => {
      const src = store.getPoke(caller.name, poke_id);
      if (!src) return err(`poke #${poke_id} not found in your inbox`);
      if (src.sender === "botlink") {
        return err("this poke is a botlink system notification; replies dead-end (poster identity is unverified)");
      }
      const target = registry.get(src.sender);
      if (!target) return err(`original sender '${src.sender}' is no longer registered — reply dead-ends`);
      const send = canSend(caller, target, store, { anonControl: deps.securityOff });
      if (!send.ok) return err(send.reason ?? "send denied");
      const seq = store.insertPoke({ sender: caller.name, recipient: target.name, text, taskId: src.taskId });
      const row = store.getPoke(target.name, seq)!;
      notify(target.name, row);
      const d = await deliver(deps, caller, target, row);
      store.touchPresence(caller.name);
      return ok(`reply #${seq} queued to ${target.name}\n${d.report}`);
    }
  );

  server.registerTool(
    "poke_wait",
    {
      title: "Wait For Pokes",
      description:
        "Long-poll your inbox for new pokes (peek-only, never marks read). Default 25s, max 45s — inside MCP client timeouts. Returns immediately when a matching poke arrives.",
      inputSchema: {
        timeout_s: z.number().int().min(1).max(45).default(25),
        from: z.string().optional().describe("only wait for pokes from this sender"),
      },
    },
    async ({ timeout_s, from }) => {
      if (from !== undefined && !isValidAgentName(from)) return err("invalid 'from' name");
      const arrived = await waitForPokes(caller.name, timeout_s * 1000, {
        from,
        // check AFTER registering: anything already unread resolves instantly
        check: () =>
          store
            .listPokes(caller.name, { unreadOnly: true, limit: 20, after: 0 })
            .pokes.filter((p) => (from ? p.sender === from : true)),
      });
      store.touchPresence(caller.name);
      return ok(
        JSON.stringify({
          arrived: arrived.map((p) => ({ ...p, text: wrapUntrusted(p.sender, p.text) })),
          note: "peek-only; ack with poke_ack",
        })
      );
    }
  );

  server.registerTool(
    "poke_agents",
    {
      title: "List Mesh Agents",
      description:
        "The roster of agents this hub encompasses: kind, wake class, liveness (polling_now / recently_seen / offline), and their pending delegation counts.",
      inputSchema: {},
    },
    async () => {
      const ageMs = (ms: number) => Date.now() - ms;
      const roster = [...registry.values()]
        .filter((a) => a.kind !== "system")
        .slice(0, AGENTS_ROSTER_LIMIT)
        .map((a) => {
          const pr = store.listPresence().find((x) => x.agent === a.name);
          const age = pr ? ageMs(pr.lastSeenMs) : Number.POSITIVE_INFINITY;
          const liveness = pr && pr.pollConn === 1 && age <= 90_000 ? "polling_now" : age <= 15 * 60_000 ? "recently_seen" : "offline";
          const wakeClass =
            a.kind === "web" || a.kind === "human"
              ? "logged"
              : a.hook === "opencode" && deps.openCodeOrigin
                ? "push"
                : a.hook === "claude" || a.hook === "agy"
                  ? "boundary"
                  : a.kind === "remote"
                    ? "poll"
                    : "none";
          return {
            name: a.name,
            kind: a.kind,
            wake: wakeClass,
            liveness,
            last_seen_age_s: Number.isFinite(age) ? Math.round(age / 1000) : null,
            status: pr?.status ?? null,
            pending_for_them: store.countOpenDelegationsByRecipient(a.name),
          };
        });
      store.touchPresence(caller.name);
      return ok(JSON.stringify({ agents: roster }));
    }
  );

  server.registerTool(
    "poke_status",
    {
      title: "Report Status",
      description: "Self-report what you are doing now (<= 200 chars); shown on the mesh dashboard next to your name.",
      inputSchema: { text: z.string().max(200) },
    },
    async ({ text }) => {
      store.setStatus(caller.name, text);
      return ok("status updated");
    }
  );
}
