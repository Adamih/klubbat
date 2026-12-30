// Agenda items and cases, shown by the Worker.

import { html } from "hono/html";
import { CASE_KINDS, label, truncate, url } from "../format.ts";
import type { AgendaItemPage, CasePage, Decision } from "../types.ts";
import { layout } from "./layout.ts";
import { caseTitle, documentList, join, outcomeBadge, protocolPageLink, range, tagChips, voteCard } from "./parts.ts";

const decisionText = (decision: Decision) => html`<p class="decision-entry-text">
    ${outcomeBadge(decision.outcome)}
    ${decision.text}
  </p>`;

const itemDecision = (decision: Decision) => html`
<div class="decision-entry">
  ${decision.number && html`<p class="meta">Protokollet §${decision.number} · ${decision.title}</p>`}
  ${decisionText(decision)}
  ${decision.dnr && html`<p class="meta">dnr ${decision.dnr}</p>`}
  ${
    decision.case &&
    html`<p class="meta">Ärendet: <a href="${url.case(decision.case.authority, decision.case.dnr)}">${caseTitle(decision.case)}</a></p>`
  }
  <p class="meta">${join([
    html`<a href="${url.document(decision.document.id)}">${truncate(decision.document.title, 80)}</a>`,
    protocolPageLink(decision),
  ])}</p>
  ${tagChips(decision.tags)}
</div>`;

export function agendaItemPage(item: AgendaItemPage) {
  const { meeting } = item;
  return layout(
    `${item.title} — ${meeting.date}`,
    html`<h1>${item.number !== null && `Punkt ${range(item.number, item.numberEnd)} · `}${item.title}</h1>
<p class="meta">
  <a href="${url.meeting(meeting.id)}">${meeting.date} — ${meeting.title}</a>
  · ${meeting.body} (${meeting.authority})${item.dnr && ` · dnr ${item.dnr}`}
</p>
${
  item.decisions.length
    ? html`<h2>Beslut</h2>${item.decisions.map(itemDecision)}`
    : html`<p class="notice">Inget beslut är utplockat för detta ärende.</p>`
}
${
  item.votes.length > 0 &&
  html`<h2>Röstningar</h2>
<section class="votes" data-doc-title="${meeting.title}">
  ${item.votes.map((vote, i) => voteCard(vote, i + 1, false))}
</section>`
}
<h2>Dokument</h2>
${item.documents.length ? documentList(item.documents) : html`<p class="notice">Inga dokument är kopplade till detta ärende.</p>`}`,
  );
}

function caseDecision(decision: Decision) {
  const title = truncate(decision.title, 80);
  return html`
<div class="decision-entry">
  <p class="meta">
    ${join([
      decision.meeting && html`<a href="${url.meeting(decision.meeting.id)}">${decision.meeting.date}</a>`,
      decision.number !== null && `§${decision.number}`,
    ])}
    ${decision.agendaItemId ? html`<a href="${url.agendaItem(decision.agendaItemId)}">${title}</a>` : title}
    · <a href="${url.document(decision.document.id)}">${truncate(decision.document.title, 60)}</a>
  </p>
  ${decisionText(decision)}
  ${tagChips(decision.tags)}
  ${decision.page !== null && html`<p class="vote-source">${protocolPageLink(decision)}</p>`}
</div>`;
}

export function casePage(c: CasePage) {
  const title = c.title || c.dnr;
  return layout(
    `${title} — ärende`,
    html`<h1>${title}</h1>
<p class="meta">${label(CASE_KINDS, c.kind)} · ${c.authority} · dnr <code>${c.dnr}</code></p>
<p class="meta">Ärendet samlar dokumenten, besluten och röstningarna som hör till samma diarienummer.</p>

<h2>Dokument</h2>
${c.documents.length ? documentList(c.documents) : html`<p class="notice">Inga dokument med detta diarienummer är inhämtade.</p>`}

<h2>Beslut</h2>
${
  c.decisions.length
    ? c.decisions.map(caseDecision)
    : html`<p class="notice">Inga beslut för detta diarienummer har utplockats ur protokollen.</p>`
}
${
  c.votes.length > 0 &&
  html`<h2>Röstningar</h2>
<section class="votes" data-doc-title="${title}">
  ${c.votes.map((vote, i) => voteCard(vote, i + 1))}
</section>`
}`,
  );
}
