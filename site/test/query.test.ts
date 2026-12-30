import assert from "node:assert/strict";
import { test } from "node:test";
import { buildMatchQuery } from "../src/worker/query.ts";

const FORMS: Record<string, string[]> = { skola: ["skola", "skolan"] };
const build = (input: string) => buildMatchQuery(input, async (words) => words.map((word) => FORMS[word] ?? [word]));

for (const [name, input, expected] of [
  ["all words must match", "spårväg Stenhagen", "spårväg AND Stenhagen"],
  ["a word is searched in all its forms", "skola Gränby", '("skola" OR "skolan") AND Gränby'],
  ["phrases and prefixes are matched as written", '"skola" skola*', '"skola" AND skola*'],
  ["a phrase is kept together", '"plan B för spårvägen"', '"plan B för spårvägen"'],
  ["search operators are neutralized", "text: NEAR((a,b)) AND", "text AND a AND b"],
  ["a star after a phrase means nothing", 'cola* OR "x"*', '"x" AND cola*'],
  ["repeated words count once", "budget Budget", "budget"],
  ["åäö are kept", "GRÄNBY", "GRÄNBY"],
  ["nothing to search for", '!!! "" ', ""],
]) {
  test(name, async () => assert.equal(await build(input), expected));
}

test("long input is cut off", async () => {
  assert.equal(await build("x".repeat(300)), "x".repeat(200));
});
