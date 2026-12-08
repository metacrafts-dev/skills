// botlink-mcp — MCP server exposing botlink tasks end to end: read tools
// (get_task, search_snapshot, read_snapshot_file, read_raw_chunk), lifecycle
// tools (create_task, list_tasks, post_diff, get_diffs, get_diff,
// harvest_prs, delete_task) and run_checks (pnpm suites at the task's base
// commit). This one process ALSO fronts botlink itself: paths other than
// /mcp and /healthz are proxied to the local botlink service, so
// botlink.<host> serves both the web API and /mcp from one hostname.
import crypto from "node:crypto";
import fsSync from "node:fs";
import fs from "node:fs/promises";
import http from "node:http";
import path from "node:path";
import { execFile } from "node:child_process";
import express, { type Request, type Response, type NextFunction } from "express";
import { z } from "zod";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/streamableHttp.js";
import {
  loadTaskBundle,
  readByteRange,
  readSnapshotFileSlice,
  searchSnapshot,
  taskPathFromUrl,
} from "./repomix-index.js";
import { isValidAgentName, loadRegistry, openStore, type AgentDef } from "./mesh/store.js";
import { resolveIdentity } from "./mesh/identity.js";
import { linkDelegationAndPoke, registerMeshTools } from "./mesh/tools.js";
import { notify } from "./mesh/wake.js";
import { registerMeshHttp } from "./mesh/http.js";
import { startReconciler } from "./mesh/reconciler.js";

const PORT = Number(process.env.BOTLINK_MCP_PORT ?? 8792);
const BEARER_TOKEN = process.env.BOTLINK_MCP_BEARER_TOKEN ?? "";
const BOTLINK_BIN = process.env.BOTLINK_BIN ?? "/opt/botlink/botlink";
const BOTLINK_ADMIN_TOKEN = process.env.BOTLINK_ADMIN_TOKEN ?? "";
// Both keys are optional and off unless switched on (see botlink-keys).
const MCP_AUTH = process.env.BOTLINK_MCP_AUTH === "on";
const ADMIN_AUTH = process.env.BOTLINK_ADMIN_AUTH === "on";
const adminDenied = (token: string | undefined) =>
  ADMIN_AUTH && (!BOTLINK_ADMIN_TOKEN || token !== BOTLINK_ADMIN_TOKEN);
const ADMIN_ARG = z.string().optional().describe("botlink admin token; only needed when the admin key is enabled");
// Where the task's source repositories live ON THIS HOST (create_task and
// run_checks resolve <repo_root>/<repo-name> from the task metadata).
const REPO_ROOT = process.env.BOTLINK_MCP_REPO_ROOT ?? "/root/workspace/projects";
const CHECKS_ROOT = process.env.BOTLINK_MCP_CHECKS_DIR ?? "/opt/botlink-mcp/checks";

// ---- mesh (poke messaging) -----------------------------------------------
// One store for the whole process; the server itself stays per-request
// stateless. Registry is re-read per request (last-known-good on parse errors).
const MESH_DATA_DIR = process.env.BOTLINK_MCP_DATA_DIR ?? path.join(path.dirname(CHECKS_ROOT), "mesh-data");
const OPEN_CODE_ORIGIN = process.env.OPENCODE_ORIGIN ?? "";
const MESH_PATH = process.env.BOTLINK_MCP_MESH_PATH ?? "/mesh";
const MESH_SECURITY_OFF = process.env.BOTLINK_MESH_SECURITY !== "on"; // open by default (operator decision); BOTLINK_MESH_SECURITY=on re-locks
let meshPublish: ((type: string, data: unknown) => void) | null = null;
const meshStore = openStore(MESH_DATA_DIR, (row) => {
  notify(row.recipient, row);
  meshPublish?.("poke.sent", {
    seq: row.seq,
    sender: row.sender,
    recipient: row.recipient,
    state: row.state,
    ts: row.ts,
    taskId: row.taskId,
    textLen: row.text.length,
  });
});

// Round guidance (lifecycle contract): goes in the MCP server `instructions`
// AND at the top of every get_task output. Written as direct instructions to
// the web model, ≤ 12 lines.
const ROUND_GUIDANCE = [
  "Web chats fail after about 40 tool calls per turn: work in rounds of at most 30 tool calls.",
  "- First call task_status with state=delivered, then state=started.",
  "- Batch reads with read_snapshot_files (up to 10 files in one call) instead of repeated read_snapshot_file calls.",
  "- Batch ALL of a round's edits into ONE apply_edits call.",
  '- End each round with task_status state=progress and a note like "Round N: did X; next Y", then stop and tell the user "Round N done — reply continue".',
  "- When finished, check your work with get_draft_diff, then call complete_task with a short summary.",
].join("\n");

// ---- helpers ---------------------------------------------------------

function run(cmd: string, args: string[], opts: Record<string, unknown> = {}) {
  return new Promise<{ code: number; out: string }>((resolve) => {
    execFile(cmd, args, { timeout: 20 * 60_000, maxBuffer: 8 * 1024 * 1024, ...opts }, (err, stdout, stderr) => {
      resolve({ code: err && typeof (err as { code?: number }).code === "number" ? (err as { code: number }).code : err ? 1 : 0, out: `${stdout}${stderr ? (stdout ? "\n" : "") + stderr : ""}` });
    });
  });
}

async function botlinkCLI(args: string[]) {
  const r = await run(BOTLINK_BIN, args);
  return { ok: r.code === 0, out: r.out.trim() };
}

// cleanupSkippable reports whether a failed `botlink cleanup <id>` is the
// idempotent no-op case: the task has no GitHub repo (created without
// --github). An already-deleted repo is already exit 0 in the CLI itself
// (ghRepoGone in botlink/github.go); anything else stays a hard error.
// Shared by pickup_task and delete_task.
function cleanupSkippable(out: string) {
  return /no github repo/.test(out);
}

async function botlinkFetch(taskPath: string, tail: string, init?: RequestInit) {
  const res = await fetch(`${process.env.BOTLINK_ORIGIN ?? "http://127.0.0.1:8791"}${taskPath}${tail}`, init);
  const text = await res.text();
  return { status: res.status, ok: res.ok, text };
}

