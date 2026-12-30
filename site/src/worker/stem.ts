// Snowball's Swedish stemmer, matching snowballstemmer 3.2.1 (swedish.sbl).

const VOWELS = "aeiouyäåö";
const S_ENDING = "bcdfghjklmnoprtvy";
const OST_ENDING = "iklnprtuv";

const NOT_BEFORE_ET =
  "fab h pak rak stak kom iet cit dit alit ilit mit nit pit rit sit tit uit ivit kvit xit".split(" ");
const byLength = (list: string) => list.split(" ").sort((a, b) => b.length - a.length);
const MAIN = byLength(
  "a arna erna heterna orna ad e ade ande arne are aste en anden aren heten ern ar er heter or s as arnas ernas ornas es ades andes ens arens hetens erns at et andet het ast",
);
const DOUBLE = new Set("dd gd nn dt gt kt tt".split(" "));
const OTHER = byLength("ig lig els fullt öst");

/** Endings by their last letter, longest first: this runs for every candidate
 * form of a search word, and the free plan allows about 10 ms per request. */
function byLastLetter(endings: string[]): Map<string, string[]> {
  const map = new Map<string, string[]>();
  for (const ending of endings) {
    const last = ending[ending.length - 1];
    map.set(last, [...(map.get(last) ?? []), ending]);
  }
  return map;
}
const MAIN_BY_LETTER = byLastLetter(MAIN);
const OTHER_BY_LETTER = byLastLetter(OTHER);

/** The longest ending that lies within the word's removable part. */
function findEnding(word: string, start: number, endings: Map<string, string[]>): string | undefined {
  const room = word.length - start;
  return endings.get(word[word.length - 1])?.find((e) => e.length <= room && word.endsWith(e));
}

const isVowel = (char: string | undefined) => char !== undefined && VOWELS.includes(char);

/** Whether an "et" ending may be removed, given the word before it. */
function etCondition(before: string): boolean {
  const n = before.length;
  if (n < 3 || isVowel(before[n - 1]) || !isVowel(before[n - 2])) return false;
  return !NOT_BEFORE_ET.some((ending) => before.endsWith(ending));
}

/** Where the removable part of the word starts. */
function region(word: string): number {
  const n = word.length;
  if (n < 3) return n;
  let i = 0;
  while (i < n && !isVowel(word[i])) i++;
  if (i === n) return n;
  while (i < n && isVowel(word[i])) i++;
  if (i === n) return n;
  return Math.max(i + 1, 3);
}

export function stemWord(word: string): string {
  const start = region(word);

  const main = findEnding(word, start, MAIN_BY_LETTER);
  if (main === "s") {
    if (word.endsWith("ets") && etCondition(word.slice(0, -3))) word = word.slice(0, -3);
    else if (word.length > 1 && S_ENDING.includes(word[word.length - 2])) word = word.slice(0, -1);
  } else if (main === "et") {
    if (etCondition(word.slice(0, -2))) word = word.slice(0, -2);
  } else if (main) {
    word = word.slice(0, -main.length);
  }

  if (word.length - start >= 2 && DOUBLE.has(word.slice(-2))) word = word.slice(0, -1);

  const other = findEnding(word, start, OTHER_BY_LETTER);
  if (other === "öst") {
    if (word.length > 3 && OST_ENDING.includes(word[word.length - 4])) word = word.slice(0, -1);
  } else if (other === "fullt") {
    word = word.slice(0, -1);
  } else if (other) {
    word = word.slice(0, -other.length);
  }
  return word;
}
