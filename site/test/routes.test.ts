import assert from "node:assert/strict";
import { test } from "node:test";
import { AGENDA_ITEM, CASE, Site } from "./site.ts";

test("agenda items", async () => {
  const site = new Site();
  site.addDetail("/arende/7/", AGENDA_ITEM);
  const html = await site.get("/arende/7/");
  assert.match(html, /<h1>[^<]*Ny skola/);
  assert.match(html, /Kommunfullmäktige beslutar att bifalla förslaget/);
  assert.match(html, /säkerhet 0,75/);
  assert.equal((await site.fetch("/arende/8/")).status, 404);
  assert.equal((await site.fetch("/arende/sju/")).status, 404);
});

test("cases are found however their number is written", async () => {
  const site = new Site();
  site.addDetail("/arenden/stockholms-stad/KS 2018/1049/", CASE);
  for (const dnr of ["KS%202018/1049", "KS%202018%2F1049", "KS2018/1049", "ks%202018/1049"]) {
    const response = await site.fetch(`/arenden/stockholms-stad/${dnr}/`);
    assert.equal(response.status, 200, dnr);
    assert.match(await response.text(), /KS 2018\/1049/);
  }
  assert.equal((await site.fetch("/arenden/uppsala-kommun/KS%202018/1049/")).status, 404);
});

test("text from the documents is escaped", async () => {
  const site = new Site();
  site.addDetail("/arende/7/", { ...AGENDA_ITEM, title: `<script>"&'` });
  const html = await site.get("/arende/7/");
  assert.doesNotMatch(html, /<script>"/);
  assert.match(html, /&lt;script&gt;&quot;&amp;&#39;/);
});

test("links to a version lead to its document", async () => {
  const site = new Site();
  site.addDocument(7, "text");
  const response = await site.fetch("/dokument/version/7/");
  assert.equal(response.status, 302);
  assert.equal(response.headers.get("location"), "/dokument/107/");
  assert.equal((await site.fetch("/dokument/version/8/")).status, 404);
});

test("addresses without the last slash", async () => {
  const response = await new Site().fetch("/beslut?ar=2025");
  assert.equal(response.status, 301);
  assert.equal(response.headers.get("location"), "http://localhost/beslut/?ar=2025");
});

test("every answer has the security headers", async () => {
  for (const path of ["/", "/finns/inte/"]) {
    const { headers } = await new Site().fetch(path);
    assert.equal(headers.get("x-frame-options"), "DENY", path);
    assert.equal(headers.get("x-content-type-options"), "nosniff", path);
  }
});

test("errors look like the rest of the site", async (t) => {
  const site = new Site();
  const missing = await site.fetch("/finns/inte/");
  assert.equal(missing.status, 404);
  assert.match(await missing.text(), /<nav[^]*Sidan finns inte/);

  site.db.close();
  const log = t.mock.method(console, "error", () => {});
  const failed = await site.fetch("/beslut/");
  assert.equal(failed.status, 503);
  assert.equal(failed.headers.get("cache-control"), "no-store");
  assert.match(await failed.text(), /<nav[^]*tillfälligt otillgänglig/);
  assert.equal(log.mock.callCount(), 1);
});