const READ_ONLY_ANNOTATIONS = {
  readOnlyHint: true,
  destructiveHint: false,
  idempotentHint: true,
  openWorldHint: true,
} as const;

function textResult(text: string) {
  return { content: [{ type: "text" as const, text }] };
}

function errorResult(err: unknown) {
  const message = err instanceof Error ? err.message : String(err);
  return {
    isError: true,
    content: [{ type: "text" as const, text: `Error: ${message}` }],
  };
}

// One run_checks at a time. Module scope (unlike the deployed dist, which
// recreates the flag per request and so never guards anything — a live bug).
let checksBusy = false;

function createMrtServer(mesh?: { registry: Map<string, AgentDef>; agent?: AgentDef }): McpServer {
  const server = new McpServer({ name: "botlink-mcp", version: "0.1.0" }, { instructions: ROUND_GUIDANCE });
  // Mesh tools exist only for identified callers; anonymous callers never see them.
  if (mesh?.agent && mesh.registry) {
    registerMeshTools(server, { store: meshStore, registry: mesh.registry, caller: mesh.agent, openCodeOrigin: OPEN_CODE_ORIGIN || undefined, securityOff: MESH_SECURITY_OFF });
  }

  server.registerTool(
    "get_task",
    {
      title: "Get Botlink Task",
      description:
        "Fetches a botlink task URL, returns the round guidance, prompt.md and an indexed manifest of files in snapshot.txt. Batch your file reads with read_snapshot_files (up to 10 files per call).",
      inputSchema: {
        url: z
          .string()
          .url()
          .describe("botlink task URL (https://botlink.bitrails.dev/t/<id>/<token>/)"),
        path_prefix: z.string().optional().describe("Filter the file manifest by path prefix"),
        manifest_offset: z.number().int().min(0).default(0),
        manifest_limit: z.number().int().min(1).max(500).default(250),
        include_prompt: z.boolean().default(true),
        force_refresh: z.boolean().default(false),
      },
      annotations: READ_ONLY_ANNOTATIONS,
    },
    async ({
      url,
      path_prefix,
      manifest_offset,
      manifest_limit,
      include_prompt,
      force_refresh,
    }) => {
      try {
        const bundle = await loadTaskBundle(url, force_refresh);
        const filtered = path_prefix
          ? bundle.files.filter((f) => f.path.startsWith(path_prefix))
          : bundle.files;
        const page = filtered.slice(manifest_offset, manifest_offset + manifest_limit);

        const sections: string[] = [
          "# Round guidance",
          ROUND_GUIDANCE,
          "",
          "# Task",
          `- task: ${bundle.taskUrl}`,
          `- prompt_bytes: ${bundle.promptBytes}`,
          `- snapshot_bytes: ${bundle.snapshotBytes}`,
          `- indexed_files: ${bundle.files.length} (matching filter: ${filtered.length})`,
        ];

        if (include_prompt) {
          const maxPromptBytes = 32_768;
          const promptRaw = await readByteRange(
            bundle.promptPath,
            0,
            Math.min(bundle.promptBytes, maxPromptBytes)
          );
          sections.push("", "# prompt.md", promptRaw.toString("utf8"));
          if (bundle.promptBytes > maxPromptBytes) {
            sections.push(
              `\n[prompt.md truncated at ${maxPromptBytes} of ${bundle.promptBytes} bytes. Call read_raw_chunk(file="prompt.md", offset_bytes=${maxPromptBytes}) to continue.]`
            );
          }
        }

        sections.push(
          "",
          `# Snapshot Manifest (${manifest_offset + 1}..${manifest_offset + page.length} of ${filtered.length})`,
          ...page.map((f) => `${f.path}\t(${f.lines} lines, ${f.bytes} B)`)
        );

        if (manifest_offset + page.length < filtered.length) {
          sections.push(
            `\n[More files available. Call get_task with include_prompt=false, manifest_offset=${manifest_offset + page.length}.]`
          );
        }
        if (bundle.files.length === 0 && bundle.snapshotBytes > 0) {
          sections.push("\n[No repomix plain-style file headers detected. Use read_raw_chunk on snapshot.txt.]");
        }
        return textResult(sections.join("\n"));
      } catch (err) {
        return errorResult(err);
      }
    }
  );

  server.registerTool(
    "search_snapshot",
    {
      title: "Search Snapshot",
      description:
        "Searches indexed files inside snapshot.txt for a substring or regex; returns matches with line numbers and context. Batch the follow-up reads with read_snapshot_files (up to 10 files per call).",
      inputSchema: {
        url: z.string().url().describe("botlink task URL"),
        pattern: z.string().min(1).max(256).describe("Substring or regex pattern"),
        is_regex: z.boolean().default(false),
        case_sensitive: z.boolean().default(false),
        path_prefix: z.string().optional().describe("Limit search to files starting with this path"),
        max_results: z.number().int().min(1).max(100).default(30),
        context_lines: z.number().int().min(0).max(5).default(1),
      },
      annotations: READ_ONLY_ANNOTATIONS,
    },
    async ({ url, pattern, is_regex, case_sensitive, path_prefix, max_results, context_lines }) => {
      try {
        const bundle = await loadTaskBundle(url);
        const result = await searchSnapshot(bundle, {
          pattern,
          isRegex: is_regex,
          caseSensitive: case_sensitive,
          pathPrefix: path_prefix,
          maxResults: max_results,
          contextLines: context_lines,
        });
        if (result.matches.length === 0) {
          return textResult(`No matches for "${pattern}" across ${result.searchedFiles} file(s).`);
        }
        const body = result.matches.map((m) => `### ${m.path}:${m.line}\n${m.snippet}`).join("\n\n");
        const footer = result.truncated
          ? `\n\n[Truncated at ${result.matches.length} matches. Narrow with path_prefix or a more specific pattern.]`
          : `\n\n[${result.matches.length} match(es) across ${result.searchedFiles} file(s).]`;
        return textResult(body + footer);
      } catch (err) {
        return errorResult(err);
      }
    }
  );

  server.registerTool(
    "read_snapshot_file",
    {
      title: "Read Snapshot File",
      description:
        "Reads a specific file (or line range) from snapshot.txt using the repomix manifest index. Prefer read_snapshot_files to batch up to 10 files in one call.",
      inputSchema: {
        url: z.string().url().describe("botlink task URL"),
        path: z.string().min(1).describe("Exact relative file path from the manifest"),
        start_line: z.number().int().min(1).default(1),
        end_line: z.number().int().min(1).optional(),
        max_chars: z.number().int().min(1_000).max(80_000).default(40_000),
      },
      annotations: READ_ONLY_ANNOTATIONS,
    },
    async ({ url, path: filePath, start_line, end_line, max_chars }) => {
      try {
        const bundle = await loadTaskBundle(url);
        const slice = await readSnapshotFileSlice(bundle, filePath, start_line, end_line, max_chars);
        const header =
          `# ${slice.path} (lines ${slice.startLine}..${slice.endLine} of ${slice.totalLines})` +
          (slice.hasMore ? ` — next_start_line=${slice.nextStartLine}` : " — EOF");
        return textResult(`${header}\n\n${slice.text}`);
      } catch (err) {
        return errorResult(err);
      }
    }
  );

  server.registerTool(
    "read_raw_chunk",
    {
      title: "Read Raw Chunk",
      description:
        "Reads a raw byte range from prompt.md or snapshot.txt for pagination or non-repomix dumps.",
      inputSchema: {
        url: z.string().url().describe("botlink task URL"),
        file: z.enum(["prompt.md", "snapshot.txt"]),
        offset_bytes: z.number().int().min(0).default(0),
        max_bytes: z.number().int().min(1_024).max(65_536).default(32_768),
      },
      annotations: READ_ONLY_ANNOTATIONS,
    },
    async ({ url, file, offset_bytes, max_bytes }) => {
      try {
        const bundle = await loadTaskBundle(url);
        const targetPath = file === "prompt.md" ? bundle.promptPath : bundle.snapshotPath;
        const stat = await fs.stat(targetPath);
        if (offset_bytes >= stat.size) {
          return textResult(`EOF: offset_bytes (${offset_bytes}) >= file size (${stat.size} bytes).`);
        }
        const chunk = await readByteRange(targetPath, offset_bytes, max_bytes);
        const nextOffset = offset_bytes + chunk.byteLength;
        const hasMore = nextOffset < stat.size;
        const header =
          `# ${file} (bytes ${offset_bytes}..${nextOffset} of ${stat.size})` +
          (hasMore ? ` — next_offset_bytes=${nextOffset}` : " — EOF");
        return textResult(`${header}\n\n${chunk.toString("utf8")}`);
      } catch (err) {
        return errorResult(err);
      }
    }
  );

  server.registerTool(
    "read_snapshot_files",
    {
      title: "Read Snapshot Files (batch)",
      description:
        "Batch read: up to 10 snapshot files in ONE call — prefer this over repeated read_snapshot_file calls. One combined text block with an even per-file budget; per file it states whether it was truncated and the next_start_line.",
      inputSchema: {
        url: z.string().url().describe("botlink task URL"),
        paths: z
          .array(z.string().min(1).describe("exact relative file path from the manifest"))
          .min(1)
          .max(10)
          .describe("up to 10 file paths in one call"),
        max_lines_each: z.number().int().min(1).default(400).describe("max lines per file (default 400)"),
      },
      annotations: READ_ONLY_ANNOTATIONS,
    },
    async ({ url, paths, max_lines_each }) => {
      try {
        const bundle = await loadTaskBundle(url);
        // One overall text cap, split evenly across the requested files
        // (headers and truncation notes come out of a per-file allowance).
        const TOTAL_CHARS = 45_000;
        const HEADER_ALLOWANCE = 160;
        const perFile = Math.max(1_000, Math.floor((TOTAL_CHARS - paths.length * HEADER_ALLOWANCE) / paths.length));
        const sections = [
          `# Snapshot files (${paths.length} requested, ${perFile} chars budget each)`,
        ];
        let truncatedCount = 0;
        for (const p of paths) {
          let block: string;
          try {
            const slice = await readSnapshotFileSlice(bundle, p, 1, max_lines_each, perFile);
            // readSnapshotFileSlice always includes line 1; hard-truncate so a
            // single-line file cannot blow the per-file (and overall) budget.
            // A cut body must say TRUNCATED even when no next line exists.
            const cut = slice.text.length > perFile;
            const body = cut ? slice.text.slice(0, perFile) : slice.text;
            const truncated = slice.hasMore || cut;
            const header =
              `## ${slice.path} (lines ${slice.startLine}..${slice.endLine} of ${slice.totalLines})` +
              (truncated
                ? ` — TRUNCATED${slice.nextStartLine ? `, next_start_line=${slice.nextStartLine}` : " (line exceeds the per-file budget)"}`
                : " — EOF");
            if (truncated) truncatedCount++;
            block = `${header}\n${body}`;
          } catch (err) {
            block = `## ${p} — ERROR: ${err instanceof Error ? err.message : String(err)}`;
          }
          sections.push("", block);
        }
        if (truncatedCount > 0) {
          sections.push(
            ``,
            `[${truncatedCount} file(s) truncated; continue per file with read_snapshot_file using its next_start_line.]`
          );
        }
        return textResult(sections.join("\n"));
      } catch (err) {
        return errorResult(err);
      }
    }
  );

  // ---- lifecycle tools ------------------------------------------------

  server.registerTool(
    "create_task",
    {
      title: "Create Botlink Task",
      description:
        "Creates a botlink task from a repository ON THIS HOST: snapshot via repomix at a pinned commit, secret-swept, plus the short-lived GitHub export repo (github defaults to true). HARNESS-side: returns the task id, the public link, the GitHub repo URL and the wait command to run as a visible background job.",
      inputSchema: {
        title: z.string().min(1).describe("readable task title"),
        desc: z.string().default("").describe("readable description"),
        prompt: z.string().min(1).describe("full prompt text for the bot"),
        repo: z.string().min(1).describe("repository name under BOTLINK_MCP_REPO_ROOT or an absolute path on this host"),
        sha: z.string().default("origin/dev").describe("commit to snapshot (origin is fetched first)"),
        source_session: z.string().min(1).describe("session that creates/owns this task (stored in meta.json)"),
        root_dir: z.string().min(1).describe("project root dir for the task (stored in meta.json)"),
        model_hint: z.string().default("").describe("optional hint about the target model (stored in meta.json)"),
        github: z.boolean().default(true).describe("also publish the short-lived GitHub export repo (default true)"),
        to: z
          .string()
          .optional()
          .describe("delegate to a named mesh agent: validated BEFORE creation, records the delegation, pokes them the task link (identified callers only)"),
      },
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
    },
    async ({ title, desc, prompt, repo, sha, source_session, root_dir, model_hint, github, to }) => {
      try {
        // Delegate validation happens BEFORE anything expensive: no orphaned
        // tasks or GitHub export repos on a typo'd recipient.
        let toDef: AgentDef | undefined;
        if (to !== undefined) {
          if (!mesh?.agent) return errorResult("poke delegation needs an identified caller (no agent token)");
          if (!isValidAgentName(to)) return errorResult(`invalid recipient '${to}'`);
          toDef = mesh.registry.get(to);
          if (!toDef) return errorResult(`unknown recipient '${to}' (see poke_agents)`);
          if (toDef.kind === "system") return errorResult("system agents are not delegation targets");
        }
        const abs = repo.startsWith("/") ? repo : `${REPO_ROOT}/${repo}`;
        const hasOrigin = await run("git", ["-C", abs, "remote", "get-url", "origin"]);
        if (hasOrigin.code === 0) {
          const fr = await run("git", ["-C", abs, "fetch", "-q", "origin"]);
          if (fr.code !== 0) return errorResult(`git fetch in ${abs} failed:\n${fr.out.slice(-2000)}`);
        }
        const tmp = `/tmp/mrt-prompt-${crypto.randomUUID()}`;
        await fs.writeFile(tmp, prompt, { mode: 0o600 });
        try {
          const args = [
            "create",
            "-title", title,
            "-desc", desc,
            "-prompt", tmp,
            "-repo", abs,
            "-sha", sha,
            "-source", source_session,
            "-root", root_dir,
            "-model", model_hint,
            `-github=${github}`,
          ];
          const { ok, out } = await botlinkCLI(args);
          if (!ok) return errorResult(out);
          const norm = (s: string) =>
            s
              .split("\n")
              .map((l) => l.replace("http://HOST:8791", "https://botlink.bitrails.dev"))
              .join("\n");
          const id = out.match(/^created (\S+)$/m)?.[1] ?? "";
          const link = out.match(/^link: (\S+)$/m)?.[1] ?? "";
          const githubUrl = out.match(/^github: (\S+)/m)?.[1] ?? "";
          const waitCmd = out.match(/^wait: (.+)$/m)?.[1]?.trim() ?? "";
          if (!id || !link) return textResult(norm(out)); // unrecognized output: surface it raw, links normalized
          const lines = ["# Task created", `- task id: ${id}`, `- link: ${norm(link)}`];
          if (githubUrl) lines.push(`- github: ${norm(githubUrl)}`);
          if (to !== undefined && mesh?.agent && toDef) {
            lines.push(
              `- poke: ${await linkDelegationAndPoke(
                { store: meshStore, registry: mesh.registry, caller: mesh.agent, openCodeOrigin: OPEN_CODE_ORIGIN || undefined },
                to,
                id,
                norm(link),
                title
              )}`
            );
          }
          if (waitCmd) {
            lines.push(`- wait: ${waitCmd}`);
          } else {
            // A binary old enough to lack the wait: line also lacks
            // -source/-root/-model and dies at flag parsing; synthesize the
            // same command from the parsed link rather than shipping none.
            const origin = process.env.BOTLINK_ORIGIN ?? "http://127.0.0.1:8791";
            lines.push(`- wait: curl -s "${origin}${taskPathFromUrl(link)}wait?timeout=14400"`);
          }
          lines.push(
            "",
            "Run ONE wait as a visible background job (Claude Code: Bash run_in_background) — never a short re-poll loop; re-issue only when it exits 408. When it exits 200: get_diffs, apply, then pickup_task (marks picked_up and deletes the GitHub repo)."
          );
          return textResult(lines.join("\n"));
        } finally {
          await fs.rm(tmp, { force: true });
        }
      } catch (err) {
        return errorResult(err);
      }
    }
  );

  server.registerTool(
    "list_tasks",
    {
      title: "List Botlink Tasks",
      description:
        "Pulls tasks (including ones created on other hosts) and lists them with totals, state, progress, source, model, last event time, the model link (pass it to get_task) and the optional GitHub code repo. Filter by state, source or model. Needs admin_token only when the admin key is enabled.",
      inputSchema: {
        state: z.enum(["created", "delivered", "started", "progress", "completed", "failed", "picked_up"]).optional(),
        source: z.string().optional().describe("substring of the source session name"),
        model: z.string().optional().describe("substring of the model hint"),
        sort: z.enum(["created", "status"]).default("created"),
        order: z.enum(["desc", "asc"]).default("desc"),
        limit: z.number().int().min(1).max(200).default(30),
        admin_token: ADMIN_ARG,
      },
      annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: true },
    },
    async ({ state, source, model, sort, order, limit, admin_token }) => {
      try {
        const r = await fetch(
          `${process.env.BOTLINK_ORIGIN ?? "http://127.0.0.1:8791"}/panel/api/tasks?pull=1&sort=${sort}&order=${order}`,
          {
            headers: { Authorization: `Bearer ${admin_token ?? ""}` },
            signal: AbortSignal.timeout(120_000),
          }
        );
        if (!r.ok) return errorResult(`task list: HTTP ${r.status}`);
        const all = (await r.json()) as Array<{
          id: string;
          title?: string;
          state: string;
          pct?: number;
          source_session?: string;
          model_hint?: string;
          created?: string;
          last_event?: string;
          link: string;
          github_repo?: string;
        }>;
        const has = (v: unknown, q: string | undefined) =>
          !q || String(v ?? "").toLowerCase().includes(q.toLowerCase());
        const hits = all.filter(
          (t) => (!state || t.state === state) && has(t.source_session, source) && has(t.model_hint, model)
        );
        const counts: Record<string, number> = {};
        for (const t of all) counts[String(t.state)] = (counts[String(t.state)] ?? 0) + 1;
        const one = (v: unknown) => String(v || "-").replace(/\s+/g, " ");
        const lines = hits.slice(0, limit).map((t) =>
          [
            `- ${one(t.title)} [${t.state}${Number(t.pct) >= 0 ? ` ${t.pct}%` : ""}]`,
            `  id: ${t.id} | source: ${one(t.source_session)} | model: ${one(t.model_hint)}`,
            `  created: ${one(t.created)} | last event: ${one(t.last_event)}`,
            `  model link: ${t.link}`,
            ...(t.github_repo ? [`  github: https://github.com/${t.github_repo}`] : []),
          ].join("\n")
        );
        return textResult(
          [
            `${all.length} tasks (${Object.entries(counts).map(([k, n]) => `${k} ${n}`).join(", ") || "none"}); ${hits.length} match, showing ${lines.length}.`,
            ...(r.headers.get("x-botlink-pull")
              ? ["WARNING: pulling from the storage box failed; list may be incomplete."]
              : []),
            ...lines,
          ].join("\n")
        );
      } catch (err) {
        return errorResult(err);
      }
    }
  );

  server.registerTool(
    "post_diff",
    {
      title: "Post Diff",
      description:
        "Posts a git diff (the bot's work) to a botlink task. Same as the page's input box / POST API. Web models: prefer apply_edits (whole files / search+replace, batched in one call).",
      inputSchema: {
        url: z.string().url().describe("botlink task URL"),
        name: z.string().default("bot").describe("submitter name"),
        diff: z.string().min(1).describe("the complete git diff"),
      },
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
    },
    async ({ url, name, diff }) => {
      try {
        const taskPath = taskPathFromUrl(url);
        const r = await botlinkFetch(taskPath, `diffs?name=${encodeURIComponent(name)}`, {
          method: "POST",
          headers: { "Content-Type": "text/plain" },
          body: diff,
        });
        if (!r.ok) return errorResult(`post failed: HTTP ${r.status}${r.text ? `: ${tail(r.text, 500)}` : ""}`);
        const { text } = await botlinkFetch(taskPath, "diffs");
        return textResult(r.text.trim() + "\ncurrent diffs: " + text.trim());
      } catch (err) {
        return errorResult(err);
      }
    }
  );

  server.registerTool(
    "get_diffs",
    {
      title: "Get Diffs",
      description: "Lists the diffs posted to a task; or returns one diff's content when name is given.",
      inputSchema: {
        url: z.string().url().describe("botlink task URL"),
        name: z.string().optional().describe("exact patch file name to read"),
      },
      annotations: READ_ONLY_ANNOTATIONS,
    },
    async ({ url, name }) => {
      const taskPath = taskPathFromUrl(url);
      const tail = name ? `diff/${encodeURIComponent(name)}` : "diffs";
      const r = await botlinkFetch(taskPath, tail);
      if (!r.ok) return errorResult(`HTTP ${r.status}`);
      return textResult(r.text);
    }
  );

  server.registerTool(
    "harvest_prs",
    {
      title: "Harvest PRs",
      description:
        "Pulls new pull-request diffs from a task's short-lived GitHub export repo into the task. Needs admin_token only when the admin key is enabled.",
      inputSchema: {
        url: z.string().url().describe("botlink task URL"),
        admin_token: ADMIN_ARG,
      },
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: true },
    },
    async ({ url, admin_token }) => {
      const taskPath = taskPathFromUrl(url);
      if (adminDenied(admin_token)) return errorResult("admin token mismatch");
      const r = await botlinkCLI(["harvest", idFromTaskPath(taskPath)]);
      return r.ok ? textResult(r.out) : errorResult(r.out);
    }
  );

  server.registerTool(
    "delete_task",
    {
      title: "Delete Task",
      description:
        "Deletes a botlink task (local + storage box) and, with github: true, its short-lived GitHub export repo first. Needs admin_token only when the admin key is enabled.",
      inputSchema: {
        url: z.string().url().describe("botlink task URL"),
        admin_token: ADMIN_ARG,
        github: z.boolean().default(true).describe("also delete the short-lived GitHub repo, if the task has one"),
      },
      annotations: { readOnlyHint: false, destructiveHint: true, idempotentHint: true, openWorldHint: false },
    },
    async ({ url, admin_token, github }) => {
      const taskPath = taskPathFromUrl(url);
      if (adminDenied(admin_token)) return errorResult("admin token mismatch");
      const id = idFromTaskPath(taskPath);
      let skipLine = "";
      if (github) {
        const c = await botlinkCLI(["cleanup", id]);
        if (!c.ok) {
          // pickup_task's rule: a task without a GitHub repo has nothing to
          // clean — skip the cleanup and still delete the task itself.
          if (!cleanupSkippable(c.out)) return errorResult(`cleanup: ${c.out}`);
          skipLine = "no GitHub export repo on this task; cleanup skipped";
        }
      }
      const r = await botlinkCLI(["delete", id]);
      if (!r.ok) return errorResult(r.out);
      return textResult(r.out + (skipLine ? `\n${skipLine}` : ""));
    }
  );

  server.registerTool(
    "task_status",
    {
      title: "Set Task Status",
      description:
        "Reports a lifecycle status event for a task (POST status). States: delivered (I took the task), started (working on it), progress (END EVERY ROUND with this + a note), completed / failed (prefer complete_task for completed). First calls after receiving a task: delivered, then started.",
      inputSchema: {
        url: z.string().url().describe("botlink task URL"),
        who: z
          .string()
          .min(1)
          .max(40)
          .describe(
            "your model name; the server lowercases it and allows [a-z0-9._-] — keep it stable across the task"
          ),
        state: z.enum(["delivered", "started", "progress", "completed", "failed"]),
        note: z.string().max(4000).optional().describe('short note; for progress use "Round N: did X; next Y"'),
        pct: z.number().int().min(0).max(100).optional().describe("optional progress percentage 0-100"),
      },
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
    },
    async ({ url, who, state, note, pct }) => {
      try {
        const taskPath = taskPathFromUrl(url);
        const body: { state: string; who: string; note?: string; pct?: number } = { state, who };
        if (note !== undefined) body.note = note;
        if (pct !== undefined) body.pct = pct;
        const r = await botlinkFetch(taskPath, "status", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        if (!r.ok) return errorResult(`status failed: HTTP ${r.status}${r.text ? `: ${tail(r.text, 500)}` : ""}`);
        return textResult(r.text.trim());
      } catch (err) {
        return errorResult(err);
      }
    }
  );

  server.registerTool(
    "apply_edits",
    {
      title: "Apply Edits",
      description:
        "Submits edits to the task's draft overlay — batch ALL of a round's edits into ONE call (do not call per file). Each edit is exactly one of: whole-file content, exact search+replace (search must match exactly once), or delete:true. All-or-nothing: on 422 nothing is written and the per-edit errors come back readable — fix and retry with one call.",
      inputSchema: {
        url: z.string().url().describe("botlink task URL"),
        who: z
          .string()
          .min(1)
          .max(40)
          .describe(
            "your model name; the server lowercases it and allows [a-z0-9._-] — keep it stable across the task"
          ),
        edits: z
          .array(
            z.object({
              path: z.string().min(1).describe("repo-relative file path (no absolute path, no '..')"),
              content: z.string().optional().describe("MODE write: full new content of the file"),
              search: z
                .string()
                .optional()
                .describe("MODE replace: exact text to replace (must match exactly once); requires replace"),
              replace: z.string().optional().describe("MODE replace: replacement text; requires search"),
              delete: z.boolean().optional().describe("MODE delete: true to delete the file"),
            })
          )
          .min(1)
          .describe("all of this round's edits in ONE call"),
      },
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
    },
    async ({ url, who, edits }) => {
      try {
        const taskPath = taskPathFromUrl(url);
        // Client-side check (contract): every edit is exactly one of
        // content | search+replace | delete — reject mixed/incomplete modes
        // before spending a round trip.
        const problems: string[] = [];
        for (let i = 0; i < edits.length; i++) {
          const e = edits[i];
          const hasContent = typeof e.content === "string";
          const hasSearch = typeof e.search === "string";
          const hasReplace = typeof e.replace === "string";
          const hasDelete = e.delete === true;
          const modes = [hasContent, hasSearch || hasReplace, hasDelete].filter(Boolean).length;
          const label = `edit ${i} (${e.path})`;
          if (modes === 0) problems.push(`${label}: set exactly one of content, search+replace, or delete:true`);
          else if (modes > 1)
            problems.push(`${label}: mixed modes — set exactly ONE of content, search+replace, delete:true`);
          else if (hasSearch !== hasReplace) problems.push(`${label}: search and replace must be given together`);
        }
        if (problems.length > 0) {
          return errorResult(`edits not sent — fix and retry with ONE apply_edits call:\n${problems.join("\n")}`);
        }
        const r = await botlinkFetch(taskPath, `edits?name=${encodeURIComponent(who)}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ edits }),
        });
        if (r.status === 422) {
          let msg = `edits rejected, nothing written: HTTP 422`;
          try {
            const j = JSON.parse(r.text);
            if (Array.isArray(j.errors) && j.errors.length > 0) {
              msg =
                "edits rejected, nothing written — fix these and retry with ONE apply_edits call:\n" +
                j.errors.map((e: { index: number; path: string; error: string }) => `- edit ${e.index} (${e.path}): ${e.error}`).join("\n");
            }
          } catch {
            // non-JSON 422 body: keep the generic line
          }
          return errorResult(msg);
        }
        if (!r.ok) return errorResult(`apply_edits failed: HTTP ${r.status}${r.text ? `: ${tail(r.text, 500)}` : ""}`);
        return textResult(r.text.trim());
      } catch (err) {
        return errorResult(err);
      }
    }
  );

  server.registerTool(
    "get_draft_diff",
    {
      title: "Get Draft Diff",
      description:
        "Reads the unified git diff of your draft overlay vs the base snapshot (GET draft). Call it before complete_task to check your work. Capped like the other reads; says so when truncated.",
      inputSchema: {
        url: z.string().url().describe("botlink task URL"),
        who: z.string().min(1).max(40).describe("your model name (the same one used for apply_edits)"),
      },
      annotations: READ_ONLY_ANNOTATIONS,
    },
    async ({ url, who }) => {
      try {
        const taskPath = taskPathFromUrl(url);
        const r = await botlinkFetch(taskPath, `draft?name=${encodeURIComponent(who)}`);
        if (!r.ok)
          return errorResult(`get_draft_diff failed: HTTP ${r.status}${r.text ? `: ${tail(r.text, 500)}` : ""}`);
        if (!r.text.trim()) return textResult("(empty draft — no changes recorded for this name yet)");
        const MAX_CHARS = 45_000;
        if (r.text.length > MAX_CHARS) {
          return textResult(
            r.text.slice(0, MAX_CHARS) +
              `\n\n[truncated: showing first ${MAX_CHARS} of ${r.text.length} chars of the draft diff]`
          );
        }
        return textResult(r.text);
      } catch (err) {
        return errorResult(err);
      }
    }
  );

  server.registerTool(
    "complete_task",
    {
      title: "Complete Task",
      description:
        "Finishes your work: submits the draft overlay (POST draft/submit; an empty draft is noted and skipped) and marks the task completed with your summary as the note. Check with get_draft_diff first.",
      inputSchema: {
        url: z.string().url().describe("botlink task URL"),
        who: z.string().min(1).max(40).describe("your model name (the same one used for apply_edits)"),
        summary: z.string().min(1).max(4000).describe("short summary of the work done (becomes the completed event's note)"),
        pct: z
          .number()
          .int()
          .min(0)
          .max(100)
          .default(100)
          .describe("completion percentage recorded with the completed event (default 100)"),
      },
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
    },
    async ({ url, who, summary, pct }) => {
      try {
        const taskPath = taskPathFromUrl(url);
        const s = await botlinkFetch(taskPath, `draft/submit?name=${encodeURIComponent(who)}`, { method: "POST" });
        let diffName = "";
        let submitLine: string;
        if (s.ok) {
          try {
            diffName = JSON.parse(s.text).diff ?? "";
          } catch {
            // non-JSON body: fall through with no diff name
          }
          submitLine = diffName ? `stored diff: ${diffName}` : "draft submitted";
        } else if (s.status === 409) {
          submitLine = "draft is empty — nothing submitted; marking completed anyway";
        } else {
          return errorResult(`draft/submit failed: HTTP ${s.status}${s.text ? `: ${tail(s.text, 500)}` : ""}`);
        }
        const c = await botlinkFetch(taskPath, "status", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ state: "completed", who, note: summary, pct }),
        });
        if (!c.ok)
          return errorResult(`status completed failed: HTTP ${c.status}${c.text ? `: ${tail(c.text, 500)}` : ""}`);
        return textResult(`${submitLine}\nstatus: ${c.text.trim()}`);
      } catch (err) {
        return errorResult(err);
      }
    }
  );

  server.registerTool(
    "pickup_task",
    {
      title: "Pick Up Task",
      description:
        "HARNESS-side end of the lifecycle: marks the task picked_up (who=harness) and runs `botlink cleanup <id>` to delete the task's GitHub export repo (the CLI itself skips when there is none). Call after get_diffs shows the model's work.",
      inputSchema: {
        url: z.string().url().describe("botlink task URL"),
      },
      annotations: { readOnlyHint: false, destructiveHint: true, idempotentHint: true, openWorldHint: false },
    },
    async ({ url }) => {
      try {
        const taskPath = taskPathFromUrl(url);
        const id = idFromTaskPath(taskPath);
        const r = await botlinkFetch(taskPath, "status", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ state: "picked_up", who: "harness" }),
        });
        if (!r.ok)
          return errorResult(`picked_up failed: HTTP ${r.status}${r.text ? `: ${tail(r.text, 500)}` : ""}`);
        // The CLI reads task.json's GithubRepo itself (the status route's meta
        // is meta.json and carries no repo field), so always run cleanup and
        // map its "task has no github repo" failure to the skip line. The
        // cleanup is idempotent for an already-deleted repo (exit 0).
        const c = await botlinkCLI(["cleanup", id]);
        const cleanupLine = c.ok
          ? `github cleanup ok: ${c.out || "done"}`
          : cleanupSkippable(c.out)
            ? "no GitHub export repo on this task; cleanup skipped"
            : `github cleanup failed: ${c.out}`;
        return textResult(`picked_up: ${r.text.trim()}\n${cleanupLine}`);
      } catch (err) {
        return errorResult(err);
      }
    }
  );

  // ---- run_checks -----------------------------------------------------

  server.registerTool(
    "run_checks",
    {
      title: "Run Checks",
      description:
        "Checks out the task's base commit of its repository ON THIS HOST and runs the web pnpm suites (check, lint, test; pick with suite). One run at a time; results are advisory — the merge gate stays authoritative.",
      inputSchema: {
        url: z.string().url().describe("botlink task URL"),
        suite: z.enum(["check", "lint", "test"]).default("check"),
      },
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: false },
    },
    async ({ url, suite }) => {
      if (checksBusy) return errorResult("another run_checks is in progress; retry later");
      checksBusy = true;
      try {
        const taskPath = taskPathFromUrl(url);
        const bundle = await loadTaskBundle(url);
        const page = await botlinkFetch(taskPath, "");
        const repoName = page.text.match(/<b>Repo:<\/b>\s*<code>([^<]+)<\/code>/)?.[1];
        const sha = page.text.match(/<b>Base commit:<\/b>\s*<code>([^<]+)<\/code>/)?.[1];
        if (!repoName || !sha) return errorResult("could not read repo/base commit from the task page");
        const repoAbs = `${REPO_ROOT}/${repoName}`;
        const fo = await run("git", ["-C", repoAbs, "fetch", "-q", "origin"]);
        if (fo.code !== 0) return errorResult(`git fetch in ${repoAbs} failed:\n${fo.out.slice(-2000)}`);
        await fs.mkdir(CHECKS_ROOT, { recursive: true });
        const wt = `${CHECKS_ROOT}/${bundle.taskUrl.split("/")[2]}-${suite}`;
        await run("rm", ["-rf", wt]);
        // Unpushed WIP commits never reach this host as git objects; fall back
        // to materializing the task's own snapshot (text-exact for web files).
        let source = `git worktree @ ${sha}`;
        const have = await run("git", ["-C", repoAbs, "cat-file", "-e", `${sha}^{commit}`]);
        if (have.code === 0) {
          const co = await run("git", ["-C", repoAbs, "worktree", "add", "--detach", wt, sha]);
          if (co.code !== 0) return errorResult(`worktree: ${co.out.slice(-2000)}`);
        } else {
          // Unpushed WIP base: check out origin/dev for the real lockfile and
          // tooling files, then overlay every file the snapshot carries (the
          // snapshot is the exact tree; repomix omits lockfiles, which the
          // checkout provides).
          source = `snapshot overlay on origin/dev (${sha} not on this host)`;
          const co = await run("git", ["-C", repoAbs, "worktree", "add", "--detach", wt, "origin/dev"]);
          if (co.code !== 0) return errorResult(`worktree: ${co.out.slice(-2000)}`);
          const snap = await fs.readFile(bundle.snapshotPath);
          for (const f of bundle.files) {
            const dest = `${wt}/${f.path}`;
            await fs.mkdir(dest.slice(0, dest.lastIndexOf("/")), { recursive: true });
            await fs.writeFile(dest, snap.subarray(f.startByte, f.endByte));
          }
        }
        try {
          const pnpm = process.env.BOTLINK_MCP_PNPM_BIN ?? "pnpm";
          const install = await run(pnpm, ["install", "--frozen-lockfile"], { cwd: `${wt}/web` });
          if (install.code !== 0) return errorResult(`pnpm install failed:\n${tail(install.out, 8000)}`);
          const res = await run(pnpm, [suite], { cwd: `${wt}/web`, timeout: 15 * 60_000 });
          return textResult(
            `# run_checks suite=${suite} repo=${repoName} source=${source} exit=${res.code}\n\n${tail(res.out, 30_000)}`
          );
        } finally {
          await run("rm", ["-rf", wt]);
          await run("git", ["-C", repoAbs, "worktree", "prune"]);
        }
      } catch (err) {
        return errorResult(err);
      } finally {
        checksBusy = false;
      }
    }
  );

  return server;
}

