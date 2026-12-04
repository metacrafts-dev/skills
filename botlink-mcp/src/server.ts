// botlink-mcp — MCP server exposing botlink tasks end to end: read tools
// (get_task, search_snapshot, read_snapshot_file, read_raw_chunk), lifecycle
// tools (create_task, list_tasks, post_diff, get_diffs, get_diff,
// harvest_prs, delete_task) and run_checks (pnpm suites at the task's base
// commit). This one process ALSO fronts botlink itself: paths other than
// /mcp and /healthz are proxied to the local botlink service, so
// botlink.<host> serves both the web API and /mcp from one hostname.
import crypto from "node:crypto";
import fs from "node:fs/promises";
import http from "node:http";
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

const PORT = Number(process.env.BOTLINK_MCP_PORT ?? 8792);
const BEARER_TOKEN = process.env.BOTLINK_MCP_BEARER_TOKEN ?? "";
const BOTLINK_BIN = process.env.BOTLINK_BIN ?? "/opt/botlink/botlink";
const BOTLINK_ADMIN_TOKEN = process.env.BOTLINK_ADMIN_TOKEN ?? "";
// Where the task's source repositories live ON THIS HOST (create_task and
// run_checks resolve <repo_root>/<repo-name> from the task metadata).
const REPO_ROOT = process.env.BOTLINK_MCP_REPO_ROOT ?? "/root/workspace/projects";
const CHECKS_ROOT = process.env.BOTLINK_MCP_CHECKS_DIR ?? "/opt/botlink-mcp/checks";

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

function createMrtServer(): McpServer {
  const server = new McpServer({ name: "botlink-mcp", version: "0.1.0" });

  server.registerTool(
    "get_task",
    {
      title: "Get Botlink Task",
      description:
        "Fetches a botlink task URL, returns prompt.md and an indexed manifest of files in snapshot.txt.",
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
        "Searches indexed files inside snapshot.txt for a substring or regex; returns matches with line numbers and context.",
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
        "Reads a specific file (or line range) from snapshot.txt using the repomix manifest index.",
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

  // ---- lifecycle tools ------------------------------------------------

  server.registerTool(
    "create_task",
    {
      title: "Create Botlink Task",
      description:
        "Creates a botlink task from a repository ON THIS HOST: snapshot via repomix at a pinned commit, secret-swept. Optionally also publishes the short-lived GitHub export repo (github: true). Returns the task id, the local link and (if github) the repo URL.",
      inputSchema: {
        title: z.string().min(1).describe("readable task title"),
        desc: z.string().default("").describe("readable description"),
        prompt: z.string().min(1).describe("full prompt text for the bot"),
        repo: z.string().min(1).describe("repository name under BOTLINK_MCP_REPO_ROOT or an absolute path on this host"),
        sha: z.string().default("origin/dev").describe("commit to snapshot (origin is fetched first)"),
        github: z.boolean().default(false).describe("also publish the short-lived export repo"),
      },
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
    },
    async ({ title, desc, prompt, repo, sha, github }) => {
      try {
        const abs = repo.startsWith("/") ? repo : `${REPO_ROOT}/${repo}`;
        const hasOrigin = await run("git", ["-C", abs, "remote", "get-url", "origin"]);
        if (hasOrigin.code === 0) {
          const fr = await run("git", ["-C", abs, "fetch", "-q", "origin"]);
          if (fr.code !== 0) return errorResult(`git fetch in ${abs} failed:\n${fr.out.slice(-2000)}`);
        }
        const tmp = `/tmp/mrt-prompt-${crypto.randomUUID()}`;
        await fs.writeFile(tmp, prompt, { mode: 0o600 });
        try {
          const args = ["create", "-title", title, "-desc", desc, "-prompt", tmp, "-repo", abs, "-sha", sha];
          if (github) args.push("-github");
          const { ok, out } = await botlinkCLI(args);
          if (!ok) return errorResult(out);
          return textResult(
            out
              .split("\n")
              .map((l) => l.replace("http://HOST:8791", "https://botlink.bitrails.dev"))
              .join("\n")
          );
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
      description: "Lists all tasks (id, created, title, description). Requires the botlink admin token.",
      inputSchema: { admin_token: z.string().min(1).describe("botlink admin token (BOTLINK_ADMIN_TOKEN)") },
      annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
    },
    async ({ admin_token }) => {
      const r = await botlinkFetch("/", "", { headers: { Authorization: `Bearer ${admin_token}` } });
      if (!r.ok) return errorResult(`botlink index: HTTP ${r.status}`);
      return textResult(r.text);
    }
  );

  server.registerTool(
    "post_diff",
    {
      title: "Post Diff",
      description: "Posts a git diff (the bot's work) to a botlink task. Same as the page's input box / POST API.",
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
        if (!r.ok) return errorResult(`post failed: HTTP ${r.status}`);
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
      description: "Pulls new pull-request diffs from a task's short-lived GitHub export repo into the task. Requires the botlink admin token on this host.",
      inputSchema: {
        url: z.string().url().describe("botlink task URL"),
        admin_token: z.string().min(1).describe("botlink admin token"),
      },
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: true },
    },
    async ({ url, admin_token }) => {
      const taskPath = taskPathFromUrl(url);
      if (admin_token !== BOTLINK_ADMIN_TOKEN) return errorResult("admin token mismatch");
      const r = await botlinkCLI(["harvest", idFromTaskPath(taskPath)]);
      return r.ok ? textResult(r.out) : errorResult(r.out);
    }
  );

  server.registerTool(
    "delete_task",
    {
      title: "Delete Task",
      description: "Deletes a botlink task (local + storage box) and, with github: true, its short-lived GitHub export repo first. Requires the botlink admin token.",
      inputSchema: {
        url: z.string().url().describe("botlink task URL"),
        admin_token: z.string().min(1).describe("botlink admin token"),
        github: z.boolean().default(true).describe("also delete the short-lived GitHub repo, if the task has one"),
      },
      annotations: { readOnlyHint: false, destructiveHint: true, idempotentHint: true, openWorldHint: false },
    },
    async ({ url, admin_token, github }) => {
      const taskPath = taskPathFromUrl(url);
      if (admin_token !== BOTLINK_ADMIN_TOKEN) return errorResult("admin token mismatch");
      const id = idFromTaskPath(taskPath);
      if (github) {
        const c = await botlinkCLI(["cleanup", id]);
        if (!c.ok) return errorResult(`cleanup: ${c.out}`);
      }
      const r = await botlinkCLI(["delete", id]);
      return r.ok ? textResult(r.out) : errorResult(r.out);
    }
  );

  // ---- run_checks -----------------------------------------------------

  let checksBusy = false;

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
  if (!BEARER_TOKEN) return next();
  const auth = req.headers.authorization ?? "";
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
app.use(express.json({ limit: "1mb" }));

app.post("/mcp", bearerAuth, ensureAcceptHeader, async (req, res) => {
  // Stateless: one server+transport per request, cleaned up on close.
  const server = createMrtServer();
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
});

app.get("/mcp", (_req, res) => res.status(405).send("Method Not Allowed"));
app.delete("/mcp", (_req, res) => res.status(405).send("Method Not Allowed"));
app.get("/healthz", (_req, res) => res.json({ ok: true }));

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
