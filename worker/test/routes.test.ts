import assert from "node:assert/strict";
import { test } from "node:test";
import { Site } from "./site.ts";

test("links to a version lead to its document", async () => {
  const site = new Site();
  site.addDocument(7, "text");
  const response = await site.fetch("/dokument/version/7/");
  assert.equal(response.status, 302);
  assert.equal(response.headers.get("location"), "https://klubbat.test/dokument/107/");
  assert.equal((await site.fetch("/dokument/version/8/")).status, 404);
});

test("addresses without the last slash", async () => {
  const response = await new Site().fetch("/beslut?ar=2025");
  assert.equal(response.status, 301);
  assert.equal(response.headers.get("location"), "https://klubbat.test/beslut/?ar=2025");
});

test("errors", async (t) => {
  const site = new Site();
  assert.equal((await site.fetch("/finns/inte/")).status, 404);
  assert.equal((await site.fetch("/", "POST")).status, 405);
  site.db.close();
  const log = t.mock.method(console, "error", () => {});
  assert.equal((await site.fetch("/beslut/")).status, 503);
  assert.equal(log.mock.callCount(), 1);
});
