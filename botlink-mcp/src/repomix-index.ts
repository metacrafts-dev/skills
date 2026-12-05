// mrt-mcp — task bundle loader and repomix-plain indexer.
// Tasks come from botlink's LOCAL HTTP API (127.0.0.1), so the given public
// URL is only used for its /t/<id>/<token> path: no outbound fetch to
// user-supplied hosts (no SSRF surface), and botlink's own token check and
// cross-box syncDown do the authorization and data movement for us.
import crypto from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import os from "node:os";

export interface FileEntry {
  path: string;
  startByte: number;
  endByte: number;
  bytes: number;
  lines: number;
}

export interface TaskBundle {
  taskUrl: string; // canonical botlink URL (path incl. token)
  cacheDir: string;
  promptPath: string;
  snapshotPath: string;
  promptBytes: number;
  snapshotBytes: number;
  files: FileEntry[];
  fileMap: Map<string, FileEntry>;
  cachedAt: number;
}

const DELIMITER = "================";
// The end-of-codebase trailer repomix appends after the last file: a line of
// 64 '=' framing "End of Codebase" (snapTrailer in botlink/snapshot.go).
const TRAILER = "=".repeat(64);
const TRAILER_NAME = "End of Codebase";
const KNOWN_SECTIONS = new Set([
  "File Summary",
  "Directory Structure",
  "Files",
  "Git Logs",
  "End of Codebase",
  "User Provided Header",
  "Instruction",
]);

const BOTLINK_ORIGIN = process.env.BOTLINK_ORIGIN ?? "http://127.0.0.1:8791";
const CACHE_ROOT =
  process.env.MRT_CACHE_DIR ?? path.join(os.tmpdir(), "mrt-mcp-cache");
const CACHE_TTL_MS = Number(process.env.MRT_CACHE_TTL_MS ?? 30 * 60_000);
const MAX_DOWNLOAD_BYTES = Number(
  process.env.MRT_MAX_BYTES ?? 50 * 1024 * 1024
);

const memoryIndex = new Map<string, TaskBundle>();
const inflightLoads = new Map<string, Promise<TaskBundle>>();

// Accept a botlink task URL from any of our hostnames and reduce it to the
// /t/<id>/<token>/ path we can call on the local botlink instance.
export function taskPathFromUrl(rawUrl: string): string {
  const parsed = new URL(rawUrl.trim());
  const m = parsed.pathname.match(/^(\/t\/[0-9a-z][0-9a-z-]*\/[0-9a-f]{32})(\/.*)?$/i);
  if (!m) {
    throw new Error(
      "Not a botlink task URL: expected https://<host>/t/<task-id>/<32-hex-token>/ (a /panel/t/ link has no token: copy the Model link shown on that panel page)"
    );
  }
  return m[1] + "/";
}

async function fetchToFile(url: string, destPath: string): Promise<Buffer> {
  const res = await fetch(url, { redirect: "follow" });
  if (!res.ok) {
    throw new Error(`botlink fetch failed: HTTP ${res.status}`);
  }
  const arrayBuf = await res.arrayBuffer();
  const buf = Buffer.from(arrayBuf);
  if (buf.byteLength > MAX_DOWNLOAD_BYTES) {
    throw new Error(`Task file exceeds limit (${MAX_DOWNLOAD_BYTES} bytes).`);
  }
  await fs.writeFile(destPath, buf);
  return buf;
}

/**
 * Indexes repomix plain-style snapshots by scanning raw byte offsets:
 *   ================
 *   File: src/example.ts
 *   ================
 * A 64-'=' "End of Codebase" trailer after the last file ends it (mirrors
 * botlink/snapshot.go), so the last file does not swallow the trailer.
 */
