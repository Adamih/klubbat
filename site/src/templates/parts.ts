// Pieces that several pages share.

import { html } from "hono/html";
import {
  DOC_TYPES,
  decimals,
  label,
  OUTCOMES,
  partyClass,
  partyLabel,
  RESERVATION_KINDS,
  STANCES,
  truncate,
  url,
  VOTE_TYPES,
} from "../format.ts";
import type { CaseRef, Decision, DocumentLink, StanceCount, Tag, Vote, VoteLink } from "../types.ts";
import type { Html } from "./layout.ts";

/** Put separator between the parts that are there. */
export function join(parts: (Html | string | false | null | undefined)[], separator = " · ") {
  return parts.filter(Boolean).map((part, i) => (i ? html`${separator}${part}` : part));
}

export const range = (from: number | null, to: number | null) => `${from ?? "–"}${to ? `–${to}` : ""}`;

export const caseTitle = (c: CaseRef) => c.title || c.dnr;

const typeBadge = (code: string, labels: Record<string, string>) =>
  code !== "annat" && html`<span class="vote-type vote-type-${code}">${label(labels, code)}</span>`;
export const outcomeBadge = (outcome: string) => typeBadge(outcome, OUTCOMES);
export const voteTypeBadge = (type: string) => typeBadge(type, VOTE_TYPES);

export const partyBadge = (code: string) => html`<span class="party ${partyClass(code)}">${code}</span>`;

export const tagChips = (tags: Tag[]) =>
  tags.map(
    (tag) => html`
    <a class="topic-chip topic-${tag.slug}" href="${url.topic(tag.slug)}" title="${tag.label} · säkerhet ${decimals(tag.confidence, 2)}">${tag.label}</a>`,
  );

export const voteChips = (votes: VoteLink[]) =>
  votes.map((vote) => {
    const title = vote.yes !== null && html` title="Röstantal: ${vote.yes} ja, ${vote.no ?? "okänt antal"} nej"`;
    return html`
    <a class="vote-chip" href="${url.vote(vote.documentId, vote.id)}"${title}>Omröstning</a>`;
  });

export const protocolPageLink = (decision: Decision) =>
  decision.page !== null &&
  html`<a href="${url.documentPage(decision.document.id, decision.page)}">Visa i protokollet (s. ${decision.page})</a>`;

export const stanceCounts = (counts: StanceCount[]) =>
  counts.filter(({ count }) => count).map(({ stance, count }) => `${count} ${STANCES[stance].toLowerCase()}`);

export const documentList = (documents: DocumentLink[]) => html`
<ul class="documents">
  ${documents.map(
    (d) => html`
  <li>
    <a href="${url.document(d.id)}">${d.title}</a>
    <span class="meta">(${label(DOC_TYPES, d.type)})</span>
    <a href="${d.sourceUrl}">PDF</a>
  </li>`,
  )}
</ul>`;

/** withSubject: name the agenda item, unless the page is about it. */
export function voteCard(vote: Vote, position: number, withSubject = true) {
  const { authority } = vote;
  const badge = voteTypeBadge(vote.type);
  return html`
<details class="vote" id="vote-${vote.id}">
  <summary>
    <span class="vote-number">#${position}</span>
    ${badge}
    <span class="vote-tally">${vote.tally || "röstlängd saknas"}</span>
    <span class="vote-label">${truncate(vote.subject || vote.proposition || "Röstning", 80)}</span>
  </summary>
  <div class="vote-body">
    ${
      withSubject &&
      vote.subject &&
      html`<p class="vote-agenda">${vote.number !== null && `§${vote.number} · `}${
        vote.agendaItemId ? html`<a href="${url.agendaItem(vote.agendaItemId)}">${vote.subject}</a>` : vote.subject
      }</p>`
    }
    ${vote.proposition && html`<p class="vote-proposition"><strong>Omröstningsproposition:</strong> ${vote.proposition}</p>`}
    ${
      (badge || vote.decision || vote.margin !== null) &&
      html`<p class="vote-decision">
      ${badge}
      ${vote.decision && html`<strong>Beslut:</strong> ${vote.decision}`}
      ${vote.margin !== null && html`<span class="vote-margin">marginal ${vote.margin} röster</span>`}
    </p>`
    }
    ${vote.outcome && html`<p class="vote-outcome">${vote.outcome}</p>`}
    ${
      vote.parties.length > 0 &&
      html`<div class="party-positions">
      ${vote.parties.map(
        ({ code, positions }) => html`
      <span class="party-position"><a href="${url.party(authority, code)}"><span class="party ${partyClass(code)}" title="${partyLabel(code)}">${code}</span></a> ${positions.join(" · ")}</span>`,
      )}
    </div>`
    }
    ${vote.members.map(
      ({ stance, names }) => html`
    <p class="vote-members">
      <strong>${STANCES[stance]}</strong>
      ${join(names.map(({ name, party }) => html`<a href="${url.member(authority, name)}">${name}</a> (${party})`), ", ")}
    </p>`,
    )}
    ${
      vote.reservations.length > 0 &&
      html`<div class="vote-reservations">
      <h4>Reservationer och särskilda yttranden</h4>
      ${vote.reservations.map(
        (r) => html`
      <div class="vote-reservation">
        <p class="vote-reservation-meta">
          <span class="vote-reservation-kind">${label(RESERVATION_KINDS, r.kind)}</span>
          ${r.parties.map((code) => html`${partyBadge(code)} `)}
          ${r.member}
        </p>
        <p class="vote-reservation-text">${r.text}</p>
      </div>`,
      )}
    </div>`
    }
    ${vote.warnings.map((warning) => html`<p class="notice">OBS: ${warning}</p>`)}
    ${
      vote.page !== null &&
      html`<p class="vote-source"><a href="${url.documentPage(vote.documentId, vote.page)}">Visa i text (s. ${vote.page})</a></p>`
    }
    <div class="ai-vote">
      <button type="button" class="ai-vote-button">Förklara röstningen</button>
      <p class="ai-status" hidden></p>
      <div class="ai-output" hidden></div>
    </div>
  </div>
</details>`;
}
