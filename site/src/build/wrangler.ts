// Sends the built site to Cloudflare with Wrangler, or to Wrangler's local copy
// of Cloudflare.
//
// What each database holds is remembered in a file in data/: a hash per row. The
// database stores the matching revision, so a lost or outdated file is noticed
// and answered with a full upload.

import { spawnSync } from "node:child_process";
import { existsSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import path from "node:path";
import { schemaVersion, type State } from "./d1.ts";

export const SITE_DIR = path.resolve(import.meta.dirname, "../..");
export const DATA_DIR = path.resolve(process.env.KLUBBAT_DATA_DIR ?? path.join(SITE_DIR, "../data"));
const DATABASE = "klubbat";

/** A problem to show without a stack trace. */
export class Problem extends Error {}

export interface Database {
  flag: "--remote" | "--local";
  stateFile: string;
}
export const REMOTE: Database = { flag: "--remote", stateFile: path.join(DATA_DIR, "publish-state.json") };
export const LOCAL: Database = { flag: "--local", stateFile: path.join(DATA_DIR, "preview-state.json") };

function run(args: string[], output: "pipe" | "inherit") {
  const command = path.join(SITE_DIR, "node_modules/.bin/wrangler");
  if (!existsSync(command)) throw new Problem("Wrangler is not installed. Run: npm install");
  const stdio = ["ignore", output, output] as const;
  return spawnSync(command, args, { cwd: SITE_DIR, stdio: [...stdio], encoding: "utf8", maxBuffer: 1e9 });
}

/** Run Wrangler and return what it printed. */
function wrangler(...args: string[]): string {
  const result = run(args, "pipe");
  if (result.status !== 0) {
    const output = `${result.stdout ?? ""}${result.stderr ?? ""}${result.error ?? ""}`.trim();
    throw new Problem(`wrangler ${args.slice(0, 3).join(" ")} failed:\n${output.slice(-2000)}`);
  }
  return result.stdout;
}

/** Run the site on this computer until it is stopped. */
export function serve(port: string): void {
  run(["dev", "--port", port], "inherit");
}

export function checkLogin(): void {
  try {
    wrangler("whoami");
  } catch {
    throw new Problem("Not logged in to Cloudflare. Run: npx wrangler login");
  }
}

function query(database: Database, sql: string): Record<string, unknown>[] {
  const output = wrangler("d1", "execute", DATABASE, database.flag, "--json", "--command", sql);
  return JSON.parse(output.slice(output.indexOf("[")))[0].results;
}

/** The revision the database holds, or null when nothing has been put there. */
function revision(database: Database): unknown {
  if (!query(database, "SELECT name FROM sqlite_master WHERE name = 'meta'").length) return null;
  return query(database, "SELECT value FROM meta WHERE key = 'revision'")[0]?.value ?? null;
}

/** What the database holds, or null when that is unknown and all of it has to be
 * uploaded. */
export function knownState(database: Database): State | null {
  if (!existsSync(database.stateFile)) return null;
  const state: State | null = JSON.parse(readFileSync(database.stateFile, "utf8")).database;
  return state?.schema === schemaVersion && state.revision === revision(database) ? state : null;
}

/** Run the SQL file, and remember the state it leads to. D1 undoes all of the
 * file if any statement fails. */
export function updateDatabase(database: Database, file: string, state: State): void {
  wrangler("d1", "execute", DATABASE, database.flag, "--yes", "--file", file);
  const temporary = `${database.stateFile}.tmp`;
  writeFileSync(temporary, JSON.stringify({ database: state }));
  renameSync(temporary, database.stateFile);
}

export function databaseInfo(): { database_size: number; rows_written_24h: number } {
  return JSON.parse(wrangler("d1", "info", DATABASE, "--json"));
}

/** Upload the Worker and its files (Wrangler skips unchanged ones). Returns the
 * site's address. */
export function deploy(): string {
  const output = wrangler("deploy");
  const address = /https:\/\/\S+/.exec(output.slice(output.indexOf("Deployed")));
  if (!address) throw new Problem(`No address in Wrangler's output:\n${output.slice(-1000)}`);
  return address[0];
}

/** Cloudflare rolls a new version out over a minute or so. Wait until the site
 * has answered with this build several times in a row. */
export async function waitUntilLive(site: string, build: string, seconds = 180): Promise<void> {
  const deadline = Date.now() + seconds * 1000;
  for (let inARow = 0; inARow < 5; ) {
    if (Date.now() > deadline) throw new Problem(`${site} does not show the new version after ${seconds} s`);
    const answer = await fetch(`${site}/build.txt`, { signal: AbortSignal.timeout(15_000) })
      .then((response) => response.text())
      .catch(() => "");
    inARow = answer.trim() === build ? inARow + 1 : 0;
    await new Promise((resolve) => setTimeout(resolve, 2000));
  }
}
