// From the ingestion's database to finished pages and D1 rows.
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";
import { staticSite } from "../src/build/app.ts";
import { writeAssets } from "../src/build/assets.ts";
import { deadLinks } from "../src/build/links.ts";
import { type Row, TABLES } from "../src/data/rows.ts";
import { Site } from "../src/data/site.ts";
import { Tables } from "../src/data/tables.ts";
import { agendaItemPage, casePage } from "../src/templates/details.ts";

const SCHEMA = readFileSync(`${import.meta.dirname}/../../ingest/schema/001_initial.sql`, "utf8");

type Values = Record<string, string | number | null>;

/** Two municipalities, each with a council meeting and a protocol. */
class Fixture {
  readonly db = new DatabaseSync(":memory:");
  readonly uppsala;
  readonly stockholm;

  constructor() {
    this.db.exec(SCHEMA);
    this.uppsala = this.municipality("uppsala-kommun", "Uppsala kommun", "2025-01-27");
    this.stockholm = this.municipality("stockholms-stad", "Stockholms stad", "2026-03-09");
  }

  add(table: string, values: Values): number {
    const names = Object.keys(values);
    const sql = `INSERT INTO core_${table} (${names}) VALUES (${names.map(() => "?")})`;
    return Number(this.db.prepare(sql).run(...Object.values(values)).lastInsertRowid);
  }

  municipality(slug: string, name: string, date: string) {
    const authority = this.add("authority", { slug, name, kind: "municipality" });
    const body = this.add("body", { authority_id: authority, slug: "kf", name: "Kommunfullmäktige" });
    const meeting = this.meeting(body, date);
    return { authority, body, meeting, ...this.document("protokoll", `Protokoll ${name}`, meeting) };
  }

  meeting(body: number, date: string) {
    return this.add("meeting", { body_id: body, date, title: `Möte ${date}`, source_url: `https://example.se/${date}/` });
  }

  document(type: string, title: string, meeting: number, more: { item?: number; markdown?: string } = {}) {
    const url = `https://example.se/${encodeURIComponent(title)}.pdf`;
    const document = this.add("document", { title, doc_type: type, primary_source_url: url });
    const version = this.version(document, more.markdown ?? "Protokollets text");
    this.add("documentassociation", { document_id: document, meeting_id: meeting, agenda_item_id: more.item ?? null });
    return { document, version };
  }

  /** A new version, which becomes the current one. */
  version(document: number, markdown: string, more: Values = {}) {
    const values = { document_id: document, original_url: "https://example.se/a.pdf", retrieved_at: "2026-10-14 21:15:34.194115" };
    const version = this.add("documentversion", { ...values, processing_status: "processed", markdown, ...more });
    this.db.prepare("UPDATE core_document SET current_version_id = ? WHERE id = ?").run(version, document);
    return version;
  }

  item(meeting: number, number: number | null, title: string) {
    return this.add("agendaitem", { meeting_id: meeting, agenda_number: number, title });
  }

