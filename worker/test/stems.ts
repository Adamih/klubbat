// Print the stem of every indexed word: [words] on stdin, [stems] on stdout.
import { readFileSync } from "node:fs";
import { stem } from "../src/forms.ts";
import { stemWord } from "../src/stem.ts";

const words: string[] = JSON.parse(readFileSync(0, "utf8"));
const indexed = new Set(words);
console.log(JSON.stringify(words.map((word) => [stemWord(word), stem(word, (term) => indexed.has(term))])));
