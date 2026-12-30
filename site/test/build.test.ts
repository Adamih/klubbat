import assert from "node:assert/strict";
import { mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";
import { Hono } from "hono";
import { writeAssets } from "../src/build/assets.ts";
import { indexStatements, insertStatements, quote, SCHEMA, splitText, tableChanges } from "../src/build/d1.ts";
import { checkLimits } from "../src/build/limits.ts";
import type { Row } from "../src/data/rows.ts";

const temporary = () => mkdtempSync(path.join(tmpdir(), "klubbat-"));

// --- Pages -------------------------------------------------------------------

test("only changed files are written, and old ones are removed", async () => {
  const [out, files] = [temporary(), temporary()];
  writeFileSync(path.join(files, "app.css"), "a{}");
  const app = (text: string) => new Hono().get("/a/", (c) => c.html(text)).get("/b/", (c) => c.html("b"));
  assert.deepEqual(await writeAssets(app("1"), files, out), { files: 4, changed: 4, removed: 0, largest: 92 });
  assert.equal((await writeAssets(app("1"), files, out)).changed, 0);
  writeFileSync(path.join(out, "build.txt"), "x");
  writeFileSync(path.join(out, "old.html"), "x");
  const { changed, removed } = await writeAssets(app("2"), files, out);
  assert.deepEqual([changed, removed], [1, 1]);
  assert.equal(readFileSync(path.join(out, "a/index.html"), "utf8"), "2");
  assert.deepEqual(readdirSync(out).toSorted(), ["_headers", "a", "b", "build.txt", "static"]);
  for (const folder of [out, files]) rmSync(folder, { recursive: true });
});

test("a page that fails stops the build", async () => {
  const [out, files] = [temporary(), temporary()];
  const throws = new Hono().get("/a/", () => { throw new Error("trasig"); }).onError((error) => { throw error; });
  await assert.rejects(writeAssets(throws, files, out), /trasig/);
  const missing = new Hono().get("/a/", (c) => c.notFound());
  await assert.rejects(writeAssets(missing, files, out), /404/);
  for (const folder of [out, files]) rmSync(folder, { recursive: true });
});

// --- Database ----------------------------------------------------------------

test("text survives as SQL, also in pieces", () => {
  const text = "Det är 'så'; 👍\n".repeat(500);
  const parts = splitText(text, 1000);
  assert.equal(parts.join(""), text);
  for (const part of parts) assert.ok(Buffer.byteLength(quote(part)) <= 1002 && part.isWellFormed());
  assert.throws(() => quote("a\0b"), /NUL/);
});

test("rows that D1 would refuse stop the export", () => {
  assert.throws(() => [...insertStatements("detail", [["/arende/1/", "x".repeat(100_000)]])], /\/arende\/1\/ is too long/);
  assert.throws(() => [...indexStatements([[1, "titel", "x".repeat(2_000_000)]])], /version 1 is too large/);
  const many = Array.from({ length: 50 }, (_, i): Row => [i, 1, "x".repeat(10_000)]);
  for (const statement of insertStatements("page", many)) assert.ok(Buffer.byteLength(statement) < 100_000);
});

test("an update gives the same database as a full upload", () => {
  const long = "Spårvägen 'är' lång. ".repeat(10_000);
  const before = {
    page: [[1, 1, "a"], [1, 2, "b"], [2, 1, "c"], [4, 1, "d"]] as Row[],
    fts: [[1, "ett", "skola"], [2, "två", long]] as Row[],
    detail: [["/arende/1/", "{}"], ["/arende/2/", "{}"]] as Row[],
  };
  const after: typeof before = {
    page: [[1, 1, "a"], [2, 1, "ny"], [2, 2, "sida"], [3, 1, "e"], [4, 1, "d"]],
    fts: [[2, "två", `${long}slut`], [3, "tre", "park"]],
    detail: [["/arende/1/", '{"a":1}'], ["/arende/3/", "{}"]],
  };
  const keys = { page: "version_id", fts: "rowid", detail: "path" };
  const names = ["page", "fts", "detail"] as const;
  const hashes: Record<string, Record<string, string>> = {};
  const load = (db: DatabaseSync, content: typeof before, from: typeof hashes = {}) => {
    let written = 0;
    for (const name of names) {
      const changes = tableChanges({ name, key: keys[name] }, content[name], from[name] ?? {});
      for (const statement of changes.statements) db.exec(statement);
      hashes[name] = changes.hashes;
      written += changes.written;
    }
    return written;
  };
  const dump = (db: DatabaseSync) => [
    ...["page", "detail", "chunk"].map((name) => db.prepare(`SELECT * FROM ${name} ORDER BY 1, 2`).all()),
    db.prepare("SELECT rowid, * FROM fts ORDER BY rowid").all(),
    db.prepare("SELECT * FROM vocab ORDER BY term").all(),
  ];
  const [updated, full] = [new DatabaseSync(":memory:"), new DatabaseSync(":memory:")];
  for (const db of [updated, full]) db.exec(SCHEMA);
  load(updated, before);
  assert.ok(load(updated, after, { ...hashes }) > 0);
  assert.equal(load(updated, after, { ...hashes }), 0);
  load(full, after);
  assert.deepEqual(dump(updated), dump(full));
  assert.throws(() => tableChanges({ name: "page", key: "version_id" }, [[1, 1], [2, 1], [1, 2]], {}), /not sorted/);
});

// --- Limits ------------------------------------------------------------------

test("an upload that does not fit is refused", () => {
  const assets = { files: 3000, largest: 1000 };
  const info = { database_size: 300_000_000, rows_written_24h: 50_000 };
  const check = (rows: number, bytes: number, replaces: boolean) => checkLimits(assets, { rows, bytes }, info, replaces);
  assert.deepEqual(check(1000, 1000, false), { problems: [], warnings: [] });
  assert.match(check(62_000, 187_000_000, true).problems.join(), /^database rows written within 24 hours: 112,000 of 100,000$/);
  assert.match(check(1000, 187_000_000, false).problems.join(), /^bytes in the database/);
  assert.match(check(40_000, 1000, false).warnings.join(), /rows/);
  // Nothing to write: what was written before does not matter.
  assert.deepEqual(checkLimits(assets, { rows: 0, bytes: 0 }, { ...info, rows_written_24h: 100_000 }, false).problems, []);
  assert.equal(checkLimits({ files: 20_000, largest: 30_000_000 }, { rows: 0, bytes: 0 }, info, false).problems.length, 2);
});

// --- Structure ---------------------------------------------------------------

test("what the Worker runs does not depend on the build", () => {
  const src = path.join(import.meta.dirname, "../src");
  const files = ["format.ts", "types.ts"];
  for (const folder of ["worker", "templates"]) files.push(...readdirSync(path.join(src, folder)).map((name) => `${folder}/${name}`));
  for (const file of files) {
    assert.doesNotMatch(readFileSync(path.join(src, file), "utf8"), /from "(node:|\.\.\/(data|build)\/|\.\/(data|build)\/)/, file);
  }
});
