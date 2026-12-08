// OpenCode plugin (example): polls the mesh hub and pushes pokes into THIS
// opencode server's sessions via its prompt API — starts idle sessions,
// steer-delivery on busy ones. For remote opencode instances the hub cannot
// reach their server API directly, so the instance polls for itself.
// NOTE: verify the plugin registration shape against the installed opencode
// version at deploy time (docs/build-plugins.md); env must supply
// BOTLINK_OC_ORIGIN (this server's API) or the plugin stays inert.
import fs from "node:fs";

export const MeshPlugin = async () => {
  const url = process.env.BOTLINK_MESH_URL;
  const base = process.env.BOTLINK_MESH_PATH || "/mesh";
  const agent = process.env.BOTLINK_MESH_AGENT;
  const ocOrigin = process.env.BOTLINK_OC_ORIGIN;
  let token = process.env.BOTLINK_MESH_TOKEN;
  if (!token && process.env.BOTLINK_MESH_TOKEN_FILE) {
    try {
      token = fs.readFileSync(process.env.BOTLINK_MESH_TOKEN_FILE, "utf8").trim();
    } catch {}
  }
  if (!url || !agent || !token || !ocOrigin) return; // inert unless fully configured

  let cursor = Number(fs.readFileSync(`${process.env.MESH_STATE_DIR || "/tmp"}/mesh-cursor-${agent}`, "utf8")) || 0;
  let backoff = 1000;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  const resolveSession = async () => {
    if (process.env.BOTLINK_MESH_OC_SESSION) return process.env.BOTLINK_MESH_OC_SESSION;
    try {
      const list = await (await fetch(`${ocOrigin}/session`, { signal: AbortSignal.timeout(5000) })).json();
      return Array.isArray(list) && list[0]?.id ? String(list[0].id) : null; // most recent session
    } catch {
      return null;
    }
  };

  const tick = async () => {
    let res;
    try {
      res = await fetch(`${url}${base}/poll?agent=${encodeURIComponent(agent)}&after=${cursor}&wait_s=25`, {
        headers: { Authorization: `Bearer ${token}` },
        signal: AbortSignal.timeout(35_000), // wait_s + 10
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
    } catch {
      backoff = Math.min(backoff * 2, 30_000);
      await sleep(backoff + Math.floor(Math.random() * backoff)); // jittered, never a tight storm
      return;
    }
    backoff = 1000;
    const data = await res.json().catch(() => null);
    if (!data?.pokes?.length) return;
    cursor = data.cursor ?? cursor;
    try {
      fs.writeFileSync(`${process.env.MESH_STATE_DIR || "/tmp"}/mesh-cursor-${agent}`, String(cursor), { mode: 0o600 });
    } catch {}
    const senders = [...new Set(data.pokes.map((p) => p.sender))].join(", ");
    const text = `Mesh pokes waiting from: ${senders} (${data.pokes.length} unread). Call poke_inbox now and act on them, then poke_ack.`;
    const sessionId = await resolveSession();
    if (!sessionId) return;
    await fetch(`${ocOrigin}/api/session/${encodeURIComponent(sessionId)}/prompt`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ text, delivery: "steer" }), // starts idle sessions; steer on busy ones
      signal: AbortSignal.timeout(10_000),
    }).catch(() => {});
  };

  setInterval(tick, 1000); // cheap tick; the long-poll does the actual waiting
};
