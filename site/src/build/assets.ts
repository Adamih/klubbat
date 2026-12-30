// Writes the static part of the site to a folder.

import { mkdir, readdir, readFile, rm, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import type { Hono } from "hono";
import { type SSGPlugin, toSSG } from "hono/ssg";

const HEADERS = `/*
  X-Content-Type-Options: nosniff
  X-Frame-Options: DENY
  Referrer-Policy: same-origin
`;

/** Hono's own plugin leaves out pages that fail, without a word. */
const strict: SSGPlugin = {
  afterResponseHook(response) {
    if (response.status !== 200) throw new Error(`A page answered with status ${response.status}`);
    return response;
  },
};

export interface Assets {
  files: number;
  changed: number;
  removed: number;
  largest: number;
}

/** Write the app's pages and the files in staticDir to out, and remove any
 * others there: an old file would hide the Worker's page at the same address. */
export async function writeAssets(app: Hono, staticDir: string, out: string): Promise<Assets> {
  let changed = 0;
  const write = async (file: string, data: string | Uint8Array) => {
    const content = Buffer.from(data);
    const old = await readFile(file).catch(() => null);
    if (old?.equals(content)) return;
    await writeFile(file, content);
    changed++;
  };

  await mkdir(out, { recursive: true });
  const pages = await toSSG(app, { mkdir, writeFile: write }, { dir: out, plugins: [strict] });
  if (!pages.success) throw pages.error;

  const keep = new Set(pages.files.map((file) => path.resolve(file)));
  const add = async (name: string, data: string | Uint8Array) => {
    const file = path.resolve(out, name);
    await mkdir(path.dirname(file), { recursive: true });
    await write(file, data);
    keep.add(file);
  };
  await add("_headers", HEADERS);
  for (const name of await filesIn(staticDir)) await add(path.join("static", name), await readFile(path.join(staticDir, name)));

  let removed = 0;
  let largest = 0;
  for (const name of await filesIn(out)) {
    const file = path.resolve(out, name);
    if (keep.has(file)) largest = Math.max(largest, (await stat(file)).size);
    else if (name !== "build.txt") {
      // The publish command writes build.txt.
      await rm(file);
      removed++;
    }
  }
  return { files: keep.size, changed, removed, largest };
}

/** The files below a folder, as paths relative to it. */
export async function filesIn(folder: string): Promise<string[]> {
  const entries = await readdir(folder, { recursive: true, withFileTypes: true });
  return entries.filter((e) => e.isFile()).map((e) => path.relative(folder, path.join(e.parentPath, e.name)));
}
