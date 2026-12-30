// The rows of the site's database, table by table, sorted by key (schema.sql).

import { detailPath, plainText } from "../format.ts";
import { Site } from "./site.ts";
import { by, groupBy } from "./tables.ts";

export type Value = string | number | null;
export type Row = [key: string | number, ...rest: Value[]];

/** One line naming the meetings a search hit belongs to. */
function meetingText(references: string[]): string {
  if (references.length > 2) return `${references[0]} +${references.length - 1} möten`;
  return references.join(" · ") || "okänd möteskoppling";
}

/** ",a,b,", to be matched with instr(). */
const list = (values: string[]) => `,${values.join(",")},`;

function* docs({ tables, votes }: Site): Iterable<Row> {
  const links = groupBy(tables.associations, (a) => a.documentId);
  const withVotes = new Set(votes.map((vote) => vote.versionId));
  for (const d of current(tables)) {
    const meetings = (links.get(d.id) ?? []).map((link) => tables.meetings.get(link.meetingId)!);
    const references = meetings.map((m) => `${m.date} · ${m.body} (${m.authority})`);
    yield [d.versionId, d.id, d.title, d.type, d.sourceUrl, meetingText(references), Number(withVotes.has(d.versionId))];
  }
}

function* docMeetings({ tables }: Site): Iterable<Row> {
  const links = groupBy(tables.associations, (a) => a.documentId);
  for (const d of current(tables)) {
    const ids = new Set((links.get(d.id) ?? []).map((link) => link.meetingId));
    for (const id of [...ids].sort((a, b) => a - b)) {
      const meeting = tables.meetings.get(id)!;
      yield [d.versionId, id, meeting.bodyId, meeting.authorityId, meeting.date];
    }
  }
}

function* docTopics({ tables, decisions }: Site): Iterable<Row> {
  const versionOf = new Map(decisions.map((d) => [d.id, d.versionId]));
  const topics = groupBy(tables.tags, (tag) =>
    tag.documentId === null ? versionOf.get(tag.decisionId!) : tables.documents.get(tag.documentId)!.versionId,
  );
  for (const d of current(tables)) {
    const ids = new Set((topics.get(d.versionId) ?? []).map((tag) => tag.topicId));
    for (const id of [...ids].sort((a, b) => a - b)) yield [d.versionId, id];
  }
}

function* voteRows(site: Site): Iterable<Row> {
  for (const { row, date, authorities, parties, records, shown } of site.listedVotes()) {
    yield [row.id, date, row.versionId, row.sequence, row.type, list(authorities), list(parties), records, JSON.stringify(shown)];
  }
}

function* decisionRows(site: Site): Iterable<Row> {
  for (const { row, date, authorities, shown } of site.listedDecisions()) {
    yield [row.id, date, row.versionId, row.sequence, row.outcome, list(authorities), JSON.stringify(shown)];
  }
}

function* details(site: Site): Iterable<Row> {
  for (const id of site.tables.agenda.keys()) yield [detailPath.agendaItem(id), JSON.stringify(site.agendaItem(id))];
  const slugs = new Map(site.tables.authorities.map((a) => [a.id, a.slug]));
  for (const c of site.tables.cases) yield [detailPath.case(slugs.get(c.authorityId)!, c.dnr), JSON.stringify(site.case(c))];
}

function* texts({ tables }: Site): Iterable<Row> {
  for (const d of current(tables)) {
    const text = tables.markdown(d.versionId);
    if (text) yield [d.versionId, d.title, text];
  }
}

function* pages({ tables }: Site): Iterable<Row> {
  for (const d of current(tables)) {
    for (const { number, text } of tables.pages(d.versionId)) yield [d.versionId, number, plainText(text)];
  }
}

function current(tables: Site["tables"]) {
  return [...tables.documents.values()]
    .flatMap((d) => (d.versionId === null ? [] : [{ ...d, versionId: d.versionId }]))
    .sort(by((d) => d.versionId));
}

export interface Table {
  name: string;
  /** The column that comes first in each row. Rows with the same key are replaced together. */
  key: string;
  rows: (site: Site) => Iterable<Row>;
}

export const TABLES: Table[] = [
  { name: "doc", key: "version_id", rows: docs },
  { name: "doc_meeting", key: "version_id", rows: docMeetings },
  { name: "doc_topic", key: "version_id", rows: docTopics },
  { name: "vote_row", key: "id", rows: voteRows },
  { name: "decision_row", key: "id", rows: decisionRows },
  { name: "detail", key: "path", rows: details },
  { name: "fts", key: "rowid", rows: texts },
  { name: "page", key: "version_id", rows: pages },
];
