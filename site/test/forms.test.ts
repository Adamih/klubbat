import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { wordForms } from "../src/worker/forms.ts";
import { vocabulary } from "../src/worker/search.ts";
import { stemWord } from "../src/worker/stem.ts";
import { Site } from "./site.ts";

async function formsIn(text: string, word: string): Promise<string[]> {
  const site = new Site();
  site.addDocument(1, text);
  return (await wordForms([word], vocabulary(site.env.DB)))[0];
}

// Common words from the documents, covering every ending the stemmer removes,
// with the stems given by Snowball's own Python version (snowballstemmer 3.2.1).
test("stems are the same as Snowball's", () => {
  const lines = readFileSync(`${import.meta.dirname}/fixtures/stems.txt`, "utf8").trim().split("\n");
  assert.ok(lines.length > 2000);
  for (const line of lines) {
    const [word, stem] = line.split(" ");
    assert.equal(stemWord(word), stem, word);
  }
});

for (const [same, others] of [
  ["detaljplan detaljplanen detaljplanerna", "detaljplaneprocess"],
  ["skola skolan skolans skolor skolorna", "skolgård"],
  ["bostad bostaden bostäder bostäderna", "bostadskö"],
  ["cykel cykeln cyklar cyklarna", "cykelbana"],
  ["lärare läraren lärarna lärarnas", "lära lärande"],
  ["bil bilen bilar bilarna", "bilaga"],
  ["trygghet tryggheten", "trygg trygga"],
  ["ärende ärendet ärenden ärendena", "ärendelista"],
  ["park parken parker parkerna", "parkering"],
]) {
  test(`every form finds the others: ${same}`, async () => {
    const words = same.split(" ");
    for (const word of words) assert.deepEqual((await formsIn(`${same} ${others}`, word)).toSorted(), words.toSorted());
  });
}

test("words that are not indexed, and numbers, are kept as they are", async () => {
  assert.deepEqual(await formsIn("spårväg 2025 20251", "finnsinte"), ["finnsinte"]);
  assert.deepEqual(await formsIn("spårväg 2025 20251", "2025"), ["2025"]);
});
