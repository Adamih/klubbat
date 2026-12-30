// The vote and decision lists: filter and page ready-made HTML rows.

import type { Env, Lookup } from "./index.ts";
import { fillSlot, queryWithout, selectOption } from "./html.ts";
import { Bindings, integer, text } from "./params.ts";

function pagination(params: URLSearchParams, page: number, pageCount: number): string {
  if (pageCount <= 1) return "";
  const base = queryWithout(params, "sida");
  const link = (number: number, rel: string, label: string) =>
    `<a href="?${base ? `${base}&amp;` : ""}sida=${number}" rel="${rel}">${label}</a>`;
  return `<nav class="pagination" aria-label="Sidor">
    ${page > 1 ? link(page - 1, "prev", "Föregående") : ""}
    <span>Sida ${page} av ${pageCount}</span>
    ${page < pageCount ? link(page + 1, "next", "Nästa") : ""}
</nav>`;
}

/** The municipality in ?kommun=, if there is one by that name. */
export function selectedAuthority(params: URLSearchParams, lookup: Lookup): string | null {
  const slug = text(params, "kommun");
  return slug && lookup.authorities.includes(slug) ? slug : null;
}

async function listPage(
  env: Env,
  shell: string,
  params: URLSearchParams,
  lookup: Lookup,
  list: { table: "vote_row" | "decision_row"; perPage: number; empty: string },
) {
  const bind = new Bindings();
  const where: string[] = [];
  const contains = (column: string, value: string) => where.push(`instr(${column}, ${bind.add(`,${value},`)}) > 0`);
  const authority = selectedAuthority(params, lookup);
  if (authority) contains("authorities", authority);
  const type = text(params, "typ");
  if (type) where.push(`type = ${bind.add(type)}`);
  const year = integer(params, "ar");
  if (year) where.push(`substr(date, 1, 4) = ${bind.add(String(year).padStart(4, "0"))}`);
  const party = list.table === "vote_row" ? (text(params, "parti")?.toUpperCase() ?? null) : null;
  if (party) contains("parties", party);

  const filter = where.length ? `WHERE ${where.join(" AND ")}` : "";
  const records = list.table === "vote_row" ? "COALESCE(SUM(records), 0)" : "0";
  const counts = await env.DB.prepare(`SELECT COUNT(*) AS total, ${records} AS records FROM ${list.table} ${filter}`)
    .bind(...bind.values)
    .first<{ total: number; records: number }>();
  const { total, records: recordCount } = counts!;
  const pageCount = Math.max(1, Math.ceil(total / list.perPage));
  const page = Math.min(Math.max(1, integer(params, "sida") ?? 1), pageCount);
  const { results } = await env.DB.prepare(
    `SELECT html FROM ${list.table} ${filter}
     ORDER BY date DESC, version_id, sequence, id LIMIT ${list.perPage} OFFSET ${(page - 1) * list.perPage}`,
  )
    .bind(...bind.values)
    .all<{ html: string }>();

  let html = fillSlot(shell, "rows", results.map((row) => row.html).join("\n") || `<li class="notice">${list.empty}</li>`);
  html = fillSlot(html, "pagination", pagination(params, page, pageCount));
  html = selectOption(html, "kommun", authority);
  html = selectOption(html, "typ", type);
  html = selectOption(html, "ar", year ? String(year) : null);
  html = selectOption(html, "parti", party);
  return { html, total, recordCount };
}

export async function votesPage(env: Env, shell: string, params: URLSearchParams, lookup: Lookup): Promise<string> {
  const list = { table: "vote_row", perPage: 20, empty: "Inga röstningar matchar filtret." } as const;
  const { html, total, recordCount } = await listPage(env, shell, params, lookup, list);
  const label = `${total} omröstning${total === 1 ? "" : "ar"}`;
  return fillSlot(fillSlot(html, "total", label), "records", String(recordCount));
}

export async function decisionsPage(env: Env, shell: string, params: URLSearchParams, lookup: Lookup): Promise<string> {
  const list = { table: "decision_row", perPage: 50, empty: "Inga beslut matchar filtret." } as const;
  const { html, total } = await listPage(env, shell, params, lookup, list);
  return fillSlot(html, "total", String(total));
}