export function indexRepomixPlainBuffer(buf: Buffer): FileEntry[] {
  const lineStarts: number[] = [];
  const lineEnds: number[] = [];
  const lineNexts: number[] = [];

  let pos = 0;
  while (pos < buf.length) {
    const nl = buf.indexOf(0x0a, pos);
    const next = nl === -1 ? buf.length : nl + 1;
    let end = nl === -1 ? buf.length : nl;
    if (end > pos && buf[end - 1] === 0x0d) {
      end -= 1; // strip \r
    }
    lineStarts.push(pos);
    lineEnds.push(end);
    lineNexts.push(next);
    pos = next;
  }

  const lineText = (idx: number) =>
    buf.subarray(lineStarts[idx], lineEnds[idx]).toString("utf8");

  const isTrailerLine = (idx: number) =>
    lineEnds[idx] - lineStarts[idx] === TRAILER.length &&
    lineText(idx) === TRAILER;

  const entries: FileEntry[] = [];
  let currentPath: string | null = null;
  let currentStartByte = 0;
  let currentStartLine = 0;

  const closeCurrent = (endByte: number, endLineIdx: number) => {
    if (currentPath === null) return;
    const clampedEnd = Math.max(currentStartByte, endByte);
    entries.push({
      path: currentPath,
      startByte: currentStartByte,
      endByte: clampedEnd,
      bytes: clampedEnd - currentStartByte,
      lines: Math.max(0, endLineIdx - currentStartLine),
    });
    currentPath = null;
  };

  for (let i = 0; i < lineStarts.length; i++) {
    // the 64-'=' "End of Codebase" trailer ends the last file
    if (
      i + 2 < lineStarts.length &&
      isTrailerLine(i) &&
      lineText(i + 1) === TRAILER_NAME &&
      isTrailerLine(i + 2)
    ) {
      closeCurrent(lineStarts[i], i);
      i += 2;
      continue;
    }
    if (
      i + 2 < lineStarts.length &&
      lineEnds[i] - lineStarts[i] === DELIMITER.length &&
      lineText(i) === DELIMITER &&
      lineEnds[i + 2] - lineStarts[i + 2] === DELIMITER.length &&
      lineText(i + 2) === DELIMITER
    ) {
      const header = lineText(i + 1);
      if (header.startsWith("File: ")) {
        closeCurrent(lineStarts[i], i);
        currentPath = header.slice(6).trim();
        currentStartByte = lineNexts[i + 2];
        currentStartLine = i + 3;
        i += 2;
      } else if (KNOWN_SECTIONS.has(header)) {
        closeCurrent(lineStarts[i], i);
        i += 2;
      }
    }
  }

  closeCurrent(buf.length, lineStarts.length);
  return entries;
}

export async function loadTaskBundle(
  rawUrl: string,
  forceRefresh = false
): Promise<TaskBundle> {
  const taskPath = taskPathFromUrl(rawUrl);
  const existing = memoryIndex.get(taskPath);
  if (!forceRefresh && existing && Date.now() - existing.cachedAt < CACHE_TTL_MS) {
    return existing;
  }

  const pending = inflightLoads.get(taskPath);
  if (pending && !forceRefresh) {
    return pending;
  }

  const work = (async (): Promise<TaskBundle> => {
    const key = crypto
      .createHash("sha256")
      .update(taskPath)
      .digest("hex")
      .slice(0, 24);
    const cacheDir = path.join(CACHE_ROOT, key);
    await fs.mkdir(cacheDir, { recursive: true });

    const base = BOTLINK_ORIGIN + taskPath;
    const [promptBuf, snapshotBuf] = await Promise.all([
      fetchToFile(base + "prompt", path.join(cacheDir, "prompt.md")),
      fetchToFile(base + "snapshot", path.join(cacheDir, "snapshot.txt")),
    ]);

    const files = indexRepomixPlainBuffer(snapshotBuf);
    const bundle: TaskBundle = {
      taskUrl: taskPath,
      cacheDir,
      promptPath: path.join(cacheDir, "prompt.md"),
      snapshotPath: path.join(cacheDir, "snapshot.txt"),
      promptBytes: promptBuf.byteLength,
      snapshotBytes: snapshotBuf.byteLength,
      files,
      fileMap: new Map(files.map((f) => [f.path, f])),
      cachedAt: Date.now(),
    };
    memoryIndex.set(taskPath, bundle);
    return bundle;
  })();

  inflightLoads.set(taskPath, work);
  try {
    return await work;
  } finally {
    inflightLoads.delete(taskPath);
  }
}

export async function readByteRange(
  filePath: string,
  startByte: number,
  length: number
): Promise<Buffer> {
  if (length <= 0) return Buffer.alloc(0);
  const handle = await fs.open(filePath, "r");
  try {
    const buf = Buffer.allocUnsafe(length);
    const { bytesRead } = await handle.read(buf, 0, length, startByte);
    return buf.subarray(0, bytesRead);
  } finally {
    await handle.close();
  }
}

