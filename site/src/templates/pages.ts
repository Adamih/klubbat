// The pages that are written to files.

import { html, raw } from "hono/html";
import {
  CASE_KINDS,
  DOC_TYPES,
  label,
  localTime,
  partyLabel,
  RUN_STATUSES,
  STANCES,
  truncate,
  url,
  VERSION_STATUSES,
} from "../format.ts";
import type {
  Coverage,
  Decision,
  DocumentPage,
  MeetingItem,
  MeetingPage,
  MemberPage,
  PartyPage,
  StatusPage,
  VoteHistoryRow,
} from "../types.ts";
import { type Html, layout } from "./layout.ts";
import { caseTitle, join, outcomeBadge, partyBadge, range, stanceCounts, voteCard, voteChips } from "./parts.ts";

/** For addresses that lead nowhere, and errors. */
export const messagePage = (message: string) =>
  layout("Klubbat", html`<h1>${message}</h1>
<p><a href="/">Till sökningen</a></p>`);

// --- Meetings ----------------------------------------------------------------

export const meetingsPage = (years: [year: string, meetings: MeetingItem[]][]) =>
  layout(
    "Möten",
    html`<h1>Möten</h1>
${years.map(
  ([year, meetings]) => html`<h2>${year}</h2>
<ul class="meetings">
  ${meetings.map(
    (m) => html`
  <li>
    <a href="${url.meeting(m.id)}">${m.date} — ${m.title}</a>
    <span class="meta">${m.body} · ${m.authority}</span>
  </li>`,
  )}
</ul>`,
)}
${years.length === 0 && html`<p class="notice">Inga möten inlästa ännu. Kör ingetionskommandona först.</p>`}`,
  );

const agendaDecision = (decision: Decision, itemId: number, withTitle: boolean) => html`
    <p class="agenda-decision">
      ${withTitle && html`<strong>${truncate(decision.title, 80)}:</strong>`}
      ${outcomeBadge(decision.outcome)}
      ${truncate(decision.text, 180)}
      <a href="${url.agendaItem(itemId)}">mer</a>
    </p>`;

export const meetingPage = (meeting: MeetingPage) =>
  layout(
    meeting.title,
    html`<h1>${meeting.title}</h1>
<p class="meta">
  ${meeting.body} · ${meeting.authority} · ${meeting.date}<br>
  <a href="${meeting.sourceUrl}">Originalsidan hos källan</a>
</p>

<h2>Ärenden</h2>
${
  meeting.agenda.length
    ? html`<ol class="agenda">
  ${meeting.agenda.map(
    (item) => html`
  <li>
    ${
      item.number !== null
        ? html`<a href="${url.agendaItem(item.id)}">Punkt ${range(item.number, item.numberEnd)}</a>: ${item.title}`
        : html`<a href="${url.agendaItem(item.id)}">${item.title}</a>`
    }
    ${item.dnr && html`<span class="dnr">dnr ${item.dnr}</span>`}
    ${item.decisions.map((decision) => agendaDecision(decision, item.id, item.decisions.length > 1))}
    ${voteChips(item.votes)}
  </li>`,
  )}
</ol>`
    : html`<p class="notice">Inga ärenden registrerade för detta möte.</p>`
}

<h2>Dokument</h2>
${meeting.documents.map(
  ({ type, items }) => html`<h3>${label(DOC_TYPES, type)}</h3>
<ul class="documents">
  ${items.map(
    (d) => html`
  <li>
    <a href="${url.document(d.id)}">${d.title}</a>
    ${d.item && html`<span class="meta">(punkt ${range(d.item.number, d.item.numberEnd)})</span>`}
    ${d.firstVoteId !== null && html`<a class="vote-chip" href="${url.vote(d.id, d.firstVoteId)}">Röstningar (${d.voteCount})</a>`}
    <a href="${d.sourceUrl}">PDF</a>
  </li>`,
  )}
</ul>`,
)}
${meeting.documents.length === 0 && html`<p class="notice">Inga dokument kopplade till detta möte.</p>`}`,
  );

// --- Documents ---------------------------------------------------------------

function documentText(d: DocumentPage) {
  if (d.pages.length) {
    return html`<div class="doc-text">
${d.pages.map(
  (page) => html`<section class="doc-page" id="page-${page.number}">
  <p class="doc-page-meta">s. ${page.number}</p>
  <div class="markdown">${raw(page.html)}</div>
</section>
`,
)}</div>`;
  }
  if (d.html) return html`<article class="doc-text markdown">${raw(d.html)}</article>`;
  if (d.status) {
    return html`<p class="notice">
  Text saknas: aktuell version har statusen ${label(VERSION_STATUSES, d.status.code)}.
  ${d.status.error && `Fel: ${d.status.error}`}
</p>`;
  }
  return html`<p class="notice">Ingen version har hämtats ännu.</p>`;
}

