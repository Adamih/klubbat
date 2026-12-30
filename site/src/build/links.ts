// Finds links between the site's own pages that lead nowhere.

import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { detailPath } from "../format.ts";
import type { Site } from "../data/site.ts";
import { agendaItemPage, casePage } from "../templates/details.ts";
import { filesIn } from "./assets.ts";

/** Answered by the Worker, whatever the query. */
const WORKER_PAGES = new Set(["/", "/rostningar/", "/beslut/"]);
const LINK = /(?:href|src)="(\/[^"?#]*)/g;

/** "address on page" for each link that leads nowhere. out: the built files. */
export async function deadLinks(site: Site, out: string): Promise<string[]> {
  const slugs = new Map(site.tables.authorities.map((a) => [a.id, a.slug]));
  const items = [...site.tables.agenda.keys()].map((id) => [detailPath.agendaItem(id), () => agendaItemPage(site.agendaItem(id))] as const);
  const cases = site.tables.cases.map((c) => [detailPath.case(slugs.get(c.authorityId)!, c.dnr), () => casePage(site.case(c))] as const);
  const known = new Map<string, boolean>([...WORKER_PAGES, ...items.map(([at]) => at), ...cases.map(([at]) => at)].map((at) => [at, true]));
  const leadsSomewhere = (address: string) =>
    known.getOrInsertComputed(address, () => existsSync(path.join(out, address, address.endsWith("/") ? "index.html" : "")));

  const dead = new Set<string>();
  const check = (page: string, source: string) => {
    for (const [, link] of source.matchAll(LINK)) {
      const address = decodeURI(link);
      if (!leadsSomewhere(address)) dead.add(`${address} on ${page}`);
    }
  };
  for (const [address, render] of [...items, ...cases]) check(address, String(render()));
  for (const file of await filesIn(out)) if (file.endsWith(".html")) check(`/${file}`, readFileSync(path.join(out, file), "utf8"));
  return [...dead];
}