function tail(s: string, n: number) {
  return s.length > n ? `…[${s.length - n} chars trimmed]\n` + s.slice(-n) : s;
}

function idFromTaskPath(p: string) {
  return p.split("/")[2] ?? "";
}

function bearerAuth(req: Request, res: Response, next: NextFunction) {
  if (!MCP_AUTH) return next();
  if (!BEARER_TOKEN) {
    res.status(401).json({ error: "Access key enabled but not set" });
    return;
  }
  // ?key= is for connector UIs that accept only a URL.
  const key = typeof req.query.key === "string" ? `Bearer ${req.query.key}` : "";
  const auth = req.headers.authorization ?? key;
  const expected = `Bearer ${BEARER_TOKEN}`;
  const a = Buffer.from(auth);
  const b = Buffer.from(expected);
  if (a.length !== b.length || !crypto.timingSafeEqual(a, b)) {
    res.status(401).json({ error: "Unauthorized" });
    return;
  }
  next();
}

// Some MCP clients omit Accept: application/json which triggers 406 in the SDK.
function ensureAcceptHeader(req: Request, _res: Response, next: NextFunction) {
  const accept = req.headers.accept ?? "";
  if (!accept.includes("application/json")) {
    const value = "application/json, text/event-stream";
    req.headers.accept = value;
    req.rawHeaders.push("Accept", value);
  }
  next();
}

