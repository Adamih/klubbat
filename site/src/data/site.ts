// Turns database rows into what the templates show (src/types.ts).

import MarkdownIt from "markdown-it";
import { DOC_TYPES, label, normalizeDnr, percent, slugify, STANCE_ORDER, STANCES, type Stance } from "../format.ts";
import type * as Page from "../types.ts";
import {
  type AgendaRow,
  by,
  type CaseRow,
  type DecisionTableRow,
  type DocumentRow,
  groupBy,
  type MeetingRow,
  type RecordRow,
  type Tables,
  type VoteTableRow,
} from "./tables.ts";

const markdown = new MarkdownIt();

const POSITIONS: Record<Stance, string> = { ja: "ja", nej: "nej", avstar: "avstår", franvarande: "frånvarande" };
const VOTED: Stance[] = ["ja", "nej"];

const count = <T>(rows: T[], test: (row: T) => boolean) => rows.filter(test).length;
const NONE: never[] = [];

export class Site {
  readonly tables: Tables;
  readonly #documentOfVersion: Map<number, DocumentRow>;
  readonly #meetingsOf: Map<number, { meeting: MeetingRow; item: AgendaRow | null }[]>;
  readonly #documentsAt;
  readonly #agendaOf;
  readonly #versionsOf;
  readonly #documentsOfCase;
  readonly #casesOfDocument;
  readonly #votesByVersion: Map<number, VoteTableRow[]>;
  readonly #votesByDecision: Map<number | null, VoteTableRow[]>;
  readonly #votesByItem: Map<number | null, VoteTableRow[]>;
  readonly #decisionsByItem: Map<number | null, DecisionTableRow[]>;
  readonly #tagsByDecision;
  readonly #caseByNumber: Map<string, CaseRow>;
  readonly #casesById: Map<number, CaseRow>;
  readonly #decisionsByCase: Map<string, DecisionTableRow[]>;
  readonly #authoritySlugs: Map<number, string>;
  /** Votes and decisions of current versions; older versions are not shown. */
  readonly votes: VoteTableRow[];
  readonly decisions: DecisionTableRow[];

