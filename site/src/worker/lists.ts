// The vote and decision lists: filter and page the rows.

import { type Chosen, decisionsPage, type Paging, votesPage } from "../templates/lists.ts";
import type { Decision, Options, VoteRow } from "../types.ts";
import { Bindings, integer, text } from "./params.ts";

/** Links to the other pages of what params asks for. */
export function pageLinks(params: URLSearchParams): Paging["href"] {
  return (page) => {
    const other = new URLSearchParams(params);
    other.delete("sida");
    other.append("sida", String(page));
    return `?${other}`;
  };
}

interface List {
  table: "vote_row" | "decision_row";
  perPage: number;
}

async function listPage<Row>(db: D1Database, params: URLSearchParams, options: Options, { table, perPage }: List) {
  const bind = new Bindings();
  const where: string[] = [];
  const contains = (column: string, value: string) => where.push(`instr(${column}, ${bind.add(`,${value},`)}) > 0`);
  // An unknown municipality counts as none.
  const slug = text(params, "kommun");
  const authority = options.authorities.some((a) => a.slug === slug) ? slug : null;
  if (authority) contains("authorities", authority);
  const type = text(params, "typ");
  if (type) where.push(`type = ${bind.add(type)}`);
  const year = integer(params, "ar");
  if (year) where.push(`substr(date, 1, 4) = ${bind.add(String(year).padStart(4, "0"))}`);
  const party = table === "vote_row" ? (text(params, "parti")?.toUpperCase() ?? null) : null;
  if (party) contains("parties", party);

  const filter = where.length ? `WHERE ${where.join(" AND ")}` : "";
  const records = table === "vote_row" ? "COALESCE(SUM(records), 0)" : "0";
  const counts = await db
    .prepare(`SELECT COUNT(*) AS total, ${records} AS records FROM ${table} ${filter}`)
    .bind(...bind.values)
    .first<{ total: number; records: number }>();
  const pageCount = Math.max(1, Math.ceil(counts!.total / perPage));
  const page = Math.min(Math.max(1, integer(params, "sida") ?? 1), pageCount);
  const { results } = await db
    .prepare(
      `SELECT data FROM ${table} ${filter}
       ORDER BY date DESC, version_id, sequence, id LIMIT ${perPage} OFFSET ${(page - 1) * perPage}`,
    )
    .bind(...bind.values)
    .all<{ data: string }>();

  const chosen: Chosen = { kommun: authority, typ: type, ar: year ? String(year) : null, parti: party };
  const paging: Paging = { page, pageCount, href: pageLinks(params) };
  return { chosen, result: { ...counts!, paging, rows: results.map((row) => JSON.parse(row.data) as Row) } };
}

export async function voteList(db: D1Database, params: URLSearchParams, options: Options) {
  const { chosen, result } = await listPage<VoteRow>(db, params, options, { table: "vote_row", perPage: 20 });
  return votesPage(options, chosen, result);
}

export async function decisionList(db: D1Database, params: URLSearchParams, options: Options) {
  const { chosen, result } = await listPage<Decision>(db, params, options, { table: "decision_row", perPage: 50 });
  return decisionsPage(options, chosen, result);
}