  #sequence = 0;
  decision(version: number, values: Values) {
    const defaults = { document_version_id: version, sequence: ++this.#sequence, decision_text: "Bifalla förslaget.", parser_version: "1" };
    return this.add("decision", { ...defaults, ...values });
  }

  /** names: "Anna Ek (S) ja, Bo Al (M) nej" */
  vote(version: number, names: string, values: Values = {}) {
    const defaults = { document_version_id: version, sequence: ++this.#sequence, has_details: names ? 1 : 0, parser_version: "1" };
    const vote = this.add("vote", { ...defaults, ...values });
    for (const [position, entry] of names.split(", ").filter(Boolean).entries()) {
      const [, member_name, party_code, stance] = entry.match(/^(.+) \((\w+)\) (\w+)$/)!;
      this.add("voterecord", { vote_id: vote, position, member_name, party_code, stance });
    }
    return vote;
  }

  site() {
    // Tables keeps its transaction open.
    if (this.db.isTransaction) this.db.exec("COMMIT");
    return new Site(new Tables(this.db));
  }
  /** A page written to a file, or null when the site does not have it. */
  page = async (path: string) => {
    const response = await staticSite(this.site()).request(path);
    return response.status === 200 ? response.text() : null;
  };
  rows = (name: string): Row[] => [...TABLES.find((table) => table.name === name)!.rows(this.site())];
  agendaItem = (id: number) => String(agendaItemPage(this.site().agendaItem(id)));
  case = (path: string) => {
    const row = this.rows("detail").find(([key]) => key === path);
    return row && String(casePage(JSON.parse(row[1] as string)));
  };
}

const NAMES = "Erik Pelling (S) ja, Åsa Ek (S) ja, Therez Almerfors (M) ja, Bo Al (M) nej, Ulf Li (M) nej";

test("the meeting page has the agenda's decisions and votes", async () => {
  const f = new Fixture();
  const { meeting, version, document } = f.uppsala;
  const item = f.item(meeting, 10, "Svar på motion om badhus");
  f.item(meeting, 62, "Landsbygdsprogram");
  const text = "bifalla kommunstyrelsens förslag";
  const decision = f.decision(version, { decision_text: text, agenda_item_id: item, printed_agenda_number: 62, outcome: "bifall" });
  const vote = f.vote(version, NAMES, { agenda_item_id: item, decision_id: decision });
  const html = (await f.page(`/moter/${meeting}/`))!;
  assert.ok(html.indexOf("badhus") < html.indexOf(text) && html.indexOf(text) < html.indexOf("Landsbygdsprogram"));
  assert.ok(html.includes(`href="/dokument/${document}/#vote-${vote}"`));
  assert.match(html, /Röstningar \(1\)/);

  assert.match(f.agendaItem(item), new RegExp(`Protokollet §62[^]*${text}[^]*id="vote-${vote}"`));
  assert.doesNotMatch(f.agendaItem(item + 1), new RegExp(text));
});

test("a meeting without votes has no links to any", async () => {
  const f = new Fixture();
  f.item(f.uppsala.meeting, 1, "Mötets öppnande");
  assert.doesNotMatch((await f.page(`/moter/${f.uppsala.meeting}/`))!, /vote-chip/);
});

test("the document page: pages, votes and links to them", async () => {
  const f = new Fixture();
  const { document, version } = f.uppsala;
  assert.doesNotMatch((await f.page(`/dokument/${document}/`))!, /class="votes"/);
  // Out of order: the summary reads the pages as they stand.
  f.add("documentpage", { document_version_id: version, number: 2, text: "Beslutet gäller **bussar**." });
  f.add("documentpage", { document_version_id: version, number: 1, text: "# Rubrik\n\n<b>text</b>" });
  const vote = f.vote(version, NAMES, { page: 2, tally_yes: 3, tally_no: 2 });
  const reservation = { kind: "yttrande", party_codes: "M, KD", member_name: "Bo Al", text: "Vi hade velat annat." };
  f.add("votereservation", { vote_id: vote, position: 1, ...reservation });
  const html = (await f.page(`/dokument/${document}/`))!;
  assert.match(html, /id="ai-summary-button"[^]*id="ai-summary-output"/);
  assert.match(html, /id="page-1"[^]*<h1>Rubrik<\/h1>[^]*&lt;b&gt;text[^]*id="page-2"[^]*<strong>bussar<\/strong>/);
  assert.match(html, /title="Socialdemokraterna"/);
  assert.match(html, /href="\/ledamot\/uppsala-kommun\/asa-ek\/">Åsa Ek</);
  assert.match(html, new RegExp(`href="/dokument/${document}/#page-2">Visa i text \\(s\\. 2\\)`));
  assert.match(html, /Särskilt yttrande[^]*Bo Al[^]*Vi hade velat annat/);
  assert.match(html, /3 ja · 2 nej[^]*marginal 1 röster/);
  assert.match(html, /ai-vote-button/);
  assert.match(html, /2026-10-14 23:15/);
});

test("a document without text says why", async () => {
  const f = new Fixture();
  f.version(f.uppsala.document, "", { processing_status: "failed", processing_error: "trasig fil" });
  const html = (await f.page(`/dokument/${f.uppsala.document}/`))!;
  assert.match(html, /Misslyckad[^]*trasig fil/);
  assert.doesNotMatch(html, /ai-summary-button/);
});

test("figures that cannot be right are pointed out", async () => {
  const f = new Fixture();
  f.db.exec("UPDATE core_body SET seat_count = 3");
  f.vote(f.uppsala.version, NAMES, { records_match_tally: 0 });
  const html = (await f.page(`/dokument/${f.uppsala.document}/`))!;
  assert.match(html, /Namnlistan \(5 röster\) överstiger antalet ledamöter \(3\)/);
  assert.match(html, /stämmer inte med angivet röstantal/);
});

test("cases have their documents, decisions and votes, and pages link to them", async () => {
  const f = new Fixture();
  const { meeting, version, authority } = f.uppsala;
  const item = f.item(meeting, 12, "Svar på motion om badhus");
  const id = f.add("case", { authority_id: authority, dnr: "KSN-2026-00999", title: "Motion om badhus", kind: "motion" });
  const motion = f.document("motion", "Motionen", meeting, { item });
  f.add("casedocument", { case_id: id, document_id: motion.document });
  // The number as printed: another case, and no space.
  const values = { printed_dnr: "ksn-2026-00999", printed_agenda_number: 12, agenda_item_id: item, decision_text: "Avslå motionen." };
  const vote = f.vote(version, NAMES, { decision_id: f.decision(version, values) });
  const html = f.case("/arenden/uppsala-kommun/KSN-2026-00999/")!;
  assert.match(html, /KSN-2026-00999[^]*Avslå motionen/);
  assert.match(html, /§12/);
  assert.ok(html.includes(`id="vote-${vote}"`) && html.includes(`href="/dokument/${motion.document}/"`));
  const link = 'href="/arenden/uppsala-kommun/KSN-2026-00999/"';
  assert.ok(f.agendaItem(item).includes(link));
  assert.ok((await f.page(`/dokument/${motion.document}/`))!.includes(link));
  const [decision] = f.rows("decision_row");
  assert.deepEqual(JSON.parse(decision.at(-1) as string).case, { authority: "uppsala-kommun", dnr: "KSN-2026-00999", title: "Motion om badhus" });
});

test("municipalities are kept apart: cases, members and parties", async () => {
  const f = new Fixture();
  for (const [place, title] of [[f.uppsala, "Saturnus"], [f.stockholm, "Cykelbanor"]] as const) {
    f.add("case", { authority_id: place.authority, dnr: "KS 2025/10", title });
    f.decision(place.version, { printed_dnr: "KS 2025/10", decision_text: `Beslut om ${title}` });
    f.vote(place.version, place === f.uppsala ? "Anna Ek (S) nej" : "Anna Ek (S) ja, Bo Al (M) ja", { agenda_title: title });
  }
  for (const [slug, own, other] of [["uppsala-kommun", "Saturnus", "Cykelbanor"], ["stockholms-stad", "Cykelbanor", "Saturnus"]]) {
    const pages = [f.case(`/arenden/${slug}/KS 2025/10/`), await f.page(`/ledamot/${slug}/anna-ek/`), await f.page(`/parti/${slug}/S/`)];
    for (const html of pages) assert.ok(html!.includes(own) && !html!.includes(other), slug);
  }
  const members = f.site().members();
  assert.deepEqual(members.filter((m) => m.slug === "bo-al"), [{ authority: "stockholms-stad", slug: "bo-al" }]);
  assert.deepEqual(f.site().parties(f.uppsala.authority), ["S"]);
});

test("members: votes, winning side and departures from the party line", async () => {
  const f = new Fixture();
  f.vote(f.uppsala.version, NAMES, { agenda_title: "Badhus" });
  // Therez voted yes, and two of her party's three members no.
  const therez = (await f.page("/ledamot/uppsala-kommun/therez-almerfors/"))!;
  assert.match(therez, /1 avvikelser från partilinjen/);
  assert.match(therez, /på vinnande sida i 100 % \(1 avgjorda\)/);
  const erik = (await f.page("/ledamot/uppsala-kommun/erik-pelling/"))!;
  assert.match(erik, /1 ja[^]*stance-badge/);
  assert.doesNotMatch(erik, /avvikelser från partilinjen/);
  const party = (await f.page("/parti/uppsala-kommun/M/"))!;
  assert.match(party, /Moderaterna[^]*1 ja · 2 nej · enighet i 0 % av röstningarna · på vinnande sida i 0 %/);
  assert.match(party, /href="\/ledamot\/uppsala-kommun\/bo-al\/"/);
});

test("rows hold what the lists are filtered on", () => {
  const f = new Fixture();
  const { version } = f.uppsala;
  const decision = f.decision(version, { outcome: "besvarad" });
  const vote = f.vote(version, NAMES, { vote_type: "bifall" });
  const topic = f.add("topic", { slug: "skola", label: "Skola" });
  f.add("tag", { decision_id: decision, topic_id: topic, confidence: 0.5, classifier_version: "1" });
  assert.deepEqual(f.rows("vote_row")[0].slice(0, -1), [vote, "2025-01-27", version, 2, "bifall", ",uppsala-kommun,", ",M,S,", 5]);
  assert.deepEqual(f.rows("decision_row")[0].slice(0, -1), [decision, "2025-01-27", version, 1, "besvarad", ",uppsala-kommun,"]);
  // A document has the topics of its decisions.
  assert.deepEqual(f.rows("doc_topic"), [[version, topic]]);
  assert.deepEqual(f.rows("doc").map((row) => row.at(-1)), [1, 0]); // has votes
  assert.deepEqual(f.site().options().authorities.map((a) => a.parties), [[], ["M", "S"]]);
});

test("only current versions with text are searchable, and shown", async () => {
  const f = new Fixture();
  const { document, version } = f.uppsala;
  f.vote(version, NAMES);
  const current = f.version(document, "Ny text");
  f.version(f.stockholm.document, "");
  assert.deepEqual(f.rows("fts"), [[current, "Protokoll Uppsala kommun", "Ny text"]]);
  assert.deepEqual(f.rows("vote_row"), []);
  assert.equal(((await f.page(`/dokument/${document}/`))!.match(/<code>/g) ?? []).length, 2); // the old one is listed
});

test("hits name their meetings", () => {
  const f = new Fixture();
  const { document, body } = f.uppsala;
  const about = () => f.rows("doc")[0][5];
  assert.equal(about(), "2025-01-27 · Kommunfullmäktige (Uppsala kommun)");
  for (const day of ["2025-03-01", "2025-02-01"]) f.add("documentassociation", { document_id: document, meeting_id: f.meeting(body, day) });
  assert.equal(about(), "2025-01-27 · Kommunfullmäktige (Uppsala kommun) +2 möten");
  assert.deepEqual(f.rows("doc_meeting").map((row) => row.at(-1)).sort(), ["2025-01-27", "2025-02-01", "2025-03-01", "2026-03-09"]);
});

test("status and settings", async () => {
  const f = new Fixture();
  f.add("ingestionrun", { scope: "ingest recent", status: "partial", failures: 2 });
  const html = (await f.page("/status/"))!;
  assert.match(html, /2025-01-27 – 2026-03-09[^]*Klar med fel[^]*ingest recent/);
  const settings = (await f.page("/installningar/"))!;
  for (const id of ["ai-settings-form", "ai-base-url", "ai-api-key", "ai-model"]) assert.ok(settings.includes(`id="${id}"`), id);
});

test("a built site has no dead links, and they are found when it does", async () => {
  const f = new Fixture();
  const item = f.item(f.uppsala.meeting, 1, "Badhus");
  f.add("case", { authority_id: f.stockholm.authority, dnr: "KS 2018/1049", title: "Badhus" });
  f.decision(f.stockholm.version, { printed_dnr: "KS 2018/1049" });
  f.vote(f.uppsala.version, NAMES, { agenda_item_id: item });
  const [site, out] = [f.site(), mkdtempSync(path.join(tmpdir(), "klubbat-"))];
  await writeAssets(staticSite(site), path.join(import.meta.dirname, "../static"), out);
  assert.deepEqual(await deadLinks(site, out), []);
  const page = `/dokument/${f.stockholm.document}/`;
  rmSync(path.join(out, page), { recursive: true });
  const dead = await deadLinks(site, out);
  assert.ok(dead.includes(`${page} on /arenden/stockholms-stad/KS 2018/1049/`), dead.join());
  assert.ok(dead.includes(`${page} on /moter/${f.stockholm.meeting}/index.html`));
  rmSync(out, { recursive: true });
});
