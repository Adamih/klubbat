// Labels, addresses and text formatting shared by the build and the Worker.

const labels = <T extends Record<string, string>>(map: T) => map;

export const DOC_TYPES = labels({
  kallelse: "Kallelse",
  foredragningslista: "Föredragningslista",
  protokoll: "Protokoll",
  debattprotokoll: "Protokoll med debatt",
  arende: "Ärende",
  bilaga: "Bilaga",
  motion: "Motion",
  interpellation: "Interpellation",
  fraga: "Fråga",
  yttrande: "Yttrande",
  annat: "Övrigt",
});
export const CASE_KINDS = labels({
  motion: "Motion",
  interpellation: "Interpellation",
  fraga: "Fråga",
  arende: "Ärende",
  annat: "Annat",
});
export const OUTCOMES = labels({
  bifall: "Bifall",
  avslag: "Avslag",
  besvarad: "Besvarad",
  avvisning: "Avvisning",
  ateremittera: "Återremittering",
  bordlaggning: "Bordläggning",
  val: "Val/förordnande",
  procedur: "Procedurellt",
  annat: "Annat",
});
export const VOTE_TYPES = labels({
  bifall: "Bifall",
  avslag: "Avslag",
  avvisning: "Avvisning",
  ateremittera: "Återremittering",
  bordlaggning: "Bordläggning",
  val: "Val/förordnande",
  procedur: "Procedurell röstning",
  annat: "Annat",
});
/** In the order they are shown. */
export const STANCES = labels({ ja: "Ja", nej: "Nej", avstar: "Avstår", franvarande: "Frånvarande" });
export type Stance = keyof typeof STANCES;
export const STANCE_ORDER = Object.keys(STANCES) as Stance[];
export const RESERVATION_KINDS = labels({ reservation: "Reservation", yttrande: "Särskilt yttrande" });
export const VERSION_STATUSES = labels({ pending: "Ej bearbetad", processed: "Bearbetad", failed: "Misslyckad" });
export const RUN_STATUSES = labels({
  running: "Pågående",
  success: "Klar",
  partial: "Klar med fel",
  failed: "Misslyckad",
});

const PARTIES: Record<string, string> = {
  S: "Socialdemokraterna",
  V: "Vänsterpartiet",
  MP: "Miljöpartiet",
  C: "Centerpartiet",
  L: "Liberalerna",
  KD: "Kristdemokraterna",
  M: "Moderaterna",
  SD: "Sverigedemokraterna",
};

/** The label for a stored code, or the code itself when it has none. */
export const label = (map: Record<string, string>, code: string) => map[code] ?? code;
export const partyLabel = (code: string) => label(PARTIES, code);
export const partyClass = (code: string) => (code in PARTIES ? `party-${code.toLowerCase()}` : "party-other");

// --- Addresses ---------------------------------------------------------------

export const url = {
  meeting: (id: number) => `/moter/${id}/`,
  document: (id: number) => `/dokument/${id}/`,
  documentPage: (id: number, page: number) => `/dokument/${id}/#page-${page}`,
  vote: (documentId: number, voteId: number) => `/dokument/${documentId}/#vote-${voteId}`,
  agendaItem: (id: number) => `/arende/${id}/`,
  case: (authority: string, dnr: string) => encodeURI(`/arenden/${authority}/${dnr}/`),
  member: (authority: string, name: string) => `/ledamot/${authority}/${slugify(name)}/`,
  party: (authority: string, code: string) => encodeURI(`/parti/${authority}/${code}/`),
  topic: (slug: string) => `/?amne=${slug}`,
};

/** ASCII letters, digits and hyphens: "Åsa Öberg-Ek" becomes "asa-oberg-ek". */
export function slugify(text: string): string {
  return text
    .normalize("NFKD")
    .replace(/[^\x00-\x7f]/g, "")
    .toLowerCase()
    .replace(/[^\w\s-]/g, "")
    .replace(/[-\s]+/g, "-")
    .replace(/^[-_]+|[-_]+$/g, "");
}

/** The stored form of a case number: uppercase, and no spaces except one between
 * a board's letters and the year ("KS 2025/1122"). As in ingest/dnrs.py. */
export function normalizeDnr(raw: string): string {
  return raw.replace(/\s+/g, "").toUpperCase().replace(/^([A-ZÅÄÖ]+)(?=\d)/, "$1 ");
}

// --- Text and numbers --------------------------------------------------------

/** At most max characters, the last one "…" when something was cut. */
export function truncate(text: string, max: number): string {
  const chars = [...text.normalize("NFC")];
  return chars.length <= max ? chars.join("") : `${chars.slice(0, max - 1).join("")}…`;
}

export const decimals = (value: number, digits: number) => value.toFixed(digits).replace(".", ",");

/** A whole percentage; exactly half goes to the even number, as in Python. */
export function percent(part: number, whole: number): number {
  const value = (100 * part) / whole;
  const floor = Math.floor(value);
  return value - floor === 0.5 ? floor + (floor % 2) : Math.round(value);
}

const LOCAL_TIME = new Intl.DateTimeFormat("sv-SE", {
  timeZone: "Europe/Stockholm",
  dateStyle: "short",
  timeStyle: "short",
});

/** "2026-10-14 21:15:34.194115" (UTC, as stored) in Swedish time, to the minute. */
export function localTime(stored: string | null): string {
  return stored ? LOCAL_TIME.format(new Date(`${stored.slice(0, 19).replace(" ", "T")}Z`)) : "";
}

/** Page texts and search snippets, in a form where one can be found in the other:
 * without markdown marks, and with single spaces. */
export const plainText = (text: string) => text.replace(/[*`#]+/g, " ").replace(/\s+/g, " ").trim();

/** Where an agenda item or case is stored in D1: its address, decoded. */
export const detailPath = {
  agendaItem: (id: number) => `/arende/${id}/`,
  case: (authority: string, dnr: string) => `/arenden/${authority}/${normalizeDnr(dnr)}/`,
};