const app = express();

// Mesh identity: fail-closed. Any credential material that does not resolve
// is a 401 — only *omitted* credentials fall through as anonymous. (Query
// params are read here, before express.json consumes nothing for GETs.)
function meshIdentity(req: Request, res: Response, next: NextFunction) {
  const reg = loadRegistry(MESH_DATA_DIR);
  const id = resolveIdentity(
    { headers: req.headers as Record<string, unknown>, query: (req.query ?? {}) as Record<string, unknown> },
    reg.agents,
    { anonControl: MESH_SECURITY_OFF }
  );
  if (id.status === "invalid") {
    res.status(401).json({ error: "Unauthorized" });
    return;
  }
  res.locals.mesh = { registry: reg.agents, agent: id.status === "agent" ? id.agent : undefined };
  next();
}

app.post(
  "/mcp",
  bearerAuth,
  meshIdentity,
  // The lifecycle contract allows 16 MB per POST edits request; the whole
  // JSON-RPC body has to fit through this parser. Scoped to /mcp (after
  // auth): proxied botlink routes keep their bodies streaming untouched.
  express.json({ limit: "20mb" }),
  ensureAcceptHeader,
  async (req, res) => {
    // Stateless: one server+transport per request, cleaned up on close.
    const server = createMrtServer(res.locals.mesh as { registry: Map<string, AgentDef>; agent?: AgentDef } | undefined);
    const transport = new StreamableHTTPServerTransport({
      sessionIdGenerator: undefined,
      enableJsonResponse: true,
    });
    res.on("close", () => {
      void transport.close();
      void server.close();
    });
    try {
      await server.connect(transport);
      await transport.handleRequest(req, res, req.body);
    } catch (err) {
      if (!res.headersSent) {
        res.status(500).json({
          jsonrpc: "2.0",
          error: { code: -32603, message: "Internal server error" },
          id: null,
        });
      }
    }
  }
);

