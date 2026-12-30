// A small site to test the Worker on: a few documents, votes and decisions.
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import worker, { type Env } from "../src/index.ts";
import { asD1 } from "./d1.ts";

const SCHEMA = readFileSync(`${import.meta.dirname}/../schema.sql`, "utf8");

// The same form fields and slots as Django's templates. tests/test_publish.py
// checks that the real ones have them.
const select = (name: string, ...values: string[]) =>
  `<select name="${name}"><option value="">Alla</option>${values.map((v) => `<option value="${v}">${v}</option>`).join("")}</select>`;
const LIST_SLOTS = "<!--slot:total--> <ul><!--slot:rows--></ul><!--slot:pagination-->";
const LIST_FILTERS = select("kommun", "uppsala-kommun", "stockholms-stad") + select("typ", "bifall", "avslag") + select("ar", "2026", "2025");
const ASSETS: Record<string, string> = {
  "search.txt":
    `<input type="search" name="q" value="">${select("typ", "motion", "protokoll")}${select("myndighet", "1", "2")}${select("organ", "1", "2")}` +
    `<input type="date" name="fran" value=""><input type="date" name="till" value="">${select("amne", "skola", "trafik")}` +
    `<input type="checkbox" name="rostning" value="1"><!--slot:results-->`,
  "decisions.txt": LIST_FILTERS + LIST_SLOTS,
  "votes.txt": `${LIST_FILTERS}${select("parti", "S", "M")}<!--slot:records-->${LIST_SLOTS}`,
  "votes-uppsala-kommun.txt": `${LIST_FILTERS}${select("parti", "S")}<!--slot:records-->${LIST_SLOTS}`,
  "lookup.json": JSON.stringify({ authorities: ["uppsala-kommun", "stockholms-stad"], topics: { skola: 1, trafik: 2 } }),
};

export interface Doc {
  title?: string;
  type?: string;
  authority?: number;
  date?: string;
  votes?: boolean;
  topic?: number;
  url?: string;
  pages?: string[];
}

export class Site {
  readonly db = new DatabaseSync(":memory:");
  readonly env = {
    DB: asD1(this.db),
    ASSETS: {
      fetch: async (url: URL) => {
        const asset = ASSETS[url.pathname.replace("/_shell/", "")];
        return new Response(asset, { status: asset === undefined ? 404 : 200 });
      },
    },
  } as unknown as Env;

  constructor() {
    this.db.exec(SCHEMA);
  }

  /** Add a document; its id is 100 more than its version id. */
  addDocument(version: number, text: string, doc: Doc = {}) {
    const { title = `Dokument ${version}`, type = "protokoll", authority = 1, date = "2025-01-27" } = doc;
    const run = (sql: string, ...values: (string | number)[]) => this.db.prepare(sql).run(...values);
    run("INSERT INTO fts(rowid, title, text) VALUES (?, ?, ?)", version, title, text);
    const url = doc.url ?? "https://example.se/a.pdf";
    run("INSERT INTO doc VALUES (?, ?, ?, ?, ?, ?, ?, ?)", version, version + 100, title, type, type, url, "ett möte", doc.votes ? 1 : 0);
    run("INSERT INTO doc_meeting VALUES (?, ?, ?, ?, ?)", version, version, authority, authority, date);
    if (doc.topic) run("INSERT INTO doc_topic VALUES (?, ?)", version, doc.topic);
    (doc.pages ?? []).forEach((page, i) => run("INSERT INTO page VALUES (?, ?, ?)", version, i + 1, page));
  }

  addVote(id: number, vote: { type?: string; date?: string; authority?: string; parties?: string } = {}) {
    const { type = "bifall", date = "2025-01-27", authority = "uppsala-kommun", parties = "M,S" } = vote;
    this.db
      .prepare("INSERT INTO vote_row VALUES (?, ?, 1, ?, ?, ?, ?, 10, ?)")
      .run(id, date, id, type, `,${authority},`, `,${parties},`, `<li>rad ${id}</li>`);
  }

  addDecision(id: number, decision: { type?: string; date?: string; authority?: string } = {}) {
    const { type = "bifall", date = "2025-01-27", authority = "uppsala-kommun" } = decision;
    this.db
      .prepare("INSERT INTO decision_row VALUES (?, ?, 1, ?, ?, ?, ?)")
      .run(id, date, id, type, `,${authority},`, `<li>rad ${id}</li>`);
  }

  async fetch(path: string, method = "GET"): Promise<Response> {
    const context = { waitUntil() {} } as unknown as ExecutionContext;
    // Cloudflare's cache does not exist in Node.
    Object.assign(globalThis, { caches: { default: { match: async () => undefined, put: async () => {} } } });
    const request = new Request(new URL(path, "https://klubbat.test"), { method });
    return worker.fetch(request as Parameters<typeof worker.fetch>[0], this.env, context);
  }

  async get(path: string, params: Record<string, string | number> = {}): Promise<string> {
    const query = new URLSearchParams(Object.entries(params).map(([name, value]) => [name, String(value)]));
    const response = await this.fetch(`${path}?${query}`);
    if (response.status !== 200) throw new Error(`${path}?${query}: ${response.status}`);
    return response.text();
  }
}
