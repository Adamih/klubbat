import { html } from "hono/html";

/** The result of html`…`: text that is already safe to put in a page. */
export type Html = ReturnType<typeof html>;

const NAVIGATION = [
  ["/", "Sök"],
  ["/moter/", "Möten"],
  ["/rostningar/", "Röstningar"],
  ["/beslut/", "Beslut"],
  ["/status/", "Status"],
  ["/installningar/", "Inställningar"],
] as const;

export const layout = (title: string, content: Html) => html`<!DOCTYPE html>
<html lang="sv">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>${title}</title>
  <link rel="stylesheet" href="/static/css/site.css">
  <script src="/static/vendor/htmx.min.js" defer></script>
  <script src="/static/js/ai.js" defer></script>
  <script src="/static/js/votes.js" defer></script>
</head>
<body>
<header class="site-header">
  <a class="brand" href="/">Klubbat</a>
  <nav>
    ${NAVIGATION.map(([href, text]) => html`<a href="${href}">${text}</a> `)}
  </nav>
</header>
<main>
${content}
</main>
<footer>
  <p>Möteshandlingar från Uppsala kommun och Stockholms stad (allmänna handlingar,
  källor: uppsala.se och meetingspublic.stockholm.se).
  Varje träff länkar till originaldokumentet hos kommunen, med sidhänvisning.</p>
</footer>
</body>
</html>`;
