// Search over the D1 index.

import { html, raw } from "hono/html";
import { plainText } from "../format.ts";
import { type Chosen, type Hit, type SearchResult, searchPage } from "../templates/lists.ts";
import type { Options } from "../types.ts";
import { MAX_ENDING_CHARS, type Vocabulary, wordForms } from "./forms.ts";
import { pageLinks } from "./lists.ts";
import { Bindings, date, integer, text } from "./params.ts";
import { buildMatchQuery } from "./query.ts";

const PAGE_SIZE = 20;
const MARK_START = "\u27e6"; // ⟦
const MARK_END = "\u27e7"; // ⟧
const NEEDLE_CHARS = 80;
const MIN_FRAGMENT_CHARS = 40;
const HEADING = /(?<![^\n])\s*#{1,6}\s+/g;

type FoundHit = Omit<Hit, "snippet" | "page"> & { versionId: number; total: number };

export function vocabulary(db: D1Database): Vocabulary {
  return {
    async existing(terms) {
      const sql = "SELECT term FROM vocab WHERE term IN (SELECT value FROM json_each(?1))";
      const { results } = await db.prepare(sql).bind(JSON.stringify(terms)).all<{ term: string }>();
      return new Set(results.map((row) => row.term));
    },
    async startingWith(prefixes) {
      // Stemming only strips endings, so a range scan finds all forms.
      const scan = db.prepare("SELECT term FROM vocab WHERE term >= ?1 AND term < ?2 AND length(term) <= length(?1) + ?3");
      const scans = await db.batch<{ term: string }>(prefixes.map((p) => scan.bind(p, p + "\u{10ffff}", MAX_ENDING_CHARS)));
      return scans.map(({ results }) => results.map((row) => row.term));
    },
  };
}

/** The matching documents, best first, as a CTE called matched. */
function matchedSql(match: string, params: URLSearchParams, options: Options): [string, Bindings] {
  const bind = new Bindings();
  const where = [`fts MATCH ${bind.add(match)}`];
  const type = text(params, "typ");
  if (type) where.push(`d.type = ${bind.add(type)}`);
  if (text(params, "rostning") === "1") where.push("d.has_votes = 1");
  const topic = options.topics.find((t) => t.slug === text(params, "amne"));
  if (topic) {
    where.push(`EXISTS (SELECT 1 FROM doc_topic t WHERE t.version_id = f.rowid AND t.topic_id = ${bind.add(topic.id)})`);
  }
  const meeting: string[] = [];
  const authority = integer(params, "myndighet");
  if (authority !== null) meeting.push(`m.authority_id = ${bind.add(authority)}`);
  const body = integer(params, "organ");
  if (body !== null) meeting.push(`m.body_id = ${bind.add(body)}`);
  const from = date(params, "fran");
  if (from) meeting.push(`m.date >= ${bind.add(from)}`);
  const to = date(params, "till");
  if (to) meeting.push(`m.date <= ${bind.add(to)}`);
  if (meeting.length) {
    where.push(`EXISTS (SELECT 1 FROM doc_meeting m WHERE m.version_id = f.rowid AND ${meeting.join(" AND ")})`);
  }
  const sql = `WITH matched AS MATERIALIZED (
    SELECT f.rowid AS version_id, bm25(fts, 5.0, 1.0) AS rank
    FROM fts f JOIN doc d ON d.version_id = f.rowid
    WHERE ${where.join(" AND ")}
  )`;
  return [sql, bind];
}

async function findHits(db: D1Database, match: string, params: URLSearchParams, options: Options, page: number) {
  const [matched, bind] = matchedSql(match, params, options);
  const run = async (number: number) => {
    const sql = `${matched}, hits AS (
      SELECT version_id, rank, COUNT(*) OVER () AS total FROM matched
      ORDER BY rank, version_id LIMIT ${PAGE_SIZE} OFFSET ${(number - 1) * PAGE_SIZE}
    )
    SELECT h.version_id AS versionId, h.total, d.id, d.title, d.type, d.source_url AS sourceUrl, d.meetings
    FROM hits h JOIN doc d ON d.version_id = h.version_id ORDER BY h.rank, h.version_id`;
    return (await db.prepare(sql).bind(...bind.values).all<FoundHit>()).results;
  };
  let hits = await run(page);
  if (!hits.length && page > 1) {
    // Past the end: show the last page instead.
    const count = await db.prepare(`${matched} SELECT COUNT(*) AS n FROM matched`).bind(...bind.values).first<number>("n");
    if (count) {
      page = Math.ceil(count / PAGE_SIZE);
      hits = await run(page);
    }
  }
  return { hits, page, total: hits[0]?.total ?? 0 };
}

