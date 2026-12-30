// Swedish word forms: expand search words to the inflections in the index.
//
// The index keeps the exact words, so snippets, phrases and page references are
// unaffected. When searching, a word is replaced by every indexed term that
// shares a stem with it (detaljplan -> detaljplanen, detaljplaner, ...).
// Compounds (detaljplaneprocess) are different words; users reach them with a
// trailing *.
//
// Snowball does the stemming, with corrections for where it joins too much
// (lärare/lära, trygghet/trygg) or too little (skola/skolan, bostad/bostäder).

import { stemWord } from "./stem.ts";

const MIN_STEM_CHARS = 3;
/** Stemming removes at most 13 letters (heterna + a double consonant + lig,
 * after -ns), so a term longer than its prefix by more is another word. */
export const MAX_ENDING_CHARS = 14;
const SINGULAR = "(?:|s|n|ns|en|ens)";
const PLURAL = "(?:ar|ars|arna|arnas|er|ers|erna|ernas)";

// Nouns whose stem itself changes in the plural. Matched at the end of the word,
// so compounds follow along (innerstad/innerstäder).
const CHANGING_STEMS = (
  [
    ["stad", "städ"],
    ["strand", "stränd"],
    ["bok", "böck"],
    ["cykel", "cykl"],
    ["regel", "regl"],
  ] as const
).map(([singular, plural]) => ({
  singular,
  plural,
  pattern: new RegExp(`^(.*)(?:${singular}${SINGULAR}|${plural}${PLURAL})$`, "su"),
}));

// Endings Snowball cuts too deep (trygghet -> trygg, lärare -> lär) or treats
// differently from form to form (ärende/ärendet).
const DERIVED =
  /^(?:(.{2,}het)(?:s|en|ens|er|ers|erna|ernas)?|(.{2,}[ae]nd)(?:e|es|et|ets|en|ens|ena|enas)|(.{2,}are)(?:s|n|ns)?)$/su;
const AGENT_PLURAL = /^(.{2,}ar)nas?$/su;
const DEFINITE_AN = /^(.{2,}a)ns?$/su;

/** The index's term list. Both calls take many keys to save round trips. */
export interface Vocabulary {
  /** Which of these terms are indexed. */
  existing(terms: string[]): Promise<Set<string>>;
  /** For each prefix, the indexed terms that start with it and are at most
   * MAX_ENDING_CHARS longer. */
  startingWith(prefixes: string[]): Promise<string[][]>;
}

/** The terms stem() may ask isIndexed about for this word. */
export function lookupsFor(word: string): string[] {
  const agent = AGENT_PLURAL.exec(word);
  const definite = DEFINITE_AN.exec(word);
  return [...(definite ? [definite[1]] : []), ...(agent ? [agent[1] + "e"] : [])];
}

/** The stem shared by all forms of a word. */
export function stem(word: string, isIndexed: (term: string) => boolean): string {
  for (const { singular, plural, pattern } of CHANGING_STEMS) {
    // Most words contain neither; skip the slower pattern for them.
    if (!word.includes(singular) && !word.includes(plural)) continue;
    const match = pattern.exec(word);
    if (match) return match[1] + singular;
  }
  const derived = DERIVED.exec(word);
  if (derived) return derived[1] ?? derived[2] ?? derived[3];
  const definite = DEFINITE_AN.exec(word);
  // skolan is a form of skola, but detaljplan is not a form of "detaljpla".
  if (definite && isIndexed(definite[1])) return stemWord(definite[1]);
  const agent = AGENT_PLURAL.exec(word);
  // lärarna belongs to lärare; bilarna has no "bilare" and stays with bil.
  if (agent && isIndexed(agent[1] + "e")) return agent[1] + "e";
  return stemWord(word);
}

/** Prefixes that together cover every form of the stem. */
function scanPrefixes(stemmed: string): string[] {
  const prefixes = [stemmed.endsWith("are") ? stemmed.slice(0, -1) : stemmed];
  for (const { singular, plural } of CHANGING_STEMS) {
    if (stemmed.endsWith(singular)) prefixes.push(stemmed.slice(0, -singular.length) + plural);
  }
  return prefixes;
}

/** Order by code point, like Python and SQLite. */
function byCodePoint(a: string, b: string): number {
  const x = [...a];
  const y = [...b];
  for (let i = 0; i < Math.min(x.length, y.length); i++) {
    if (x[i] !== y[i]) return x[i].codePointAt(0)! - y[i].codePointAt(0)!;
  }
  return x.length - y.length;
}

/** For each word: the word itself followed by its other indexed forms. */
export async function wordForms(input: string[], vocabulary: Vocabulary): Promise<string[][]> {
  const words = input.map((word) => word.toLowerCase());
  const alphabetic = words.filter((word) => /^\p{L}+$/u.test(word));
  const indexed = new Set<string>();
  const isIndexed = (term: string) => indexed.has(term);
  const learn = async (terms: string[]) => {
    if (terms.length) for (const term of await vocabulary.existing([...new Set(terms)])) indexed.add(term);
  };

  await learn(alphabetic.flatMap(lookupsFor));
  const stems = new Map(alphabetic.map((word) => [word, stem(word, isIndexed)]));
  const prefixes = new Map<string, string[]>();
  for (const s of stems.values()) if ([...s].length >= MIN_STEM_CHARS) prefixes.set(s, scanPrefixes(s));

  const flat = [...new Set([...prefixes.values()].flat())];
  const scans = flat.length ? await vocabulary.startingWith(flat) : [];
  const candidates = new Map(flat.map((prefix, i) => [prefix, scans[i]]));
  for (const terms of scans) for (const term of terms) indexed.add(term);
  await learn(scans.flat().flatMap(lookupsFor).filter((term) => !indexed.has(term)));

  return words.map((word) => {
    const s = stems.get(word);
    if (s === undefined || !prefixes.has(s)) return [word];
    const forms = new Set(prefixes.get(s)!.flatMap((prefix) => candidates.get(prefix)!));
    return [word, ...[...forms].filter((term) => term !== word && stem(term, isIndexed) === s).sort(byCodePoint)];
  });
}
