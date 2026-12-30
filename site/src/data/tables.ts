// Reads what the site needs from the ingestion's SQLite database (ingest/schema/).
// The small tables are read once; document texts, which are large, when asked for.

import { DatabaseSync } from "node:sqlite";
import type { Stance } from "../format.ts";

export interface MeetingRow {
  id: number;
  date: string;
  title: string;
  sourceUrl: string;
  body: string;
  bodyId: number;
  seats: number | null;
  authorityId: number;
  authoritySlug: string;
  authority: string;
}
export interface AgendaRow {
  id: number;
  meetingId: number;
  number: number | null;
  numberEnd: number | null;
  dnr: string | null;
  title: string;
}
export interface DocumentRow {
  id: number;
  title: string;
  type: string;
  sourceUrl: string;
  /** Its current version. */
  versionId: number | null;
}
export interface VersionRow {
  id: number;
  documentId: number;
  sha256: string | null;
  url: string;
  retrievedAt: string | null;
  label: string | null;
  status: string;
  error: string;
  ocr: number;
  hasText: number;
}
export interface AssociationRow {
  documentId: number;
  meetingId: number;
  itemId: number | null;
}
export interface VoteTableRow {
  id: number;
  versionId: number;
  sequence: number;
  proposition: string;
  outcome: string;
  decision: string;
  type: string;
  number: number | null;
  subject: string;
  itemId: number | null;
  decisionId: number | null;
  page: number | null;
  yes: number | null;
  no: number | null;
  abstain: number | null;
  hasDetails: number;
  matchesTally: number | null;
}
export interface RecordRow {
  voteId: number;
  name: string;
  party: string;
  stance: Stance;
}
export interface ReservationRow {
  voteId: number;
  kind: string;
  parties: string;
  member: string;
  text: string;
}
export interface DecisionTableRow {
  id: number;
  versionId: number;
  sequence: number;
  number: number | null;
  title: string;
  dnr: string;
  itemId: number | null;
  text: string;
  outcome: string;
  page: number | null;
}
export interface CaseRow {
  id: number;
  authorityId: number;
  dnr: string;
  title: string;
  kind: string;
}
export interface TagRow {
  decisionId: number | null;
  documentId: number | null;
  topicId: number;
  slug: string;
  label: string;
  confidence: number;
}

export function groupBy<T, K>(rows: Iterable<T>, key: (row: T) => K): Map<K, T[]> {
  return Map.groupBy(rows, key);
}

/** Compare by one value after another; text by code point, null first. */
export function by<T>(...keys: ((row: T) => string | number | null)[]) {
  return (a: T, b: T) => {
    for (const key of keys) {
      const [x, y] = [key(a), key(b)];
      if (x === y) continue;
      if (x === null) return -1;
      if (y === null) return 1;
      return x < y ? -1 : 1;
    }
    return 0;
  };
}

export class Tables {
  readonly db: DatabaseSync;
  readonly authorities;
  readonly bodies;
  readonly topics;
  readonly meetings: Map<number, MeetingRow>;
  readonly agenda: Map<number, AgendaRow>;
  readonly documents: Map<number, DocumentRow>;
  readonly versions: VersionRow[];
  readonly associations: AssociationRow[];
  readonly votes: VoteTableRow[];
  readonly records: Map<number, RecordRow[]>;
  readonly reservations: Map<number, ReservationRow[]>;
  readonly decisions: DecisionTableRow[];
  readonly cases: CaseRow[];
  readonly caseDocuments: { caseId: number; documentId: number }[];
  readonly tags: TagRow[];

