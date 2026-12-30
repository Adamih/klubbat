// The commands behind "npm run build", "dev", "publish" and "check".

import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { parseArgs } from "node:util";
import { Site } from "../data/site.ts";
import { openTables } from "../data/tables.ts";
import { staticSite } from "./app.ts";
import { type Assets, filesIn, writeAssets } from "./assets.ts";
import { check } from "./check.ts";
import { type Export, exportDatabase, type State } from "./d1.ts";
import { checkLimits } from "./limits.ts";
import { deadLinks } from "./links.ts";
import * as wrangler from "./wrangler.ts";

const PUBLIC = path.join(wrangler.SITE_DIR, "build/public");
const SQL = path.join(wrangler.SITE_DIR, "build/database.sql");

/** Ingestion must not change the database halfway through a build. */
function refuseDuringIngestion(): void {
  const lock = path.join(wrangler.DATA_DIR, "ingestion.lock");
  const pid = existsSync(lock) && Number(readFileSync(lock, "utf8"));
  if (!pid) return;
  try {
    process.kill(pid, 0);
  } catch {
    return; // left behind by a process that is gone
  }
  throw new wrangler.Problem("Ingestion is running. Try again when it is done.");
}

async function buildSite(published: State | null): Promise<{ assets: Assets; database: Export }> {
  refuseDuringIngestion();
  const file = path.join(wrangler.DATA_DIR, "db.sqlite3");
  if (!existsSync(file)) throw new wrangler.Problem(`There is no database at ${file}`);
  const site = new Site(openTables(file));
  mkdirSync(PUBLIC, { recursive: true });
  const assets = await writeAssets(staticSite(site), path.join(wrangler.SITE_DIR, "static"), PUBLIC);
  const database = exportDatabase(site, SQL, published);
  for (const link of await deadLinks(site, PUBLIC)) console.warn(`Link that leads nowhere: ${link}`);
  console.log(`Pages and files: ${assets.files} (${assets.changed} changed, ${assets.removed} removed)`);
  console.log(`Database rows: ${database.rows} to write`);
  return { assets, database };
}

/** Build the site and update the local copy of the database. */
async function build(): Promise<void> {
  const known = wrangler.knownState(wrangler.LOCAL);
  const { database } = await buildSite(known);
  if (database.state.revision !== known?.revision) wrangler.updateDatabase(wrangler.LOCAL, SQL, database.state);
}

/** Write a fingerprint of the files among them, to recognise this build by. */
async function stamp(): Promise<string> {
  const digest = createHash("sha256");
  for (const name of (await filesIn(PUBLIC)).sort()) {
    if (name !== "build.txt") digest.update(`${name}\0`).update(readFileSync(path.join(PUBLIC, name)));
  }
  const id = digest.digest("hex").slice(0, 20);
  writeFileSync(path.join(PUBLIC, "build.txt"), id);
  return id;
}

async function publish(dryRun: boolean): Promise<void> {
  wrangler.checkLogin();
  const published = wrangler.knownState(wrangler.REMOTE);
  if (!published) console.log("The database on Cloudflare is not the one last published from here: uploading all of it.");
  const { assets, database } = await buildSite(published);
  const { problems, warnings } = checkLimits(assets, database, wrangler.databaseInfo(), !published);
  for (const line of warnings) console.warn(`Close to a limit: ${line}`);
  if (problems.length) {
    throw new wrangler.Problem(`Not published, Cloudflare's free plan would not fit it:\n${problems.join("\n")}`);
  }
  if (dryRun) return console.log("Dry run: nothing was uploaded.");

  // Search results link to pages, so those go first.
  console.log("Uploading pages ...");
  const id = await stamp();
  const site = wrangler.deploy();
  if (database.state.revision !== published?.revision) {
    console.log("Updating the database ...");
    wrangler.updateDatabase(wrangler.REMOTE, SQL, database.state);
  }
  console.log("Waiting for Cloudflare to switch to the new version ...");
  await wrangler.waitUntilLive(site, id);
  console.log(`Published: ${site}`);
}

const USAGE = `Usage: npm run <command>
  build                       Build the site and its local database
  dev [-- --port 8787]        Build the site and run it on this computer
      [-- --no-build]         Run it as it was last built
  publish [-- --dry-run]      Send what has changed to Cloudflare
  check [-- URL --sample 300] Compare a running site with the last build`;

const { positionals, values } = parseArgs({
  allowPositionals: true,
  options: {
    port: { type: "string", default: "8787" },
    "no-build": { type: "boolean", default: false },
    "dry-run": { type: "boolean", default: false },
    sample: { type: "string", default: "300" },
  },
});
const [command, address = `http://localhost:${values.port}`] = positionals;
try {
  if (command === "build") await build();
  else if (command === "publish") await publish(values["dry-run"]);
  else if (command === "check") await check(address, PUBLIC, Number(values.sample));
  else if (command === "dev") {
    if (!values["no-build"]) await build();
    wrangler.serve(values.port);
  } else {
    console.error(USAGE);
    process.exitCode = 2;
  }
} catch (error) {
  if (!(error instanceof wrangler.Problem)) throw error;
  console.error(error.message);
  process.exitCode = 1;
}
