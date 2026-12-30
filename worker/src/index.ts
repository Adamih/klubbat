// The dynamic parts of the public site: search, the vote and decision lists,
// and the preserved PDFs. All other pages are static files, which Cloudflare
// serves without running this code.

import { findFile, serveFile } from "./files.ts";
import { decisionsPage, selectedAuthority, votesPage } from "./lists.ts";
import { searchPage } from "./search.ts";

export interface Env {
  DB: D1Database;
  ORIGINALS: R2Bucket;
  ASSETS: Fetcher;
}

/** Written by website/publish.py. */
export interface Lookup {
  authorities: string[];
  topics: Record<string, number>;
}

const PAGE_HEADERS = {
  "content-type": "text/html; charset=utf-8",
  "cache-control": "public, max-age=300",
  "x-content-type-options": "nosniff",
  "x-frame-options": "DENY",
  "referrer-policy": "same-origin",
};

function message(status: number, text: string): Response {
  const html = `<!DOCTYPE html><html lang="sv"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Klubbat</title><link rel="stylesheet" href="/static/css/site.css"><main><h1>${text}</h1><p><a href="/">Till sökningen</a></p></main></html>`;
  return new Response(html, { status, headers: { ...PAGE_HEADERS, "cache-control": "no-store" } });
}

async function route(request: Request, env: Env, url: URL): Promise<Response | null> {
  const asset = async (name: string) => {
    const response = await env.ASSETS.fetch(new URL(`/_shell/${name}`, url));
    if (!response.ok) throw new Error(`Missing asset ${name}: ${response.status}`);
    return response;
  };
  const lookup = async () => (await asset("lookup.json")).json<Lookup>();
  const shell = async (name: string) => (await asset(`${name}.txt`)).text();
  const page = (html: string) => new Response(html, { headers: PAGE_HEADERS });
  const params = url.searchParams;

  switch (url.pathname) {
    case "/": {
      const [html, data] = await Promise.all([shell("search"), lookup()]);
      return page(await searchPage(env, html, params, data));
    }
    case "/rostningar/": {
      const data = await lookup();
      const authority = selectedAuthority(params, data);
      return page(await votesPage(env, await shell(authority ? `votes-${authority}` : "votes"), params, data));
    }
    case "/beslut/": {
      const [html, data] = await Promise.all([shell("decisions"), lookup()]);
      return page(await decisionsPage(env, html, params, data));
    }
    case "/rostningar":
    case "/beslut":
      return Response.redirect(`${url.origin}${url.pathname}/${url.search}`, 301);
  }

  const version = /^\/dokument\/version\/(\d{1,15})\/(fil\/)?$/.exec(url.pathname);
  if (version) {
    const id = Number(version[1]);
    if (version[2]) return serveFile(env, request, id);
    const file = await findFile(env, id);
    return file && Response.redirect(`${url.origin}/dokument/${file.document_id}/`, 302);
  }
  return null;
}

export default {
  async fetch(request, env, ctx): Promise<Response> {
    if (request.method !== "GET" && request.method !== "HEAD") {
      return new Response(null, { status: 405, headers: { allow: "GET, HEAD" } });
    }
    const url = new URL(request.url);
    // Repeated searches should not use up the daily database reads. This cache
    // needs a custom domain; on workers.dev it stores nothing.
    const cacheable = request.method === "GET" && !request.headers.has("range") && !url.pathname.endsWith("/fil/");
    try {
      const hit = cacheable && (await caches.default.match(request));
      if (hit) return hit;
      const response = (await route(request, env, url)) ?? message(404, "Sidan finns inte");
      if (cacheable && response.status === 200) ctx.waitUntil(caches.default.put(request, response.clone()));
      return response;
    } catch (error) {
      console.error(error);
      return message(503, "Tjänsten är tillfälligt otillgänglig");
    }
  },
} satisfies ExportedHandler<Env>;
