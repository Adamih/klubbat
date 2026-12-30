import assert from "node:assert/strict";
import { test } from "node:test";
import { Site } from "./site.ts";

const rows = (html: string) => [...html.matchAll(/class="doc-link" href="\/(?:arende|dokument)\/(\d+)\//g)].map((m) => Number(m[1]));
const range = (from: number, to: number) => Array.from({ length: to - from + 1 }, (_, i) => from + i);

for (const [path, perPage] of [["/beslut/", 50], ["/rostningar/", 20]] as const) {
  const filled = () => {
    const site = new Site();
    for (const id of range(1, perPage * 2 + 1)) {
      const type = id <= perPage + 1 ? "bifall" : "avslag";
      if (path === "/beslut/") site.addDecision(id, { type });
      else site.addVote(id, { type });
    }
    return site;
  };

  test(`${path}: every row is on exactly one page`, async () => {
    const site = filled();
    const pages = await Promise.all([1, 2, 3].map(async (sida) => rows(await site.get(path, { sida }))));
    assert.deepEqual(pages, [range(1, perPage), range(perPage + 1, perPage * 2), [perPage * 2 + 1]]);
  });

  test(`${path}: page links keep the filters`, async () => {
    const site = filled();
    const first = await site.get(path, { typ: "bifall", ar: 2025 });
    assert.match(first, /Sida 1 av 2/);
    assert.match(first, /href="\?typ=bifall&amp;ar=2025&amp;sida=2" rel="next"/);
    assert.doesNotMatch(first, /Föregående/);
    const last = await site.get(path, { typ: "bifall", ar: 2025, sida: 2 });
    assert.deepEqual(rows(last), [perPage + 1]);
    assert.match(last, /href="\?typ=bifall&amp;ar=2025&amp;sida=1" rel="prev"/);
    assert.doesNotMatch(last, /Nästa/);
  });

  test(`${path}: unusable page numbers show the nearest page`, async () => {
    const site = filled();
    for (const [asked, shown] of [["", 1], ["abc", 1], [0, 1], [-3, 1], [99, 3]]) {
      assert.match(await site.get(path, { sida: asked }), new RegExp(`Sida ${shown} av 3`));
    }
  });

  test(`${path}: no page links when everything fits`, async () => {
    assert.doesNotMatch(await filled().get(path, { typ: "avslag" }), /pagination"/);
  });

  test(`${path}: filters, newest first`, async () => {
    const site = new Site();
    const add = (id: number, row: { type: string; date: string; authority: string }) =>
      path === "/beslut/" ? site.addDecision(id, row) : site.addVote(id, row);
    add(1, { type: "bifall", date: "2025-01-27", authority: "uppsala-kommun" });
    add(2, { type: "avslag", date: "2026-01-26", authority: "stockholms-stad" });
    const expected: [Record<string, string | number>, number[]][] = [
      [{}, [2, 1]],
      [{ typ: "bifall" }, [1]],
      [{ ar: 2026 }, [2]],
      [{ kommun: "uppsala-kommun" }, [1]],
      [{ kommun: "uppsala-kommun", ar: 2026 }, []],
      [{ kommun: "finnsinte", ar: "x" }, [2, 1]],
    ];
    for (const [filters, found] of expected) {
      assert.deepEqual(rows(await site.get(path, filters)), found, JSON.stringify(filters));
    }
    assert.match(await site.get(path, { ar: 1999 }), /matchar filtret/);
    assert.match(await site.get(path, { ar: 2025 }), /<option value="2025" selected>/);
  });
}

test("decisions link to their votes, case and page in the protocol", async () => {
  const site = new Site();
  site.addDecision(1);
  const html = await site.get("/beslut/");
  assert.match(html, /href="\/dokument\/101\/#vote-9" title="Röstantal: 40 ja, 41 nej"/);
  assert.match(html, /href="\/arenden\/uppsala-kommun\/KSN-2025-1\/"/);
  assert.match(html, /href="\/dokument\/101\/#page-3"/);
});

test("votes by party", async () => {
  const site = new Site();
  site.addVote(1, { parties: "S,SD" });
  site.addVote(2, { parties: "SD" });
  assert.deepEqual(rows(await site.get("/rostningar/", { parti: "s" })), [1]);
  const html = await site.get("/rostningar/", { kommun: "uppsala-kommun", parti: "S" });
  assert.match(html, /<option value="S" selected>/);
  assert.match(html, /1 omröstning /); // one vote, with 10 named ones
  assert.match(await site.get("/rostningar/"), /2 omröstningar .* 20 namngivna/);
});