  constructor(db: DatabaseSync) {
    this.db = db;
    // One transaction, so that everything is read from the same state.
    db.exec("BEGIN");
    const all = <T>(sql: string) => db.prepare(sql).all() as unknown as T[];
    const byId = <T extends { id: number }>(rows: T[]) => new Map(rows.map((row) => [row.id, row]));

    this.authorities = all<{ id: number; slug: string; name: string }>("SELECT id, slug, name FROM core_authority ORDER BY name");
    this.bodies = all<{ id: number; name: string; authority: string }>(
      `SELECT b.id, b.name, a.name AS authority FROM core_body b JOIN core_authority a ON a.id = b.authority_id
       ORDER BY a.name, b.name`,
    );
    this.topics = all<{ id: number; slug: string; label: string }>("SELECT id, slug, label FROM core_topic ORDER BY label");
    this.meetings = byId(
      all<MeetingRow>(
        `SELECT m.id, m.date, m.title, m.source_url AS sourceUrl, b.name AS body, b.id AS bodyId, b.seat_count AS seats,
           a.id AS authorityId, a.slug AS authoritySlug, a.name AS authority
         FROM core_meeting m JOIN core_body b ON b.id = m.body_id JOIN core_authority a ON a.id = b.authority_id
         ORDER BY m.date DESC, m.id`,
      ),
    );
    this.agenda = byId(
      all<AgendaRow>(
        `SELECT id, meeting_id AS meetingId, agenda_number AS number, agenda_number_end AS numberEnd,
           diarienummer AS dnr, title FROM core_agendaitem ORDER BY agenda_number, id`,
      ),
    );
    this.documents = byId(
      all<DocumentRow>(
        `SELECT id, title, doc_type AS type, primary_source_url AS sourceUrl, current_version_id AS versionId
         FROM core_document ORDER BY id`,
      ),
    );
    this.versions = all(
      `SELECT id, document_id AS documentId, sha256, original_url AS url, retrieved_at AS retrievedAt,
         source_revision_label AS label, processing_status AS status, processing_error AS error, ocr_used AS ocr,
         markdown <> '' AS hasText
       FROM core_documentversion ORDER BY retrieved_at DESC, id DESC`,
    );
    this.associations = all(
      `SELECT a.document_id AS documentId, a.meeting_id AS meetingId, a.agenda_item_id AS itemId
       FROM core_documentassociation a JOIN core_meeting m ON m.id = a.meeting_id ORDER BY m.date, a.id`,
    );
    this.votes = all(
      `SELECT id, document_version_id AS versionId, sequence, proposition, outcome_text AS outcome,
         decision_text AS decision, vote_type AS type, printed_agenda_number AS number, agenda_title AS subject,
         agenda_item_id AS itemId, decision_id AS decisionId, page, tally_yes AS yes, tally_no AS no,
         tally_abstain AS abstain, has_details AS hasDetails, records_match_tally AS matchesTally
       FROM core_vote ORDER BY document_version_id, sequence`,
    );
    this.records = groupBy(
      all<RecordRow>(
        `SELECT vote_id AS voteId, member_name AS name, party_code AS party, stance
         FROM core_voterecord ORDER BY vote_id, position`,
      ),
      (row) => row.voteId,
    );
    this.reservations = groupBy(
      all<ReservationRow>(
        `SELECT vote_id AS voteId, kind, party_codes AS parties, member_name AS member, text
         FROM core_votereservation ORDER BY vote_id, position`,
      ),
      (row) => row.voteId,
    );
    this.decisions = all(
      `SELECT id, document_version_id AS versionId, sequence, printed_agenda_number AS number,
         printed_agenda_title AS title, printed_dnr AS dnr, agenda_item_id AS itemId, decision_text AS text,
         outcome, page
       FROM core_decision ORDER BY document_version_id, sequence`,
    );
    this.cases = all("SELECT id, authority_id AS authorityId, dnr, title, kind FROM core_case ORDER BY dnr");
    this.caseDocuments = all("SELECT case_id AS caseId, document_id AS documentId FROM core_casedocument ORDER BY id");
    this.tags = all(
      `SELECT t.decision_id AS decisionId, t.document_id AS documentId, p.id AS topicId, p.slug, p.label, t.confidence
       FROM core_tag t JOIN core_topic p ON p.id = t.topic_id ORDER BY t.id`,
    );
  }

  pages(versionId: number) {
    return this.db
      .prepare("SELECT number, text FROM core_documentpage WHERE document_version_id = ? ORDER BY number")
      .all(versionId) as { number: number; text: string }[];
  }

  markdown(versionId: number): string {
    const row = this.db.prepare("SELECT markdown FROM core_documentversion WHERE id = ?").get(versionId);
    return (row?.markdown as string | undefined) ?? "";
  }
}

export const openTables = (path: string) => new Tables(new DatabaseSync(path, { readOnly: true }));
