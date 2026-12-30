// Writes the SQL that brings the site's database (D1) up to date.
//
// Rows are compared with what was last published, by a hash per key, so that an
// update only sends what changed: D1's free plan allows 100,000 written rows a
// day, and a full upload takes about 62,000.

import { createHash } from "node:crypto";
import { closeSync, openSync, readFileSync, writeSync } from "node:fs";
import { type Row, type Table, TABLES, type Value } from "../data/rows.ts";
import type { Site } from "../data/site.ts";

// D1 accepts statements up to 100 KB and rows up to 2 MB.
const MAX_STATEMENT_BYTES = 90_000;
const MAX_ROW_BYTES = 1_950_000;

export const SCHEMA = readFileSync(`${import.meta.dirname}/../../schema.sql`, "utf8");

type Hashes = Record<string, string>;
/** What a database holds: a hash per table and key. */
export interface State {
  revision: string;
  schema: string;
  tables: Record<string, Hashes>;
}

const digest = (value: unknown) => createHash("sha256").update(JSON.stringify(value)).digest("hex").slice(0, 20);
export const schemaVersion = digest(SCHEMA);

export function quote(value: Value): string {
  if (value === null) return "NULL";
  if (typeof value === "number") return String(value);
  if (value.includes("\0")) throw new Error("NUL character in text cannot be written as an SQL literal");
  return `'${value.replaceAll("'", "''")}'`;
}

/** Split text into pieces of at most limit bytes when quoted as SQL. */
export function splitText(text: string, limit = MAX_STATEMENT_BYTES): string[] {
  if (Buffer.byteLength(quote(text)) - 2 <= limit) return [text];
  let middle = text.length >> 1;
  // Not between the two halves of one character.
  if (/[\uDC00-\uDFFF]/.test(text[middle])) middle++;
  return [...splitText(text.slice(0, middle), limit), ...splitText(text.slice(middle), limit)];
}

/** INSERTs of many rows each, within the statement limit. */
export function* insertStatements(table: string, rows: Iterable<Row>): Iterable<string> {
  const head = `INSERT INTO ${table} VALUES `;
  let values: string[] = [];
  let size = 0;
  for (const row of rows) {
    const value = `(${row.map(quote).join(",")})`;
    const length = Buffer.byteLength(value) + 1;
    if (length > MAX_STATEMENT_BYTES) {
      throw new Error(`${table} row ${row[0]} is too long for one D1 statement (${length} bytes)`);
    }
    if (values.length && size + length > MAX_STATEMENT_BYTES) {
      yield head + values.join(",");
      values = [];
      size = 0;
    }
    values.push(value);
    size += length;
  }
  if (values.length) yield head + values.join(",");
}

/** Fill the search index. Long documents travel in pieces but become one row,
 * so that ranking sees whole documents. */
export function* indexStatements(rows: Iterable<Row>): Iterable<string> {
  for (const [id, title, text] of rows as Iterable<[number, string, string]>) {
    const size = Buffer.byteLength(title) + Buffer.byteLength(text);
    if (size > MAX_ROW_BYTES) throw new Error(`version ${id} is too large for a D1 row (${size} bytes)`);
    const parts = splitText(text);
    if (parts.length === 1) {
      yield `INSERT INTO fts(rowid, title, text) VALUES (${id},${quote(title)},${quote(text)})`;
      continue;
    }
    for (const [seq, part] of parts.entries()) yield `INSERT INTO chunk VALUES (${id},${seq},${quote(part)})`;
    yield `INSERT INTO fts(rowid, title, text) SELECT ${id},${quote(title)},group_concat(text, '' ORDER BY seq) FROM chunk WHERE version_id = ${id}`;
    yield `DELETE FROM chunk WHERE version_id = ${id}`;
  }
}

/** The statements that bring one table up to date, its new hashes, and how many
 * rows are written. published holds the hashes of what is there now. */
export function tableChanges({ name, key }: Pick<Table, "name" | "key">, rows: Iterable<Row>, published: Hashes) {
  const hashes: Hashes = {};
  const deletes: (string | number)[] = [];
  const changed: Row[] = [];
  let group: Row[] = [];
  let numeric = true;
  const finish = () => {
    if (!group.length) return;
    const value = group[0][0];
    if (value in hashes) throw new Error(`${name} rows are not sorted by ${key}`);
    numeric = typeof value === "number";
    hashes[value] = digest(group);
    if (published[value] !== hashes[value]) {
      if (value in published) deletes.push(value);
      changed.push(...group);
    }
  };
  for (const row of rows) {
    if (group.length && group[0][0] !== row[0]) {
      finish();
      group = [];
    }
    group.push(row);
  }
  finish();
  for (const value of Object.keys(published)) if (!(value in hashes)) deletes.push(numeric ? Number(value) : value);

  function* statements() {
    for (let i = 0; i < deletes.length; i += 500) {
      yield `DELETE FROM ${name} WHERE ${key} IN (${deletes.slice(i, i + 500).map(quote).join(",")})`;
    }
    yield* name === "fts" ? indexStatements(changed) : insertStatements(name, changed);
  }
  return { statements: statements(), hashes, written: changed.length + deletes.length };
}

export interface Export {
  state: State;
  rows: number;
  bytes: number;
}

/** Write the SQL that updates D1 from the published state, or that builds it
 * from nothing. The new state is to be saved once the SQL has been run. */
export function exportDatabase(site: Site, file: string, published: State | null): Export {
  const out = openSync(file, "w");
  let bytes = 0;
  const write = (statement: string) => {
    bytes += writeSync(out, `${statement};\n`);
  };
  try {
    if (!published) {
      for (const statement of SCHEMA.replace(/^--.*\n/gm, "").split(";\n")) if (statement.trim()) write(statement.trim());
    }
    const tables: State["tables"] = {};
    let rows = 0;
    for (const table of TABLES) {
      const changes = tableChanges(table, table.rows(site), published?.tables[table.name] ?? {});
      for (const statement of changes.statements) write(statement);
      tables[table.name] = changes.hashes;
      rows += changes.written;
    }
    const options = JSON.stringify(site.options());
    const revision = digest([tables, options]);
    write(`INSERT OR REPLACE INTO meta VALUES ('options', ${quote(options)}), ('revision', ${quote(revision)})`);
    return { state: { revision, schema: schemaVersion, tables }, rows, bytes };
  } finally {
    closeSync(out);
  }
}
