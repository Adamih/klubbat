import assert from "node:assert/strict";
import { test } from "node:test";
import { highlight } from "../src/worker/search.ts";
import { Site } from "./site.ts";

const hits = (html: string) => [...html.matchAll(/class="doc-link" href="\/dokument\/(\d+)\/"/g)].map((m) => Number(m[1]) - 100);

test("a search finds and marks other forms of the word", async () => {
  const site = new Site();
  site.addDocument(1, "Kommunfullmäktige antar detaljplanerna för Gränby.");
  assert.match(await site.get("/", { q: "detaljplanen Gränby" }), /<mark>detaljplanerna<\/mark>/);
  assert.match(await site.get("/", { q: '"detaljplanen"' }), /Inga träffar för ”&quot;detaljplanen&quot;”/);
});

test("filters", async () => {
  const site = new Site();
  site.addDocument(1, "Spårvägen", { type: "protokoll", authority: 1, date: "2025-01-27", votes: true, topic: 1 });
  site.addDocument(2, "Spårvägen", { type: "motion", authority: 2, date: "2026-02-01", topic: 2 });
  const search = async (filters: Record<string, string | number>) =>
    hits(await site.get("/", { q: "Spårvägen", ...filters })).toSorted();
  const expected: [Record<string, string | number>, number[]][] = [
    [{}, [1, 2]],
    [{ typ: "motion" }, [2]],
    [{ typ: "kallelse" }, []],
    [{ myndighet: 1 }, [1]],
    [{ organ: 2 }, [2]],
    [{ fran: "2025-01-28" }, [2]],
    [{ till: "2025-01-27" }, [1]],
    [{ fran: "2025-01-27", till: "2026-02-01" }, [1, 2]],
    [{ rostning: 1 }, [1]],
    [{ rostning: 0 }, [1, 2]],
    [{ amne: "skola" }, [1]],
    [{ amne: "trafik", myndighet: 1 }, []],
    // Values that make no sense are ignored.
    [{ myndighet: "x", fran: "2025-13-45", amne: "finnsinte" }, [1, 2]],
  ];
  for (const [filters, found] of expected) assert.deepEqual(await search(filters), found, JSON.stringify(filters));
});

test("the form shows what was searched for", async () => {
  const html = await new Site().get("/", { q: 'a"b', typ: "motion", myndighet: 2, fran: "2025-01-01", till: "x", amne: "skola", rostning: 1 });
  assert.match(html, /name="q" value="a&quot;b"/);
  assert.match(html, /<option value="motion" selected>/);
  assert.match(html, /<select name="myndighet">[^]*?<option value="2" selected>[^]*?<select name="organ">/);
  assert.match(html, /name="fran" value="2025-01-01"/);
  assert.match(html, /name="till" value=""/);
  assert.match(html, /<option value="skola" selected>/);
  assert.match(html, /name="rostning" value="1" checked>/);
});

test("titles weigh more than text", async () => {
  const site = new Site();
  site.addDocument(1, "badhus och annat");
  site.addDocument(2, "något helt annat här", { title: "Motion om badhus" });
  assert.deepEqual(hits(await site.get("/", { q: "badhus" })), [2, 1]);
  assert.match(await site.get("/", { q: "motion" }), />1 träff i dokument/);
});

test("a hit links to its page in the municipality's PDF", async () => {
  const sentence = "Kommunfullmäktige beslutar att bygga ett nytt badhus i Gränby under nästa år.";
  const site = new Site();
  site.addDocument(1, sentence, { pages: ["Inledning.", sentence], url: "https://example.se/a.pdf?a=1&b=2" });
  const html = await site.get("/", { q: "badhus" });
  assert.match(html, /href="https:\/\/example.se\/a.pdf\?a=1&amp;b=2#page=2"/);
  assert.match(html, / · s\. 2</);
});

test("results are paged, and links keep the search", async () => {
  const site = new Site();
  for (let i = 1; i <= 45; i++) site.addDocument(i, "budget");
  const pages = await Promise.all([1, 2, 3].map((sida) => site.get("/", { q: "budget", typ: "protokoll", sida })));
  assert.deepEqual(pages.map((html) => hits(html).length), [20, 20, 5]);
  assert.equal(new Set(pages.flatMap(hits)).size, 45);
  assert.match(pages[1], /45 träffar i dokument — sida 2 av 3/);
  assert.match(pages[1], /href="\?q=budget&amp;typ=protokoll&amp;sida=1" rel="prev">Föregående/);
  assert.match(pages[1], /href="\?q=budget&amp;typ=protokoll&amp;sida=3" rel="next">Nästa/);
  assert.match(pages[1], /<nav class="pagination" aria-label="Sidor">/);
  assert.match(await site.get("/", { q: "budget", sida: 999 }), /Sida 3 av 3/);
  for (const sida of ["x", -3, 0]) assert.match(await site.get("/", { q: "budget", sida }), /Sida 1 av 3/);
});

test("searches without words, and none at all", async () => {
  const site = new Site();
  assert.match(await site.get("/"), /Ange sökord/);
  assert.match(await site.get("/", { q: "!!!" }), /inga sökbara ord/);
  assert.match(await site.get("/", { q: "<b>x</b>" }), /Inga träffar för ”&lt;b&gt;x&lt;\/b&gt;”/);
});

test("snippets lose their markdown and are escaped", () => {
  const html = highlight("**Protokoll**\n\n# Beslut\n\nAtt <i>⟦beslutar⟧</i> bifalla.");
  assert.equal(String(html), "Protokoll\nBeslut\n\nAtt &lt;i&gt;<mark>beslutar</mark>&lt;/i&gt; bifalla.");
});