export async function readSnapshotFileSlice(
  bundle: TaskBundle,
  filePath: string,
  startLine = 1,
  endLine?: number,
  maxChars = 40_000
): Promise<{
  path: string;
  totalLines: number;
  startLine: number;
  endLine: number;
  hasMore: boolean;
  nextStartLine: number | null;
  text: string;
}> {
  const entry = bundle.fileMap.get(filePath);
  if (!entry) {
    throw new Error(
      `File not found in snapshot: "${filePath}". Use get_task or search_snapshot to inspect available paths.`
    );
  }

  const raw = (
    await readByteRange(bundle.snapshotPath, entry.startByte, entry.bytes)
  ).toString("utf8");
  const lines = raw.split(/\r?\n/);
  const totalLines = lines.length;

  const from = Math.max(1, startLine);
  const requestedEnd = endLine ? Math.min(totalLines, endLine) : totalLines;

  const out: string[] = [];
  let charCount = 0;
  let lastIncluded = from - 1;

  for (let ln = from; ln <= requestedEnd; ln++) {
    const formatted = `${ln} | ${lines[ln - 1]}`;
    if (out.length > 0 && charCount + formatted.length + 1 > maxChars) {
      break;
    }
    out.push(formatted);
    charCount += formatted.length + 1;
    lastIncluded = ln;
  }

  const hasMore = lastIncluded < totalLines;
  return {
    path: filePath,
    totalLines,
    startLine: from,
    endLine: lastIncluded,
    hasMore,
    nextStartLine: hasMore ? lastIncluded + 1 : null,
    text: out.join("\n"),
  };
}

export async function searchSnapshot(
  bundle: TaskBundle,
  options: {
    pattern: string;
    isRegex?: boolean;
    caseSensitive?: boolean;
    pathPrefix?: string;
    maxResults?: number;
    contextLines?: number;
    maxOutputChars?: number;
  }
): Promise<{
  matches: Array<{ path: string; line: number; snippet: string }>;
  truncated: boolean;
  searchedFiles: number;
}> {
  const {
    pattern,
    isRegex = false,
    caseSensitive = false,
    pathPrefix,
    maxResults = 30,
    contextLines = 1,
    maxOutputChars = 45_000,
  } = options;

  if (pattern.length === 0 || pattern.length > 256) {
    throw new Error("Pattern must be between 1 and 256 characters.");
  }

  let regex: RegExp | null = null;
  if (isRegex) {
    regex = new RegExp(pattern, caseSensitive ? "" : "i");
  }
  const needle = caseSensitive ? pattern : pattern.toLowerCase();

  const matches: Array<{ path: string; line: number; snippet: string }> = [];
  let outputChars = 0;
  let truncated = false;
  let searchedFiles = 0;

  const snapshotBuf = await fs.readFile(bundle.snapshotPath);

  for (const entry of bundle.files) {
    if (pathPrefix && !entry.path.startsWith(pathPrefix)) continue;
    searchedFiles++;

    const text = snapshotBuf.subarray(entry.startByte, entry.endByte).toString("utf8");
    const lines = text.split(/\r?\n/);

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      const hit = regex
        ? regex.test(line)
        : (caseSensitive ? line : line.toLowerCase()).includes(needle);
      if (!hit) continue;

      const ctxStart = Math.max(0, i - contextLines);
      const ctxEnd = Math.min(lines.length - 1, i + contextLines);
      const snippet = lines
        .slice(ctxStart, ctxEnd + 1)
        .map((l, offset) => {
          const ln = ctxStart + offset + 1;
          const marker = ln === i + 1 ? ">" : " ";
          return `${marker}${ln} | ${l.slice(0, 300)}`;
        })
        .join("\n");

      if (
        matches.length >= maxResults ||
        outputChars + snippet.length + entry.path.length + 32 > maxOutputChars
      ) {
        truncated = true;
        return { matches, truncated, searchedFiles };
      }

      matches.push({ path: entry.path, line: i + 1, snippet });
      outputChars += snippet.length + entry.path.length + 32;
    }
  }

  return { matches, truncated, searchedFiles };
}