export function documentPage(d: DocumentPage) {
  const type = label(DOC_TYPES, d.type);
  return layout(
    d.title,
    html`<h1>${d.title}</h1>
<p class="meta">${type} · <a href="${d.sourceUrl}">Originalkälla</a></p>
${
  (d.pages.length > 0 || d.html) &&
  html`<section class="ai-summary" data-doc-title="${d.title}" data-doc-type="${type}">
  <h2>Sammanfattning med AI</h2>
  <button type="button" id="ai-summary-button">Sammanfatta</button>
  <p id="ai-summary-status" class="ai-status" hidden></p>
  <div id="ai-summary-output" class="ai-output" hidden></div>
</section>`
}
${
  d.votes.length > 0 &&
  html`<section class="votes" data-doc-title="${d.title}">
  <h2>Röstningar</h2>
  ${d.votes.map((vote, i) => voteCard(vote, i + 1))}
</section>`
}

<h2>Kopplingar</h2>
<ul class="associations">
  ${d.cases.map(
    (c) => html`
  <li>Ärende: <a href="${url.case(c.authority, c.dnr)}">${caseTitle(c)}</a> <span class="meta">dnr ${c.dnr} · ${label(CASE_KINDS, c.kind)}</span></li>`,
  )}
  ${d.meetings.map(
    (m) => html`
  <li>
    <a href="${url.meeting(m.id)}">${m.date} — ${m.title}</a>
    (${m.body})${m.item && ` · §${m.item.number ?? "–"} ${m.item.title}`}
  </li>`,
  )}
  ${d.meetings.length === 0 && html`<li class="notice">Inga möteskopplingar registrerade.</li>`}
</ul>

<h2>Versioner</h2>
<table class="versions">
  <tr><th>Hämtad</th><th>SHA-256</th><th>Revisionslapp</th><th>Status</th><th>OCR</th><th>Filer</th></tr>
  ${d.versions.map(
    (v) => html`
  <tr>
    <td>${localTime(v.retrievedAt)}</td>
    <td><code>${v.sha256?.slice(0, 12) ?? "–"}</code></td>
    <td>${v.label ?? "—"}</td>
    <td>${label(VERSION_STATUSES, v.status)}</td>
    <td>${v.ocr ? "ja" : "nej"}</td>
    <td><a href="${v.url}">PDF</a></td>
  </tr>`,
  )}
</table>

<h2>Text (aktuell version)</h2>
${documentText(d)}`,
  );
}

// --- Members and parties -----------------------------------------------------

const voteHistory = (row: VoteHistoryRow, position: Html) => html`
  <li class="member-vote-row">
    <p class="meta">${row.date} · ${row.document.title}</p>
    <a class="doc-link" href="${url.vote(row.document.id, row.voteId)}">${truncate(row.subject, 90)}</a>
    ${position}
  </li>`;

export function memberPage(member: MemberPage) {
  const { authority, party, winning, deviations, rows } = member;
  return layout(
    `${member.name}, ${authority.name} — röstningar`,
    html`<h1>${member.name}</h1>
<p class="meta">
  ${join([
    authority.name,
    party && html`<a href="${url.party(authority.slug, party)}">${partyBadge(party)} ${partyLabel(party)}</a>`,
    `${rows.length} röstningar`,
    ...stanceCounts(member.stances),
    winning && `på vinnande sida i ${winning.percent} % (${winning.decided} avgjorda)`,
    deviations.length > 0 && `${deviations.length} avvikelser från partilinjen`,
  ])}
</p>
<p class="meta">Historiken matchas på namn i protokollen; ledamöter med samma namn kan inte särskiljas.
${member.variants.length > 1 && `Namnvarianter som slagits samman: ${member.variants.join(", ")}.`}</p>
${
  deviations.length > 0 &&
  html`<h2>Avvikelser från partilinjen</h2>
<ul class="member-votes">
  ${deviations.map((row) =>
    voteHistory(
      row,
      html`<span class="stance-badge stance-${row.stance}">${STANCES[row.stance]}</span>
    <span class="meta">partiet: ${row.partyStance}</span>`,
    ),
  )}
</ul>`
}
<ul class="member-votes">
  ${rows.map((row) =>
    voteHistory(
      row,
      html`<span class="stance-badge stance-${row.stance}">${STANCES[row.stance]}</span>
    ${row.yes !== null && html`<span class="vote-tally">${row.yes}–${row.no}</span>`}`,
    ),
  )}
</ul>`,
  );
}

export function partyPage(party: PartyPage) {
  const { authority, code } = party;
  const name = partyLabel(code);
  return layout(
    `${name} i ${authority.name} — röststatistik`,
    html`<h1>${partyBadge(code)} ${name}</h1>
<p class="meta">
  ${join([
    authority.name,
    `${party.voteCount} omröstningar med partiets ledamöter`,
    ...stanceCounts(party.stances),
    party.unanimity !== null && `enighet i ${party.unanimity} % av röstningarna`,
    party.winning !== null && `på vinnande sida i ${party.winning} %`,
  ])}
</p>
<p class="meta">Statistiken bygger på namngivna röster i aktuella protokollversioner; "på vinnande sida" jämför partiets sida med den sida som fick flest röster.</p>

<h2>Röstningar</h2>
<ul class="member-votes">
  ${party.rows.map((row) => voteHistory(row, html`<span class="party-position">${row.position}</span>`))}
</ul>

<h2>Ledamöter</h2>
<p class="vote-members">
  ${join(party.members.map((member) => html`<a href="${url.member(authority.slug, member)}">${member}</a>`), ", ")}
</p>`,
  );
}

