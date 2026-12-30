// Translate user input into a safe FTS5 MATCH expression: only word characters,
// trailing * and "phrases" survive, so input cannot inject MATCH grammar.
// Phrases and prefixes are matched as written, other words in all their forms.

const TOKEN = /[\p{L}\p{N}_]+/gu;
const TOKEN_STAR = /([\p{L}\p{N}_]+)\*/gu;
const PHRASE = /"([^"]*)"/gu;
const MAX_QUERY_CHARS = 200;
const FTS_KEYWORDS = new Set(["and", "or", "not", "near"]);

export type Expand = (words: string[]) => Promise<string[][]>;

export async function buildMatchQuery(input: string, expand: Expand): Promise<string> {
  const query = [...input.trim()].slice(0, MAX_QUERY_CHARS).join("");
  const phrases: string[] = [];
  const rest = query.replace(PHRASE, (_, phrase: string) => {
    const words = phrase.match(TOKEN);
    if (words) phrases.push(`"${words.join(" ")}"`);
    return " ";
  });
  const prefixes = [...rest.matchAll(TOKEN_STAR)].map((match) => match[1] + "*");
  const words = (rest.replace(TOKEN_STAR, " ").match(TOKEN) ?? []).filter((w) => !FTS_KEYWORDS.has(w.toLowerCase()));

  const unique = new Map<string, string>();
  for (const term of [...phrases, ...prefixes, ...words]) {
    if (!unique.has(term.toLowerCase())) unique.set(term.toLowerCase(), term);
  }
  const terms = [...unique.values()];
  const plain = terms.filter((term) => !term.startsWith('"') && !term.endsWith("*"));
  const forms = new Map((await expand(plain)).map((list, i) => [plain[i], list]));
  return terms
    .map((term) => {
      const list = forms.get(term);
      // Quoted, so an indexed form can never be read as an FTS operator.
      return list && list.length > 1 ? `(${list.map((form) => `"${form}"`).join(" OR ")})` : term;
    })
    .join(" AND ");
}