  constructor(tables: Tables) {
    this.tables = tables;
    const { documents, meetings, agenda } = tables;
    this.#documentOfVersion = new Map(
      [...documents.values()].flatMap((d) => (d.versionId === null ? [] : [[d.versionId, d] as const])),
    );
    this.#meetingsOf = new Map();
    for (const { documentId, meetingId, itemId } of tables.associations) {
      const link = { meeting: meetings.get(meetingId)!, item: itemId === null ? null : agenda.get(itemId)! };
      this.#meetingsOf.getOrInsertComputed(documentId, () => []).push(link);
    }
    this.#documentsAt = groupBy(tables.associations, (a) => a.meetingId);
    this.#agendaOf = groupBy(agenda.values(), (item) => item.meetingId);
    this.#versionsOf = groupBy(tables.versions, (v) => v.documentId);
    this.#documentsOfCase = groupBy(tables.caseDocuments, (link) => link.caseId);
    this.#casesOfDocument = groupBy(tables.caseDocuments, (link) => link.documentId);
    const isCurrent = (row: { versionId: number }) => this.#documentOfVersion.has(row.versionId);
    this.votes = tables.votes.filter(isCurrent);
    this.decisions = tables.decisions.filter(isCurrent);
    this.#votesByVersion = groupBy(this.votes, (v) => v.versionId);
    this.#votesByDecision = groupBy(this.votes, (v) => v.decisionId);
    this.#votesByItem = groupBy(this.votes, (v) => v.itemId);
    this.#decisionsByItem = groupBy(this.decisions, (d) => d.itemId);
    this.#tagsByDecision = groupBy(tables.tags, (t) => t.decisionId);
    this.#authoritySlugs = new Map(tables.authorities.map((a) => [a.id, a.slug]));
    this.#casesById = new Map(tables.cases.map((c) => [c.id, c]));
    const number = (authorityId: number, dnr: string) => `${authorityId} ${dnr}`;
    this.#caseByNumber = new Map(tables.cases.map((c) => [number(c.authorityId, c.dnr), c]));
    this.#decisionsByCase = groupBy(
      this.decisions.filter((d) => d.dnr),
      (d) => number(this.#authorityOf(d) ?? 0, normalizeDnr(d.dnr)),
    );
  }

  // --- Lookups ---------------------------------------------------------------

  #document(row: { versionId: number }): DocumentRow {
    return this.#documentOfVersion.get(row.versionId)!;
  }

  /** The document's meetings, oldest first. */
  #meetings(documentId: number) {
    return this.#meetingsOf.get(documentId) ?? NONE;
  }

  /** The current versions of a meeting's documents. */
  #versionsAt(meetingId: number) {
    const links = this.#documentsAt.get(meetingId) ?? NONE;
    return new Set(links.map((a) => this.tables.documents.get(a.documentId)!.versionId));
  }

  /** The municipality of a vote or decision. */
  #authorityOf(row: { versionId: number }): number | undefined {
    return this.#meetings(this.#document(row).id).at(-1)?.meeting.authorityId;
  }

  #date(row: { versionId: number }): string | null {
    return this.#meetings(this.#document(row).id)[0]?.meeting.date ?? null;
  }

  #meetingRef(documentId: number): Page.MeetingRef | null {
    const first = this.#meetings(documentId)[0]?.meeting;
    return first ? { id: first.id, date: first.date, authority: first.authority } : null;
  }

  #caseRef(c: CaseRow): Page.CaseRef {
    return { authority: this.#authoritySlugs.get(c.authorityId)!, dnr: c.dnr, title: c.title };
  }

  #caseOf(decision: DecisionTableRow): Page.CaseRef | null {
    if (!decision.dnr) return null;
    const found = this.#caseByNumber.get(`${this.#authorityOf(decision)} ${normalizeDnr(decision.dnr)}`);
    return found ? this.#caseRef(found) : null;
  }

  #documentLink(id: number): Page.DocumentLink {
    const { title, type, sourceUrl } = this.tables.documents.get(id)!;
    return { id, title, type, sourceUrl };
  }

  // --- Votes and decisions ---------------------------------------------------

  #voteLink(vote: VoteTableRow): Page.VoteLink {
    return { id: vote.id, documentId: this.#document(vote).id, yes: vote.yes, no: vote.no };
  }

  #decision(row: DecisionTableRow): Page.Decision {
    const document = this.#document(row);
    const { number, title, dnr, text, outcome, page } = row;
    return {
      number, title, dnr, text, outcome, page,
      agendaItemId: row.itemId,
      document: { id: document.id, title: document.title },
      meeting: this.#meetingRef(document.id),
      case: this.#caseOf(row),
      tags: (this.#tagsByDecision.get(row.id) ?? NONE).map((t) => ({ slug: t.slug, label: t.label, confidence: t.confidence })),
      votes: (this.#votesByDecision.get(row.id) ?? NONE).map((vote) => this.#voteLink(vote)),
    };
  }

  #records(vote: VoteTableRow): RecordRow[] {
    return this.tables.records.get(vote.id) ?? NONE;
  }

  #tally(vote: VoteTableRow): string {
    const parts = [];
    if (vote.yes !== null) parts.push(`${vote.yes} ja`);
    if (vote.no !== null) parts.push(`${vote.no} nej`);
    if (vote.abstain) parts.push(`${vote.abstain} avstår`);
    if (!parts.length && vote.hasDetails) {
      for (const stance of STANCE_ORDER.slice(0, 3)) {
        const named = count(this.#records(vote), (r) => r.stance === stance);
        if (named) parts.push(`${named} ${STANCES[stance].toLowerCase()}`);
      }
    }
    return parts.join(" · ");
  }

  /** The number of members per party and stance, parties in printed order. */
  #partyStances(vote: VoteTableRow) {
    return [...groupBy(this.#records(vote), (r) => r.party)].map(([code, records]) => {
      const stances = Object.fromEntries(STANCE_ORDER.map((s) => [s, count(records, (r) => r.stance === s)]));
      return { code, total: records.length, stances: stances as Record<Stance, number> };
    });
  }

  /** seats: the size of the council, to check the figures against. */
  #vote(vote: VoteTableRow, seats: number | null = null): Page.Vote {
    const records = this.#records(vote);
    const warnings = [];
    if (vote.matchesTally === 0) warnings.push("Namnlistan stämmer inte med angivet röstantal.");
    if (seats) {
      const cast = (vote.yes ?? 0) + (vote.no ?? 0) + (vote.abstain ?? 0);
      if (cast > seats) warnings.push(`Rösterna (${cast}) överstiger antalet ledamöter (${seats}).`);
      if (records.length > seats) {
        warnings.push(`Namnlistan (${records.length} röster) överstiger antalet ledamöter (${seats}).`);
      }
    }
    const authorityId = this.#authorityOf(vote);
    return {
      id: vote.id,
      documentId: this.#document(vote).id,
      authority: authorityId === undefined ? "" : this.#authoritySlugs.get(authorityId)!,
      type: vote.type,
      number: vote.number,
      subject: vote.subject,
      agendaItemId: vote.itemId,
      proposition: vote.proposition,
      decision: vote.decision,
      outcome: vote.outcome,
      page: vote.page,
      tally: this.#tally(vote),
      margin: vote.yes !== null && vote.no !== null ? Math.abs(vote.yes - vote.no) : null,
      parties: this.#partyStances(vote)
        .sort(by((p) => -p.stances.ja, (p) => -p.total, (p) => p.code))
        .map(({ code, stances }) => ({
          code,
          positions: STANCE_ORDER.filter((s) => stances[s]).map((s) => `${stances[s]} ${POSITIONS[s]}`),
        })),
      members: STANCE_ORDER.map((stance) => ({
        stance,
        names: records.filter((r) => r.stance === stance).map(({ name, party }) => ({ name, party })),
      })).filter(({ names }) => names.length),
      reservations: (this.tables.reservations.get(vote.id) ?? NONE).map(({ kind, parties, member, text }) => ({
        kind, member, text,
        parties: parties.split(",").map((code) => code.trim()).filter(Boolean),
      })),
      warnings,
    };
  }

  voteRow(vote: VoteTableRow): Page.VoteRow {
    const document = this.#document(vote);
    const parties = this.#partyStances(vote);
    return {
      id: vote.id,
      number: vote.number,
      subject: vote.subject,
      type: vote.type,
      tally: this.#tally(vote),
      proposition: vote.proposition,
      document: { id: document.id, title: document.title },
      meeting: this.#meetingRef(document.id),
      strip: STANCE_ORDER.slice(0, 3)
        .map((stance) => ({
          stance,
          parties: parties
            .filter((p) => p.stances[stance])
            .map((p) => ({ code: p.code, count: p.stances[stance] }))
            .sort(by((p) => -p.count)),
        }))
        .filter((group) => group.parties.length),
    };
  }

  /** The lists' rows, with what they are filtered and sorted by. */
  #listed<Row extends { id: number; versionId: number; sequence: number }, Shown>(rows: Row[], show: (row: Row) => Shown) {
    return rows.toSorted(by((row) => row.id)).map((row) => {
      const slugs = new Set(this.#meetings(this.#document(row).id).map(({ meeting }) => meeting.authoritySlug));
      return { row, date: this.#date(row), authorities: [...slugs].sort(), shown: show(row) };
    });
  }

  listedVotes() {
    return this.#listed(this.votes, (vote) => this.voteRow(vote)).map((entry) => ({
      ...entry,
      records: this.#records(entry.row).length,
      parties: [...new Set(this.#records(entry.row).map((r) => r.party))].sort(),
    }));
  }

  listedDecisions() {
    return this.#listed(this.decisions, (decision) => this.#decision(decision));
  }

  // --- Pages with an address of their own ------------------------------------

  meetings(): [year: string, meetings: Page.MeetingItem[]][] {
    const items = [...this.tables.meetings.values()].map(({ id, date, title, body, authority }) => ({ id, date, title, body, authority }));
    return [...groupBy(items, (m) => m.date.slice(0, 4))];
  }

  meeting(id: number): Page.MeetingPage {
    const { date, title, body, authority, sourceUrl } = this.tables.meetings.get(id)!;
    const links = this.#documentsAt.get(id) ?? NONE;
    const isHere = this.#versionsAt(id);
    const here = <T extends { versionId: number; sequence: number }>(rows: T[] | undefined) =>
      (rows ?? NONE).filter((row) => isHere.has(row.versionId)).sort(by((row) => row.sequence));
    const documents = links
      .map(({ documentId, itemId }) => {
        const item = itemId === null ? null : this.tables.agenda.get(itemId)!;
        const votes = this.#votesByVersion.get(this.tables.documents.get(documentId)!.versionId ?? 0) ?? NONE;
        return {
          ...this.#documentLink(documentId),
          item: item && { number: item.number, numberEnd: item.numberEnd },
          firstVoteId: votes[0]?.id ?? null,
          voteCount: votes.length,
        };
      })
      .sort(by((d) => label(DOC_TYPES, d.type), (d) => d.title));
    return {
      id, date, title, body, authority, sourceUrl,
      agenda: (this.#agendaOf.get(id) ?? NONE).map((item) => ({
          id: item.id,
          number: item.number,
          numberEnd: item.numberEnd,
          title: item.title,
          dnr: item.dnr,
          decisions: here(this.#decisionsByItem.get(item.id)).map((decision) => this.#decision(decision)),
          votes: here(this.#votesByItem.get(item.id)).map((vote) => this.#voteLink(vote)),
      })),
      documents: [...groupBy(documents, (d) => d.type)].map(([type, items]) => ({ type, items })),
    };
  }

  agendaItem(id: number): Page.AgendaItemPage {
    const item = this.tables.agenda.get(id)!;
    const meeting = this.tables.meetings.get(item.meetingId)!;
    const isHere = this.#versionsAt(meeting.id);
    const here = <T extends { versionId: number }>(rows: T[] | undefined) =>
      (rows ?? NONE).filter((row) => isHere.has(row.versionId));
    return {
      title: item.title,
      number: item.number,
      numberEnd: item.numberEnd,
      dnr: item.dnr,
      meeting: { id: meeting.id, title: meeting.title, date: meeting.date, body: meeting.body, authority: meeting.authority },
      decisions: here(this.#decisionsByItem.get(id)).map((decision) => this.#decision(decision)),
      votes: here(this.#votesByItem.get(id)).map((vote) => this.#vote(vote, meeting.seats)),
      documents: (this.#documentsAt.get(meeting.id) ?? NONE)
        .filter((a) => a.itemId === id)
        .map((a) => this.#documentLink(a.documentId)),
    };
  }

  case(c: CaseRow): Page.CasePage {
    const decisions = (this.#decisionsByCase.get(`${c.authorityId} ${c.dnr}`) ?? NONE).toSorted(
      by((d) => this.#date(d) ?? "", (d) => d.sequence),
    );
    return {
      dnr: c.dnr,
      title: c.title,
      kind: c.kind,
      authority: this.tables.authorities.find((a) => a.id === c.authorityId)!.name,
      documents: (this.#documentsOfCase.get(c.id) ?? NONE)
        .map((link) => this.#documentLink(link.documentId))
        .sort(by((d) => d.type, (d) => d.title)),
      decisions: decisions.map((decision) => this.#decision(decision)),
      votes: decisions.flatMap((d) => this.#votesByDecision.get(d.id) ?? NONE).map((vote) => this.#vote(vote)),
    };
  }

  document(id: number): Page.DocumentPage {
    const document = this.tables.documents.get(id)!;
    const versions = this.#versionsOf.get(id) ?? NONE;
    const current = versions.find((v) => v.id === document.versionId);
    const hasText = current?.status === "processed" && Boolean(current.hasText);
    const meetings = this.#meetings(id);
    const seats = meetings.find(({ meeting }) => meeting.seats)?.meeting.seats;
    const pages = hasText ? this.tables.pages(current.id) : [];
    return {
      ...this.#documentLink(id),
      cases: (this.#casesOfDocument.get(id) ?? NONE)
        .map((link) => this.#casesById.get(link.caseId)!)
        .sort(by((c) => c.dnr))
        .map((c) => ({ ...this.#caseRef(c), kind: c.kind })),
      meetings: meetings.map(({ meeting: { id, title, date, body }, item }) => ({
        id, title, date, body,
        item: item && { number: item.number, title: item.title },
      })),
      versions: versions.map((v) => ({
        retrievedAt: v.retrievedAt,
        sha256: v.sha256,
        label: v.label,
        status: v.status,
        ocr: Boolean(v.ocr),
        url: v.url,
      })),
      votes: hasText ? (this.#votesByVersion.get(current.id) ?? NONE).map((vote) => this.#vote(vote, seats)) : [],
      pages: pages.map(({ number, text }) => ({ number, html: markdown.render(text) })),
      html: hasText && !pages.length ? markdown.render(this.tables.markdown(current.id)) : "",
      status: current ? { code: current.status, error: current.error } : null,
    };
  }

  // --- Members and parties ---------------------------------------------------

  /** Votes with names in one municipality, newest first. */
  readonly #named = new Map<number, VoteTableRow[]>();
  #namedVotes(authorityId: number): VoteTableRow[] {
    return this.#named.getOrInsertComputed(authorityId, () =>
      this.votes
        .filter((v) => this.#meetings(this.#document(v).id).some(({ meeting }) => meeting.authorityId === authorityId))
        .filter((v) => this.#records(v).length)
        .sort((a, b) => by<VoteTableRow>((v) => this.#date(v))(b, a) || by<VoteTableRow>((v) => v.versionId, (v) => v.sequence)(a, b)),
    );
  }

  /** The number of yes and no votes: as printed, else counted from the names. */
  #result(vote: VoteTableRow) {
    const named = (stance: Stance) => count(this.#records(vote), (r) => r.stance === stance);
    return { yes: vote.yes ?? named("ja"), no: vote.no ?? named("nej") };
  }

  #history(vote: VoteTableRow): Page.VoteHistoryRow {
    const document = this.#document(vote);
    return {
      voteId: vote.id,
      date: this.#date(vote),
      document: { id: document.id, title: document.title },
      subject: vote.subject || vote.proposition || "Röstning",
    };
  }

  /** The names in each municipality's votes, by the slug in their address. */
  members(): { authority: string; slug: string }[] {
    return this.tables.authorities.flatMap(({ id, slug }) => {
      const names = this.#namedVotes(id).flatMap((v) => this.#records(v).map((r) => slugify(r.name)));
      return [...new Set(names)].filter(Boolean).map((member) => ({ authority: slug, slug: member }));
    });
  }

  parties(authorityId: number): string[] {
    return [...new Set(this.#namedVotes(authorityId).flatMap((v) => this.#records(v).map((r) => r.party)))].sort();
  }

  /** A member's votes in one municipality, matched by name: same-named members
   * cannot be told apart, and spellings with the same slug are taken together. */
  member(authoritySlug: string, slug: string): Page.MemberPage {
    const authority = this.tables.authorities.find((a) => a.slug === authoritySlug)!;
    const own = this.#namedVotes(authority.id).flatMap((vote) => {
      const record = this.#records(vote).findLast((r) => slugify(r.name) === slug);
      return record ? [{ vote, record }] : [];
    });
    const variants = [...new Set(own.flatMap(({ vote }) => this.#records(vote).filter((r) => slugify(r.name) === slug)).map((r) => r.name))];
    const parties = [...groupBy(own, ({ record }) => record.party)].sort((a, b) => b[1].length - a[1].length);

    let decided = 0;
    let won = 0;
    const deviations = [];
    for (const { vote, record } of own) {
      if (!VOTED.includes(record.stance)) continue;
      const { yes, no } = this.#result(vote);
      if (yes !== no) {
        decided++;
        if ((record.stance === "ja") === yes > no) won++;
      }
      // The party line is what most of the party's members voted, if not a tie.
      const line = VOTED.map((stance) => ({
        stance,
        n: count(this.#records(vote), (r) => r.party === record.party && r.stance === stance),
      })).sort(by((s) => -s.n));
      if (line[0].n > line[1].n && line[0].stance !== record.stance) {
        deviations.push({ ...this.#history(vote), stance: record.stance, partyStance: line[0].stance });
      }
    }
    return {
      name: variants.sort()[0],
      variants,
      authority: { slug: authority.slug, name: authority.name },
      party: parties[0]?.[0] ?? null,
      stances: STANCE_ORDER.map((stance) => ({ stance, count: count(own, ({ record }) => record.stance === stance) })),
      winning: decided ? { percent: percent(won, decided), decided } : null,
      deviations,
      rows: own.map(({ vote, record }) => ({ ...this.#history(vote), stance: record.stance, yes: vote.yes, no: vote.no })),
    };
  }

  party(authoritySlug: string, code: string): Page.PartyPage {
    const authority = this.tables.authorities.find((a) => a.slug === authoritySlug)!;
    const own = this.#namedVotes(authority.id)
      .map((vote) => ({ vote, records: this.#records(vote).filter((r) => r.party === code) }))
      .filter(({ records }) => records.length);
    const all = own.flatMap(({ records }) => records);

    let decided = 0;
    let unanimous = 0;
    let won = 0;
    for (const { vote, records } of own) {
      const [ja, nej] = VOTED.map((stance) => count(records, (r) => r.stance === stance));
      if (!ja && !nej) continue;
      decided++;
      if (!ja || !nej) unanimous++;
      // In a tie within the party, its first listed member's side counts.
      const first = records.find((r) => VOTED.includes(r.stance))!.stance;
      const side = ja === nej ? first : ja > nej ? "ja" : "nej";
      const { yes, no } = this.#result(vote);
      if (yes !== no && side === (yes > no ? "ja" : "nej")) won++;
    }
    const members = [...groupBy(all, (r) => r.name)].map(([name, records]) => ({ name, votes: records.length }));
    return {
      code,
      authority: { slug: authority.slug, name: authority.name },
      voteCount: own.length,
      stances: STANCE_ORDER.map((stance) => ({ stance, count: count(all, (r) => r.stance === stance) })),
      unanimity: decided ? percent(unanimous, decided) : null,
      winning: decided ? percent(won, decided) : null,
      rows: own.slice(0, 15).map(({ vote, records }) => ({
        ...this.#history(vote),
        position: STANCE_ORDER.map((s) => [count(records, (r) => r.stance === s), POSITIONS[s]] as const)
          .filter(([n]) => n)
          .map(([n, text]) => `${n} ${text}`)
          .join(" · "),
      })),
      members: members.sort(by((m) => -m.votes, (m) => m.name)).map((m) => m.name),
    };
  }

  // --- The rest --------------------------------------------------------------

  status(): Page.StatusPage {
    const { versions, db } = this.tables;
    const coverage = (meetings: MeetingRow[]): Page.Coverage => ({
      first: meetings.at(-1)?.date ?? null,
      last: meetings[0]?.date ?? null,
      meetings: meetings.length,
    });
    const meetings = [...this.tables.meetings.values()];
    const runs = db
      .prepare(
        `SELECT id, started_at AS startedAt, scope, status, meetings_seen AS meetings, documents_created AS documents,
           versions_created AS versions, failures FROM core_ingestionrun ORDER BY started_at DESC`,
      )
      .all() as unknown as (Page.StatusPage["runs"][number] & { id: number })[];
    return {
      coverage: coverage(meetings),
      authorities: this.tables.authorities.map((a) => ({
        name: a.name,
        ...coverage(meetings.filter((m) => m.authorityId === a.id)),
      })),
      documents: this.tables.documents.size,
      versionsWithText: count(versions, (v) => Boolean(v.hasText)),
      versions: Object.fromEntries([...groupBy(versions, (v) => v.status)].map(([status, rows]) => [status, rows.length])),
      ocr: count(versions, (v) => Boolean(v.ocr)),
      lastRun: runs.find((run) => run.status !== "running") ?? null,
      runs: runs.slice(0, 10),
    };
  }

  options(): Page.Options {
    return {
      authorities: this.tables.authorities.map((a) => ({ ...a, parties: this.parties(a.id) })),
      bodies: this.tables.bodies,
      topics: this.tables.topics,
      years: [...new Set([...this.tables.meetings.values()].map((m) => Number(m.date.slice(0, 4))))],
    };
  }
}