// --- Status and settings -----------------------------------------------------

const period = ({ first, last }: Coverage) => (first ? `${first} – ${last}` : "—");

export const statusPage = (s: StatusPage) =>
  layout(
    "Status",
    html`<h1>Status och täckning</h1>

<table class="status-table">
  <tr><th>Täckning (mötesdatum)</th><td>${period(s.coverage)}</td></tr>
  <tr><th>Möten</th><td>${s.coverage.meetings}</td></tr>
  <tr><th>Dokument</th><td>${s.documents}</td></tr>
  <tr><th>Versioner med text</th><td>${s.versionsWithText}</td></tr>
  <tr><th>Versioner bearbetade / köade / misslyckade</th>
    <td>${s.versions.processed ?? 0} / ${s.versions.pending ?? 0} / ${s.versions.failed ?? 0}</td></tr>
  <tr><th>Versioner med OCR</th><td>${s.ocr}</td></tr>
  <tr><th>Senaste genomförda ingestion</th>
    <td>${
      s.lastRun
        ? `Run ${s.lastRun.id} [${label(RUN_STATUSES, s.lastRun.status)}] ${localTime(s.lastRun.startedAt)} — ${s.lastRun.scope}`
        : "ingen"
    }</td></tr>
</table>

<table class="versions">
  <tr><th>Kommun</th><th>Täckning</th><th>Möten</th></tr>
  ${s.authorities.map((a) => html`<tr><td>${a.name}</td><td>${period(a)}</td><td>${a.meetings}</td></tr>`)}
</table>

<p class="notice">Uppsalas möten 2003–2010 (aldrehandlingar.uppsala.se) ingår inte i denna MVP.</p>

<h2>Senaste ingestionkörningar</h2>
<table class="versions">
  <tr><th>Start</th><th>Scope</th><th>Status</th><th>Möten</th><th>Dok skapade</th><th>Versioner</th><th>Fel</th></tr>
  ${s.runs.map(
    (run) => html`
  <tr>
    <td>${localTime(run.startedAt)}</td>
    <td>${run.scope}</td>
    <td>${label(RUN_STATUSES, run.status)}</td>
    <td>${run.meetings}</td>
    <td>${run.documents}</td>
    <td>${run.versions}</td>
    <td>${run.failures}</td>
  </tr>`,
  )}
</table>`,
  );

export const settingsPage = () =>
  layout(
    "Inställningar — AI",
    html`<h1>Inställningar — AI</h1>
<p class="meta">Modellen anropas direkt från din webbläsare. API-nyckeln lagras endast här i
webbläsaren (localStorage) och skickas aldrig till denna server.</p>

<form id="ai-settings-form" class="ai-form">
  <label>Bas-URL
    <input id="ai-base-url" type="url" placeholder="https://openrouter.ai/api/v1" required>
  </label>
  <label>API-nyckel
    <input id="ai-api-key" type="password" placeholder="sk-or-…" autocomplete="off">
  </label>
  <label>Modell
    <input id="ai-model" type="text" placeholder="anthropic/claude-sonnet-4" required>
  </label>
  <div class="ai-actions">
    <button type="submit">Spara</button>
    <button type="button" id="ai-test-button" class="secondary">Testa anslutning</button>
    <button type="button" id="ai-clear-button" class="secondary">Rensa</button>
  </div>
</form>
<p id="ai-settings-status" class="ai-status" hidden></p>

<h2>Så fungerar det</h2>
<ul>
  <li><strong>Bas-URL</strong> är API-roten utan <code>/chat/completions</code>. För OpenRouter:
    <code>https://openrouter.ai/api/v1</code>. Även andra endpoint:er som talar Chat
    Completions-format fungerar (t.ex. lokal Ollama: <code>http://localhost:11434/v1</code>).</li>
  <li><strong>Modell</strong> anges i leverantörens format, t.ex.
    <code>anthropic/claude-sonnet-4</code> hos OpenRouter.</li>
  <li><strong>API-nyckel</strong> kan lämnas tomt för endpoint:er som inte kräver autentisering
    (t.ex. lokal Ollama).</li>
  <li>Endpointen måste tillåta anrop direkt från webbläsaren (CORS). OpenRouter gör det; lokal
    Ollama kräver att <code>OLLAMA_ORIGINS</code> är satt.</li>
  <li>Den text som sammanfattas (dokumentets innehåll) skickas till modellens leverantör och
    behandlas enligt deras villkor.</li>
</ul>`,
  );