/** Snippets are slow to build for long documents, so only for the hits shown. */
async function findSnippets(db: D1Database, match: string, hits: FoundHit[]): Promise<Map<number, string>> {
  const sql = `SELECT rowid AS id, snippet(fts, 1, '${MARK_START}', '${MARK_END}', ' … ', 24) AS snippet
    FROM fts WHERE fts MATCH ?1 AND rowid IN (${hits.map((hit) => hit.versionId).join(",")})`;
  const { results } = await db.prepare(sql).bind(match).all<{ id: number; snippet: string }>();
  return new Map(results.map((row) => [row.id, row.snippet]));
}

/** Strip markdown decorations (the index holds markdown), then mark hits. */
export function highlight(snippet: string) {
  const escaped = String(html`${snippet.replace(HEADING, "").replace(/[*`]+/g, "")}`);
  return raw(escaped.replaceAll(MARK_START, "<mark>").replaceAll(MARK_END, "</mark>"));
}

/** The parts of a snippet that are long enough to locate, longest first. */
export function needles(snippet: string): string[] {
  return snippet
    .replaceAll(MARK_START, "")
    .replaceAll(MARK_END, "")
    .split(" … ")
    .map((part) => [...plainText(part)])
    .filter((chars) => chars.length >= MIN_FRAGMENT_CHARS)
    .sort((a, b) => b.length - a.length)
    .map((chars) => chars.slice(0, NEEDLE_CHARS).join(""));
}

/** Best-effort page for each hit: the first page containing its snippet's text. */
async function findPages(db: D1Database, snippets: Map<number, string>): Promise<Map<number, number>> {
  const pages = new Map<number, number>();
  let open = [...snippets].map(([id, snippet]) => ({ id, needles: needles(snippet) }));
  for (let round = 0; ; round++) {
    // A shorter fragment is only tried when the longer ones were not found.
    open = open.filter((item) => !pages.has(item.id) && item.needles.length > round);
    if (!open.length) return pages;
    const sql = `SELECT j.value ->> 0 AS id, (
        SELECT p.number FROM page p
        WHERE p.version_id = j.value ->> 0 AND instr(p.text, j.value ->> 1) > 0
        ORDER BY p.number LIMIT 1
      ) AS number FROM json_each(?1) j`;
    const wanted = JSON.stringify(open.map((item) => [item.id, item.needles[round]]));
    const { results } = await db.prepare(sql).bind(wanted).all<{ id: number; number: number | null }>();
    for (const row of results) if (row.number !== null) pages.set(row.id, row.number);
  }
}

async function findResults(db: D1Database, params: URLSearchParams, options: Options): Promise<SearchResult> {
  const query = text(params, "q");
  if (!query) {
    return { notice: "Ange sökord för att söka i protokoll, motioner och bilagor. Använd filter för att begränsa." };
  }
  const match = await buildMatchQuery(query, (words) => wordForms(words, vocabulary(db)));
  if (!match) return { notice: "Sökfrågan innehöll inga sökbara ord." };

  const wanted = Math.min(Math.max(1, integer(params, "sida") ?? 1), 1_000_000);
  const { hits, page, total } = await findHits(db, match, params, options, wanted);
  if (!hits.length) return { notice: `Inga träffar för ”${query}”.` };
  const snippets = await findSnippets(db, match, hits);
  const pages = await findPages(db, snippets);
  return {
    hits: hits.map((hit) => ({
      ...hit,
      snippet: highlight(snippets.get(hit.versionId) ?? ""),
      page: pages.get(hit.versionId),
    })),
    total,
    paging: { page, pageCount: Math.ceil(total / PAGE_SIZE), href: pageLinks(params) },
  };
}

export async function search(db: D1Database, params: URLSearchParams, options: Options) {
  const chosen: Chosen = { q: text(params, "q"), fran: date(params, "fran"), till: date(params, "till") };
  for (const name of ["typ", "amne", "rostning"]) chosen[name] = text(params, name);
  for (const name of ["myndighet", "organ"]) chosen[name] = integer(params, name)?.toString() ?? null;
  return searchPage(options, chosen, await findResults(db, params, options));
}
