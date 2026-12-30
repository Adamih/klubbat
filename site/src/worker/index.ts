// The parts of the site that are not files: search, the vote and decision lists,
// agenda items and cases. Cloudflare serves the files without running this code.

import { Hono } from "hono";
import { cache } from "hono/cache";
import { appendTrailingSlash } from "hono/trailing-slash";
import { detailPath } from "../format.ts";
import { agendaItemPage, casePage } from "../templates/details.ts";
import { messagePage } from "../templates/pages.ts";
import type { AgendaItemPage, CasePage, Options } from "../types.ts";
import { decisionList, voteList } from "./lists.ts";
import { search } from "./search.ts";

const app = new Hono<{ Bindings: { DB: D1Database } }>();

app.use(async (c, next) => {
  await next();
  c.header("X-Content-Type-Options", "nosniff");
  c.header("X-Frame-Options", "DENY");
  c.header("Referrer-Policy", "same-origin");
});
app.use(appendTrailingSlash());
// Repeated searches should not use up the daily database reads. This cache needs
// a custom domain; on workers.dev it stores nothing. A local site should show
// changes at once.
const cached = cache({ cacheName: "pages", cacheControl: "public, max-age=300", onCacheNotAvailable: false });
app.use((c, next) => (new URL(c.req.url).hostname === "localhost" ? next() : cached(c, next)));

async function options(db: D1Database): Promise<Options> {
  const value = await db.prepare("SELECT value FROM meta WHERE key = 'options'").first<string>("value");
  if (!value) throw new Error("The database has no options");
  return JSON.parse(value);
}

async function detail<T>(db: D1Database, path: string): Promise<T | null> {
  const data = await db.prepare("SELECT data FROM detail WHERE path = ?1").bind(path).first<string>("data");
  return data && JSON.parse(data);
}

const query = (c: { req: { url: string } }) => new URL(c.req.url).searchParams;

app.get("/", async (c) => c.html(await search(c.env.DB, query(c), await options(c.env.DB))));
app.get("/rostningar/", async (c) => c.html(await voteList(c.env.DB, query(c), await options(c.env.DB))));
app.get("/beslut/", async (c) => c.html(await decisionList(c.env.DB, query(c), await options(c.env.DB))));

app.get("/arende/:id{[0-9]{1,15}}/", async (c) => {
  const item = await detail<AgendaItemPage>(c.env.DB, detailPath.agendaItem(Number(c.req.param("id"))));
  return item ? c.html(agendaItemPage(item)) : c.notFound();
});
// Some case numbers contain a slash: "KS 2018/1049".
app.get("/arenden/:authority/:dnr{.+}/", async (c) => {
  const found = await detail<CasePage>(c.env.DB, detailPath.case(c.req.param("authority"), c.req.param("dnr")));
  return found ? c.html(casePage(found)) : c.notFound();
});

// Versions once had pages of their own.
app.get("/dokument/version/:id{[0-9]{1,15}}/", async (c) => {
  const sql = "SELECT id FROM doc WHERE version_id = ?1";
  const document = await c.env.DB.prepare(sql).bind(Number(c.req.param("id"))).first<number>("id");
  return document === null ? c.notFound() : c.redirect(`/dokument/${document}/`);
});

app.notFound((c) => c.html(messagePage("Sidan finns inte"), 404, { "Cache-Control": "no-store" }));
app.onError((error, c) => {
  console.error(error);
  return c.html(messagePage("Tjänsten är tillfälligt otillgänglig"), 503, { "Cache-Control": "no-store" });
});

export default app;
