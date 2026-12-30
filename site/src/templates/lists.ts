// Search, votes and decisions: the pages with a form, filled in by the Worker.

import { html } from "hono/html";
import { DOC_TYPES, label, OUTCOMES, partyLabel, STANCES, truncate, url, VOTE_TYPES } from "../format.ts";
import type { Decision, Options, VoteRow } from "../types.ts";
import { type Html, layout } from "./layout.ts";
import { caseTitle, join, outcomeBadge, partyBadge, protocolPageLink, tagChips, voteChips, voteTypeBadge } from "./parts.ts";

/** What was asked for, by query parameter. Null when not given or unusable. */
export type Chosen = Record<string, string | null>;

type Choice = readonly [value: string | number, text: string];

const select = (title: string, name: string, choices: readonly Choice[], chosen: Chosen) => html`
    <label>${title}
      <select name="${name}">
        <option value="">Alla</option>
        ${choices.map(
          ([value, text]) => html`<option value="${value}"${String(value) === chosen[name] && html` selected`}>${text}</option>
        `,
        )}
      </select>
    </label>`;

const byText = (a: Choice, b: Choice) => (a[1] < b[1] ? -1 : a[1] > b[1] ? 1 : 0);

// --- Page links --------------------------------------------------------------

export interface Paging {
  page: number;
  pageCount: number;
  /** The address of another page of the same list. */
  href: (page: number) => string;
}

const pagination = ({ page, pageCount, href }: Paging) =>
  pageCount > 1 &&
  html`<nav class="pagination" aria-label="Sidor">
  ${page > 1 && html`<a href="${href(page - 1)}" rel="prev">Föregående</a>`}
  <span>Sida ${page} av ${pageCount}</span>
  ${page < pageCount && html`<a href="${href(page + 1)}" rel="next">Nästa</a>`}
</nav>`;

// --- Votes and decisions -----------------------------------------------------

const yearChoices = (options: Options) => options.years.map((year) => [year, String(year)] as const);
const authorityChoices = (options: Options) => options.authorities.map((a) => [a.slug, a.name] as const);

const filterForm = (action: string, filters: Html[]) => html`
<form method="get" action="${action}">
  <fieldset class="filters">
    <legend>Filter</legend>${filters}
  </fieldset>
  <button type="submit">Filtrera</button>
  <a class="reset" href="${action}">Rensa</a>
</form>`;

const voteRow = (vote: VoteRow) => html`
  <li class="vote-row">
    <p class="meta">
      ${vote.meeting && html`<a href="${url.meeting(vote.meeting.id)}">${vote.meeting.date}</a> · ${vote.meeting.authority} · `}${vote.document.title}
    </p>
    <a class="doc-link" href="${url.vote(vote.document.id, vote.id)}">${vote.number !== null && `§${vote.number} · `}${vote.subject || vote.document.title}</a>
    <span class="vote-tally">${vote.tally || "röstlängd saknas"}</span>
    ${voteTypeBadge(vote.type)}
    ${
      vote.strip.length > 0 &&
      html`<p class="stance-strip">
      ${vote.strip.map(
        ({ stance, parties }) => html`
      <span class="stance-group"><strong>${STANCES[stance]}:</strong>
        ${parties.map(({ code, count }) => html`<span class="stance-entry">${partyBadge(code)} ${count}</span>`)}
      </span>`,
      )}
    </p>`
    }
    ${vote.proposition && vote.proposition !== vote.subject && html`<p class="vote-label">${truncate(vote.proposition, 140)}</p>`}
  </li>`;

export function votesPage(
  options: Options,
  chosen: Chosen,
  result: { rows: VoteRow[]; total: number; records: number; paging: Paging },
) {
  const { rows, total, records, paging } = result;
  // Only parties that have voted in the chosen municipality.
  const parties = options.authorities
    .filter((a) => !chosen.kommun || a.slug === chosen.kommun)
    .flatMap((a) => a.parties);
  const partyChoices = [...new Set(parties)].map((code) => [code, partyLabel(code)] as const).sort(byText);
  return layout(
    "Röstningar",
    html`<h1>Röstningar</h1>
<p class="meta">
  ${total} omröstning${total !== 1 && "ar"} i aktuella dokumentversioner · ${records} namngivna röster.
  Namnlistor finns bara där röstlängd förts i protokollet; övriga visar enbart röstantal.
</p>
${filterForm("/rostningar/", [
  select("Kommun", "kommun", authorityChoices(options), chosen),
  select("Parti", "parti", partyChoices, chosen),
  select("Typ", "typ", Object.entries(VOTE_TYPES), chosen),
  select("År", "ar", yearChoices(options), chosen),
])}
<ul class="vote-list">${rows.length ? rows.map(voteRow) : html`<li class="notice">Inga röstningar matchar filtret.</li>`}</ul>
${pagination(paging)}`,
  );
}

