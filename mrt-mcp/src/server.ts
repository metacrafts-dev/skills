// mrt-mcp — read-only MCP server exposing botlink tasks to external AI models
// (Gemini/Neon, Spark, ...) over Streamable HTTP. Four tools: get_task,
// search_snapshot, read_snapshot_file, read_raw_chunk. Every response is a
// plain text block capped well under client limits; the task URL (with its
// token) is the per-task capability, the same one the botlink web page honors.
import crypto from "node:crypto";
import fs from "node:fs/promises";
import express, { type Request, type Response, type NextFunction } from "express";
import { z } from "zod";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/streamableHttp.js";
import {
  loadTaskBundle,
  readByteRange,
  readSnapshotFileSlice,
  searchSnapshot,
} from "./repomix-index.js";

const PORT = Number(process.env.MRT_PORT ?? 8792);
const BEARER_TOKEN = process.env.MRT_BEARER_TOKEN ?? "";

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
  const server = new McpServer({ name: "mrt-mcp", version: "0.1.0" });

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

  return server;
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

app.listen(PORT, "127.0.0.1", () => {
  console.log(`mrt-mcp listening on http://127.0.0.1:${PORT}/mcp`);
});