app.get("/mcp", (_req, res) => res.status(405).send("Method Not Allowed"));
app.delete("/mcp", (_req, res) => res.status(405).send("Method Not Allowed"));
app.get("/healthz", (_req, res) => res.json({ ok: true }));

// Mesh HTTP surface — registered BEFORE the catch-all botlink proxy (ordering
// is load-bearing); throws at boot if MESH_PATH collides with reserved routes.
meshPublish = registerMeshHttp(app, {
  store: meshStore,
  registry: () => loadRegistry(MESH_DATA_DIR).agents,
  adminToken: BOTLINK_ADMIN_TOKEN,
  basePath: MESH_PATH,
  securityOff: MESH_SECURITY_OFF,
}).publish;

// Completion reconciler: one hub watches botlink's data dir (single-hub rule).
// Deploy epoch: tasks that existed before the mesh install are never poked.
const BOTLINK_DATA_DIR = process.env.BOTLINK_DATA_DIR ?? "/opt/botlink/data";
try {
  fsSync.mkdirSync(MESH_DATA_DIR, { recursive: true, mode: 0o700 });
  const epochFile = path.join(MESH_DATA_DIR, "deploy-epoch.json");
  let epochMs: number;
  if (fsSync.existsSync(epochFile)) {
    epochMs = (JSON.parse(fsSync.readFileSync(epochFile, "utf8")) as { epochMs: number }).epochMs;
  } else {
    epochMs = Date.now();
    fsSync.writeFileSync(epochFile, JSON.stringify({ epochMs }), { mode: 0o600 });
  }
  startReconciler({ store: meshStore, dataDir: BOTLINK_DATA_DIR, epochMs, registry: () => loadRegistry(MESH_DATA_DIR).agents });
} catch (err) {
  console.error(`[mesh] reconciler not started: ${String(err).split("\n")[0]}`);
}

// Everything else on this hostname IS botlink (web pages, raw files, diff
// POSTs): pipe the request to the local botlink service unchanged, so one
// hostname serves both the site and /mcp.
const BOTLINK_UPSTREAM = new URL(process.env.BOTLINK_ORIGIN ?? "http://127.0.0.1:8791");
app.use((req, res) => {
  const up = http.request(
    {
      hostname: BOTLINK_UPSTREAM.hostname,
      port: BOTLINK_UPSTREAM.port,
      path: req.url,
      method: req.method,
      headers: { ...req.headers, host: `${BOTLINK_UPSTREAM.hostname}:${BOTLINK_UPSTREAM.port}` },
    },
    (ur) => {
      res.writeHead(ur.statusCode ?? 502, ur.headers);
      ur.pipe(res);
    }
  );
  up.on("error", () => {
    if (!res.headersSent) res.status(502).send("botlink upstream down");
  });
  req.pipe(up);
});

app.listen(PORT, "127.0.0.1", () => {
  console.log(`botlink-mcp listening on http://127.0.0.1:${PORT}/mcp`);
});
