// Search over the D1 index. A port of search/service.py and search_view().

import type { Env, Lookup } from "./index.ts";
import { MAX_ENDING_CHARS, type Vocabulary, wordForms } from "./forms.ts";
import { escapeHtml, fillSlot, queryWithout, selectOption, setInput } from "./html.ts";
import { Bindings, date, integer, text } from "./params.ts";
import { buildMatchQuery } from "./query.ts";

const PAGE_SIZE = 20;
const MARK_START = "\u27e6"; // ⟦
const MARK_END = "\u27e7"; // ⟧
const NEEDLE_CHARS = 80;
const MIN_FRAGMENT_CHARS = 40;
// Python's \s, which differs from JavaScript's.
const WS = "[\\s\\x1c-\\x1f\\x85]";
const HEADING = new RegExp(`(?<![^\\n])${WS}*#{1,6}${WS}+`, "g");
const SPACES = new RegExp(`${WS}+`, "g");

interface Hit {
  version_id: number;
  id: number;
  title: string;
  type_label: string;
  source_url: string;
  meeting_text: string;
  rank: number;
  total: number;
}

function vocabulary(db: D1Database): Vocabulary {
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
function matchedSql(match: string, params: URLSearchParams, lookup: Lookup): [string, Bindings] {
  const bind = new Bindings();
  const where = [`fts MATCH ${bind.add(match)}`];
  const type = text(params, "typ");
  if (type) where.push(`d.doc_type = ${bind.add(type)}`);
  if (text(params, "rostning") === "1") where.push("d.has_votes = 1");
  const topic = lookup.topics[text(params, "amne") ?? ""];
  if (topic !== undefined) {
    where.push(`EXISTS (SELECT 1 FROM doc_topic t WHERE t.version_id = f.rowid AND t.topic_id = ${bind.add(topic)})`);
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

async function findHits(db: D1Database, match: string, params: URLSearchParams, lookup: Lookup, page: number) {
  const [matched, bind] = matchedSql(match, params, lookup);
  const run = async (number: number) => {
    const sql = `${matched}, hits AS (
      SELECT version_id, rank, COUNT(*) OVER () AS total FROM matched
      ORDER BY rank, version_id LIMIT ${PAGE_SIZE} OFFSET ${(number - 1) * PAGE_SIZE}
    )
    SELECT h.*, d.id, d.title, d.type_label, d.source_url, d.meeting_text
    FROM hits h JOIN doc d ON d.version_id = h.version_id ORDER BY h.rank, h.version_id`;
    return (await db.prepare(sql).bind(...bind.values).all<Hit>()).results;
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
async function findSnippets(db: D1Database, match: string, hits: Hit[]): Promise<Map<number, string>> {
  const sql = `SELECT rowid AS id, snippet(fts, 1, '${MARK_START}', '${MARK_END}', ' … ', 24) AS snippet
    FROM fts WHERE fts MATCH ?1 AND rowid IN (${hits.map((hit) => hit.version_id).join(",")})`;
  const { results } = await db.prepare(sql).bind(match).all<{ id: number; snippet: string }>();
  return new Map(results.map((row) => [row.id, row.snippet]));
}

/** Strip markdown decorations (the index holds markdown), then mark hits. */
export function highlight(snippet: string): string {
  const cleaned = snippet.replace(HEADING, "").replace(/[*`]+/g, "");
  return escapeHtml(cleaned).replaceAll(MARK_START, "<mark>").replaceAll(MARK_END, "</mark>");
}

/** The parts of a snippet that are long enough to locate, longest first. */
export function needles(snippet: string): string[] {
  return snippet
    .replaceAll(MARK_START, "")
    .replaceAll(MARK_END, "")
    .split(" … ")
    .map((part) => [...part.replace(/[*`#]+/g, " ").replace(SPACES, " ").trim()])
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

function renderHit(hit: Hit, snippet: string, page: number | undefined): string {
  return `
        <li class="result">
            <a class="doc-link" href="/dokument/${hit.id}/">${escapeHtml(hit.title)}</a>
            <div class="meta">${escapeHtml(hit.type_label)} · ${escapeHtml(hit.meeting_text)}${page ? ` · s. ${page}` : ""}</div>
            <p class="snippet">${highlight(snippet)}</p>
            <div class="links">
                <a href="${escapeHtml(hit.source_url)}">Originalkälla</a>
                <a href="/dokument/version/${hit.version_id}/fil/">Bevarad PDF</a>
            </div>
        </li>`;
}

async function renderResults(env: Env, query: string, params: URLSearchParams, lookup: Lookup): Promise<string> {
  const notice = (message: string) => `<div id="results"><p class="notice">${message}</p></div>`;
  if (!query) {
    return notice("Ange sökord för att söka i protokoll, motioner och bilagor. Använd filter för att begränsa.");
  }
  const match = await buildMatchQuery(query, (words) => wordForms(words, vocabulary(env.DB)));
  if (!match) return notice("Sökfrågan innehöll inga sökbara ord.");

  const wanted = Math.min(Math.max(1, integer(params, "sida") ?? 1), 1_000_000);
  const { hits, page, total } = await findHits(env.DB, match, params, lookup, wanted);
  if (!hits.length) return notice(`Inga träffar för ”${escapeHtml(query)}”.`);
  const snippets = await findSnippets(env.DB, match, hits);
  const pages = await findPages(env.DB, snippets);

  const pageCount = Math.ceil(total / PAGE_SIZE);
  const base = queryWithout(params, "sida", "mote");
  const link = (number: number, label: string) => `<a href="?${base}&sida=${number}">${label}</a>`;
  return `<div id="results">
    <p class="result-meta">${total} träff(i)ar i dokument — sida ${page} av ${pageCount}</p>
    <ol class="results">${hits
      .map((hit) => renderHit(hit, snippets.get(hit.version_id) ?? "", pages.get(hit.version_id)))
      .join("")}
    </ol>
    <div class="pagination">
        ${page > 1 ? link(page - 1, "Föregående") : ""}
        ${page < pageCount ? link(page + 1, "Nästa") : ""}
    </div>
</div>`;
}

export async function searchPage(env: Env, shell: string, params: URLSearchParams, lookup: Lookup): Promise<string> {
  const query = text(params, "q") ?? "";
  let page = fillSlot(shell, "results", await renderResults(env, query, params, lookup));
  page = setInput(page, "q", query);
  page = setInput(page, "fran", date(params, "fran"));
  page = setInput(page, "till", date(params, "till"));
  page = selectOption(page, "typ", text(params, "typ"));
  page = selectOption(page, "amne", text(params, "amne"));
  for (const name of ["myndighet", "organ"]) page = selectOption(page, name, integer(params, name)?.toString() ?? null);
  if (text(params, "rostning") === "1") page = page.replace('name="rostning" value="1" >', 'name="rostning" value="1" checked>');
  return page;
}
