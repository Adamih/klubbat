// The pages that are written to files. Only the build uses this app; the
// Worker (src/worker/) answers for the rest.

import { Hono } from "hono";
import { ssgParams } from "hono/ssg";
import type { Site } from "../data/site.ts";
import { documentPage, meetingPage, meetingsPage, memberPage, partyPage, settingsPage, statusPage } from "../templates/pages.ts";

export function staticSite(site: Site) {
  const { authorities, documents, meetings } = site.tables;
  const ids = (rows: Map<number, unknown>) => [...rows.keys()].map((id) => ({ id: String(id) }));
  const parties = authorities.flatMap((a) => site.parties(a.id).map((code) => ({ authority: a.slug, code })));

  const app = new Hono();
  app.get("/moter/", (c) => c.html(meetingsPage(site.meetings())));
  app.get("/moter/:id/", ssgParams(ids(meetings)), (c) => c.html(meetingPage(site.meeting(Number(c.req.param("id"))))));
  app.get("/dokument/:id/", ssgParams(ids(documents)), (c) => c.html(documentPage(site.document(Number(c.req.param("id"))))));
  app.get("/ledamot/:authority/:slug/", ssgParams(site.members()), (c) =>
    c.html(memberPage(site.member(c.req.param("authority"), c.req.param("slug")))),
  );
  app.get("/parti/:authority/:code/", ssgParams(parties), (c) =>
    c.html(partyPage(site.party(c.req.param("authority"), c.req.param("code")))),
  );
  app.get("/status/", (c) => c.html(statusPage(site.status())));
  app.get("/installningar/", (c) => c.html(settingsPage()));
  // Every search costs database reads from a daily allowance.
  app.get("/robots.txt", (c) => c.text("User-agent: *\nDisallow: /*?\n"));
  // toSSG reports the error, instead of Hono answering with an error page.
  app.onError((error) => {
    throw error;
  });
  return app;
}