function decisionRow(decision: Decision) {
  const { meeting, document } = decision;
  const subject = truncate(decision.title, 100);
  const dnr = decision.dnr && `dnr ${decision.dnr}`;
  const c = decision.case;
  return html`
  <li class="decision-row">
    <p class="meta">
      ${join([
        meeting && html`<a href="${url.meeting(meeting.id)}">${meeting.date}</a> · ${meeting.authority}`,
        decision.number !== null && `§${decision.number}`,
        dnr && c ? html`<a href="${url.case(c.authority, c.dnr)}" title="${caseTitle(c)}">${dnr}</a>` : dnr,
      ])}
    </p>
    ${
      decision.agendaItemId
        ? html`<a class="doc-link" href="${url.agendaItem(decision.agendaItemId)}">${subject}</a>`
        : html`<span class="doc-link">${subject}</span>`
    }
    ${outcomeBadge(decision.outcome)}
    ${voteChips(decision.votes)}
    ${tagChips(decision.tags)}
    <p class="decision-text">${truncate(decision.text, 280)}</p>
    <p class="meta">${join([html`<a href="${url.document(document.id)}">${document.title}</a>`, protocolPageLink(decision)])}</p>
  </li>`;
}

export const decisionsPage = (
  options: Options,
  chosen: Chosen,
  { rows, total, paging }: { rows: Decision[]; total: number; paging: Paging },
) =>
  layout(
    "Beslut",
    html`<h1>Beslut</h1>
<p class="meta">
  ${total} beslut i aktuella dokumentversioner. Besluten är utplockade ur
  protokollens "Beslut"-block per §-ärende — de flesta fattas utan omröstning; röstningar
  länkas där de finns.
</p>
${filterForm("/beslut/", [
  select("Kommun", "kommun", authorityChoices(options), chosen),
  select("Typ", "typ", Object.entries(OUTCOMES), chosen),
  select("År", "ar", yearChoices(options), chosen),
])}
<ul class="decision-list">${rows.length ? rows.map(decisionRow) : html`<li class="notice">Inga beslut matchar filtret.</li>`}</ul>
${pagination(paging)}`,
  );

// --- Search ------------------------------------------------------------------

export interface Hit {
  id: number;
  title: string;
  type: string;
  sourceUrl: string;
  meetings: string;
  /** With the hits marked. */
  snippet: Html;
  page: number | undefined;
}

export type SearchResult = { notice: string } | { hits: Hit[]; total: number; paging: Paging };

const searchHit = (hit: Hit) => html`
  <li class="result">
    <a class="doc-link" href="${url.document(hit.id)}">${hit.title}</a>
    <div class="meta">${join([label(DOC_TYPES, hit.type), hit.meetings, hit.page !== undefined && `s. ${hit.page}`])}</div>
    <p class="snippet">${hit.snippet}</p>
    <div class="links">
      <a href="${hit.sourceUrl}${hit.page && `#page=${hit.page}`}">PDF hos kommunen</a>
    </div>
  </li>`;

function searchResults(result: SearchResult) {
  if ("notice" in result) return html`<p class="notice">${result.notice}</p>`;
  const { hits, total, paging } = result;
  return html`<p class="result-meta">${total} träff(i)ar i dokument — sida ${paging.page} av ${paging.pageCount}</p>
  <ol class="results">${hits.map(searchHit)}
  </ol>
  <div class="pagination">
    ${paging.page > 1 && html`<a href="${paging.href(paging.page - 1)}">Föregående</a>`}
    ${paging.page < paging.pageCount && html`<a href="${paging.href(paging.page + 1)}">Nästa</a>`}
  </div>`;
}

export const searchPage = (options: Options, chosen: Chosen, result: SearchResult) =>
  layout(
    "Sök",
    html`<h1>Sök i möteshandlingar</h1>
<form id="search-form" method="get" action="/"
      hx-get="/" hx-target="#results" hx-select="#results"
      hx-swap="outerHTML" hx-push-url="true" hx-trigger="submit, change">
  <input type="search" name="q" value="${chosen.q}" placeholder="Sökord, &quot;fras&quot; eller prefix*">
  <fieldset class="filters">
    <legend>Filter</legend>
    ${select("Dokumenttyp", "typ", Object.entries(DOC_TYPES), chosen)}
    ${select("Myndighet", "myndighet", options.authorities.map((a) => [a.id, a.name]), chosen)}
    ${select("Organ", "organ", options.bodies.map((b) => [b.id, `${b.name} — ${b.authority}`]), chosen)}
    <label>Från <input type="date" name="fran" value="${chosen.fran}"></label>
    <label>Till <input type="date" name="till" value="${chosen.till}"></label>
    ${select("Ämne", "amne", options.topics.map((t) => [t.slug, t.label]), chosen)}
    <label class="check">Har röstning
      <input type="checkbox" name="rostning" value="1"${chosen.rostning === "1" && html` checked`}>
    </label>
  </fieldset>
  <button type="submit">Sök</button>
  <a class="reset" href="/">Rensa</a>
</form>
<div id="results">
  ${searchResults(result)}
</div>`,
  );
