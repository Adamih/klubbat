// A small site to test the Worker on: a few documents, votes and decisions.
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import type { AgendaItemPage, CasePage, Decision, Options, VoteRow } from "../src/types.ts";
import app from "../src/worker/index.ts";
import { asD1 } from "./d1.ts";

const SCHEMA = readFileSync(`${import.meta.dirname}/../schema.sql`, "utf8");

const OPTIONS: Options = {
  authorities: [
    { id: 1, slug: "uppsala-kommun", name: "Uppsala kommun", parties: ["M", "S"] },
    { id: 2, slug: "stockholms-stad", name: "Stockholms stad", parties: ["SD"] },
  ],
  bodies: [
    { id: 1, name: "Kommunfullmäktige", authority: "Uppsala kommun" },
    { id: 2, name: "Kommunstyrelsen", authority: "Stockholms stad" },
  ],
  topics: [
    { id: 1, slug: "skola", label: "Skola" },
    { id: 2, slug: "trafik", label: "Trafik" },
  ],
  years: [2026, 2025],
};

export const DECISION: Decision = {
  number: 5,
  title: "Ny skola",
  dnr: "KSN-2025-1",
  text: "Kommunfullmäktige beslutar att bifalla förslaget.",
  outcome: "bifall",
  page: 3,
  agendaItemId: 7,
  document: { id: 101, title: "Protokoll" },
  meeting: { id: 1, date: "2025-01-27", authority: "Uppsala kommun" },
  case: { authority: "uppsala-kommun", dnr: "KSN-2025-1", title: "Ny skola" },
  tags: [{ slug: "skola", label: "Skola", confidence: 0.75 }],
  votes: [{ id: 9, documentId: 101, yes: 40, no: 41 }],
};

export const AGENDA_ITEM: AgendaItemPage = {
  title: "Ny skola",
  number: 5,
  numberEnd: null,
  dnr: "KSN-2025-1",
  meeting: { id: 1, title: "Möte", date: "2025-01-27", body: "Kommunfullmäktige", authority: "uppsala-kommun" },
  decisions: [DECISION],
  votes: [],
  documents: [{ id: 101, title: "Protokoll", type: "protokoll", sourceUrl: "https://example.se/a.pdf" }],
};

export const CASE: CasePage = {
  dnr: "KS 2018/1049",
  title: "Ny skola",
  kind: "motion",
  authority: "Stockholms stad",
  documents: [],
  decisions: [DECISION],
  votes: [],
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
  readonly env = { DB: asD1(this.db) };

  constructor() {
    this.db.exec(SCHEMA);
    this.run("INSERT INTO meta VALUES ('options', ?)", JSON.stringify(OPTIONS));
  }

  run(sql: string, ...values: (string | number)[]) {
    this.db.prepare(sql).run(...values);
  }

  /** Add a document; its id is 100 more than its version id. */
  addDocument(version: number, text: string, doc: Doc = {}) {
    const { title = `Dokument ${version}`, type = "protokoll", authority = 1, date = "2025-01-27" } = doc;
    this.run("INSERT INTO fts(rowid, title, text) VALUES (?, ?, ?)", version, title, text);
    const url = doc.url ?? "https://example.se/a.pdf";
    this.run("INSERT INTO doc VALUES (?, ?, ?, ?, ?, ?, ?)", version, version + 100, title, type, url, "ett möte", doc.votes ? 1 : 0);
    this.run("INSERT INTO doc_meeting VALUES (?, ?, ?, ?, ?)", version, version, authority, authority, date);
    if (doc.topic) this.run("INSERT INTO doc_topic VALUES (?, ?)", version, doc.topic);
    (doc.pages ?? []).forEach((page, i) => this.run("INSERT INTO page VALUES (?, ?, ?)", version, i + 1, page));
  }

  /** The row links to /dokument/<id>/#vote-<id>. */
  addVote(id: number, vote: { type?: string; date?: string; authority?: string; parties?: string } = {}) {
    const { type = "bifall", date = "2025-01-27", authority = "uppsala-kommun", parties = "M,S" } = vote;
    const shown: VoteRow = {
      id,
      number: null,
      subject: `rad ${id}`,
      type,
      tally: "40–41",
      proposition: "",
      document: { id, title: "Protokoll" },
      meeting: null,
      strip: [{ stance: "ja", parties: [{ code: "M", count: 10 }] }],
    };
    const sql = "INSERT INTO vote_row VALUES (?, ?, 1, ?, ?, ?, ?, 10, ?)";
    this.run(sql, id, date, id, type, `,${authority},`, `,${parties},`, JSON.stringify(shown));
  }

  /** The row links to /arende/<id>/. */
  addDecision(id: number, decision: { type?: string; date?: string; authority?: string } = {}) {
    const { type = "bifall", date = "2025-01-27", authority = "uppsala-kommun" } = decision;
    const shown: Decision = { ...DECISION, outcome: type, agendaItemId: id };
    this.run("INSERT INTO decision_row VALUES (?, ?, 1, ?, ?, ?, ?)", id, date, id, type, `,${authority},`, JSON.stringify(shown));
  }

  addDetail(path: string, data: AgendaItemPage | CasePage) {
    this.run("INSERT INTO detail VALUES (?, ?)", path, JSON.stringify(data));
  }

  async fetch(path: string, method = "GET"): Promise<Response> {
    // localhost: no cache, which does not exist in Node.
    return app.request(`http://localhost${path}`, { method }, this.env);
  }

  async get(path: string, params: Record<string, string | number> = {}): Promise<string> {
    const query = new URLSearchParams(Object.entries(params).map(([name, value]) => [name, String(value)]));
    const response = await this.fetch(`${path}?${query}`);
    if (response.status !== 200) throw new Error(`${path}?${query}: ${response.status}`);
    return response.text();
  }
}
