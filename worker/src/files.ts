// Preserved original PDFs, stored in R2.

import type { Env } from "./index.ts";

interface StoredFile {
  document_id: number;
  key: string;
}

export function findFile(env: Env, versionId: number): Promise<StoredFile | null> {
  return env.DB.prepare("SELECT document_id, key FROM file WHERE version_id = ?1").bind(versionId).first<StoredFile>();
}

export async function serveFile(env: Env, request: Request, versionId: number): Promise<Response | null> {
  const file = await findFile(env, versionId);
  if (!file) return null;
  const headers = new Headers({
    "content-type": "application/pdf",
    "content-disposition": `inline; filename="dokument-${file.document_id}-v${versionId}.pdf"`,
    "accept-ranges": "bytes",
    "cache-control": "public, max-age=86400",
  });
  if (request.method === "HEAD") {
    const head = await env.ORIGINALS.head(file.key);
    if (!head) return null;
    headers.set("etag", head.httpEtag);
    headers.set("content-length", String(head.size));
    return new Response(null, { headers });
  }

  // A range is only valid for the exact file the browser already has a part of.
  const ifRange = request.headers.get("if-range");
  const wantsRange = /^bytes=(\d+-\d*|-\d+)$/.test(request.headers.get("range") ?? "");
  let object: R2Object | R2ObjectBody | null;
  try {
    object = await env.ORIGINALS.get(file.key, {
      onlyIf: request.headers,
      range: wantsRange && !ifRange ? request.headers : undefined,
    });
  } catch (error) {
    // R2 rejects ranges outside the file.
    const head = wantsRange ? await env.ORIGINALS.head(file.key) : null;
    if (!head) throw error;
    return new Response(null, { status: 416, headers: { "content-range": `bytes */${head.size}` } });
  }
  if (!object) return null;
  headers.set("etag", object.httpEtag);
  if (!("body" in object)) return new Response(null, { status: request.headers.has("if-none-match") ? 304 : 412, headers });
  if (wantsRange && !ifRange && object.range) {
    const first = /^bytes=(\d+)-/.exec(request.headers.get("range")!);
    if (first && Number(first[1]) >= object.size) {
      await object.body.cancel();
      return new Response(null, { status: 416, headers: { "content-range": `bytes */${object.size}` } });
    }
    const range = object.range as { offset?: number; length?: number; suffix?: number };
    const offset = range.offset ?? object.size - (range.suffix ?? object.size);
    const length = range.length ?? object.size - offset;
    headers.set("content-range", `bytes ${offset}-${offset + length - 1}/${object.size}`);
    headers.set("content-length", String(length));
    return new Response(object.body, { status: 206, headers });
  }
  headers.set("content-length", String(object.size));
  return new Response(object.body, { headers });
}
