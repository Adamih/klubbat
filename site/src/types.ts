// What the templates show. Plain JSON: the static pages get these objects from
// SQLite (src/data/), the Worker gets the same objects from D1.

import type { Stance } from "./format.ts";

export interface Link {
  id: number;
  title: string;
}

export interface MeetingRef {
  id: number;
  date: string;
  authority: string;
}

export interface CaseRef {
  authority: string;
  dnr: string;
  title: string;
}

export interface Tag {
  slug: string;
  label: string;
  confidence: number;
}

/** A vote, as far as a link to it goes. */
export interface VoteLink {
  id: number;
  documentId: number;
  yes: number | null;
  no: number | null;
}

export interface Decision {
  number: number | null;
  title: string;
  dnr: string;
  text: string;
  outcome: string;
  page: number | null;
  agendaItemId: number | null;
  document: Link;
  meeting: MeetingRef | null;
  case: CaseRef | null;
  tags: Tag[];
  votes: VoteLink[];
}

export interface Vote {
  id: number;
  documentId: number;
  /** The municipality's slug, for links to parties and members. */
  authority: string;
  type: string;
  number: number | null;
  subject: string;
  agendaItemId: number | null;
  proposition: string;
  decision: string;
  outcome: string;
  page: number | null;
  tally: string;
  margin: number | null;
  parties: { code: string; positions: string[] }[];
  members: { stance: Stance; names: { name: string; party: string }[] }[];
  reservations: { kind: string; parties: string[]; member: string; text: string }[];
  warnings: string[];
}

export interface VoteRow {
  id: number;
  number: number | null;
  subject: string;
  type: string;
  tally: string;
  proposition: string;
  document: Link;
  meeting: MeetingRef | null;
  strip: { stance: Stance; parties: { code: string; count: number }[] }[];
}

export interface DocumentLink extends Link {
  type: string;
  sourceUrl: string;
}

export interface AgendaItemPage {
  title: string;
  number: number | null;
  numberEnd: number | null;
  dnr: string | null;
  meeting: Link & { date: string; body: string; authority: string };
  decisions: Decision[];
  votes: Vote[];
  documents: DocumentLink[];
}

export interface CasePage {
  dnr: string;
  title: string;
  kind: string;
  authority: string;
  documents: DocumentLink[];
  decisions: Decision[];
  votes: Vote[];
}

/** What the filter forms offer. */
export interface Options {
  authorities: { id: number; slug: string; name: string; parties: string[] }[];
  bodies: { id: number; name: string; authority: string }[];
  topics: { id: number; slug: string; label: string }[];
  years: number[];
}

// --- Static pages only -------------------------------------------------------

export interface MeetingItem extends Link {
  date: string;
  body: string;
  authority: string;
}

export interface MeetingPage extends MeetingItem {
  sourceUrl: string;
  agenda: {
    id: number;
    number: number | null;
    numberEnd: number | null;
    title: string;
    dnr: string | null;
    decisions: Decision[];
    votes: VoteLink[];
  }[];
  documents: {
    type: string;
    items: (DocumentLink & {
      item: { number: number | null; numberEnd: number | null } | null;
      firstVoteId: number | null;
      voteCount: number;
    })[];
  }[];
}

export interface DocumentPage extends DocumentLink {
  cases: (CaseRef & { kind: string })[];
  meetings: (Link & { date: string; body: string; item: { number: number | null; title: string } | null })[];
  versions: {
    retrievedAt: string | null;
    sha256: string | null;
    label: string | null;
    status: string;
    ocr: boolean;
    url: string;
  }[];
  votes: Vote[];
  /** Text as HTML, by page when the pages are known. */
  pages: { number: number; html: string }[];
  html: string;
  status: { code: string; error: string } | null;
}

export interface StanceCount {
  stance: Stance;
  count: number;
}

export interface VoteHistoryRow {
  voteId: number;
  date: string | null;
  document: Link;
  subject: string;
}

export interface MemberPage {
  name: string;
  variants: string[];
  authority: { slug: string; name: string };
  party: string | null;
  stances: StanceCount[];
  winning: { percent: number; decided: number } | null;
  deviations: (VoteHistoryRow & { stance: Stance; partyStance: Stance })[];
  rows: (VoteHistoryRow & { stance: Stance; yes: number | null; no: number | null })[];
}

export interface PartyPage {
  code: string;
  authority: { slug: string; name: string };
  voteCount: number;
  stances: StanceCount[];
  unanimity: number | null;
  winning: number | null;
  rows: (VoteHistoryRow & { position: string })[];
  members: string[];
}

export interface Coverage {
  first: string | null;
  last: string | null;
  meetings: number;
}

export interface StatusPage {
  coverage: Coverage;
  authorities: (Coverage & { name: string })[];
  documents: number;
  versionsWithText: number;
  versions: Record<string, number>;
  ocr: number;
  lastRun: { id: number; status: string; startedAt: string; scope: string } | null;
  runs: {
    startedAt: string;
    scope: string;
    status: string;
    meetings: number;
    documents: number;
    versions: number;
    failures: number;
  }[];
}
