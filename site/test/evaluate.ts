// Search evaluation: exact words, prefix matching and Swedish word forms compared.
//
// Ground truth is hand-written, not derived from the stemmer: for every query,
// the lists below hold the inflections a reader would accept as the same word
// (compounds do not count). A document is relevant when it contains any of them.
//
// Uses the local copy of the site's database, which `npm run dev` fills:
//   npm run --silent evaluate > ../docs/search_evaluation.md
import { globSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { wordForms } from "../src/worker/forms.ts";
import { buildMatchQuery } from "../src/worker/query.ts";
import { vocabulary } from "../src/worker/search.ts";
import { asD1 } from "./d1.ts";

// src/worker/forms.ts was adjusted against the development words. The control words
// were written afterwards, without looking at the index.
const DEVELOPMENT: Record<string, string> = {
  "detaljplan": "detaljplan detaljplans detaljplanen detaljplanens detaljplaner detaljplaners detaljplanerna detaljplanernas",
  "kollektivtrafik": "kollektivtrafik kollektivtrafiks kollektivtrafiken kollektivtrafikens",
  "skola": "skola skolas skolan skolans skolor skolors skolorna skolornas",
  "förskola": "förskola förskolas förskolan förskolans förskolor förskolors förskolorna förskolornas",
  "motion": "motion motions motionen motionens motioner motioners motionerna motionernas",
  "Fyrishov": "fyrishov fyrishovs",
  "badhus": "badhus badhusets badhuset badhusen badhusens",
  "cykelbana": "cykelbana cykelbanas cykelbanan cykelbanans cykelbanor cykelbanors cykelbanorna cykelbanornas",
  "Gränby": "gränby gränbys",
  "Stenhagen": "stenhagen stenhagens",
  "Sommarteatern": "sommarteater sommarteaters sommarteatern sommarteaterns",
  "budget": "budget budgets budgeten budgetens budgetar budgetars budgetarna budgetarnas",
  "bibliotek": "bibliotek biblioteks biblioteket bibliotekets biblioteken bibliotekens",
  "äldreboende": "äldreboende äldreboendes äldreboendet äldreboendets äldreboenden äldreboendens äldreboendena äldreboendenas",
  "lärare": "lärare lärares läraren lärarens lärarna lärarnas",
  "träd": "träd träds trädet trädets träden trädens",
  "bostad": "bostad bostads bostaden bostadens bostäder bostäders bostäderna bostädernas",
  "avgift": "avgift avgifts avgiften avgiftens avgifter avgifters avgifterna avgifternas",
  "park": "park parks parken parkens parker parkers parkerna parkernas",
  "simhall": "simhall simhalls simhallen simhallens simhallar simhallars simhallarna simhallarnas",
  "interpellation": "interpellation interpellations interpellationen interpellationens interpellationer interpellationers interpellationerna interpellationernas",
  "reservation": "reservation reservations reservationen reservationens reservationer reservationers reservationerna reservationernas",
  "trygghet": "trygghet trygghets tryggheten trygghetens",
  "hyresrätt": "hyresrätt hyresrätts hyresrätten hyresrättens hyresrätter hyresrätters hyresrätterna hyresrätternas",
  "cykel": "cykel cykels cykeln cykelns cyklar cyklars cyklarna cyklarnas",
  "nämnd": "nämnd nämnds nämnden nämndens nämnder nämnders nämnderna nämndernas",
  "gata": "gata gatas gatan gatans gator gators gatorna gatornas",
  "företag": "företag företags företaget företagets företagen företagens",
  "barn": "barn barns barnet barnets barnen barnens",
  "strand": "strand strands stranden strandens stränder stränders stränderna strändernas",
  "elev": "elev elevs eleven elevens elever elevers eleverna elevernas",
  "ärende": "ärende ärendes ärendet ärendets ärenden ärendens ärendena ärendenas",
  "Solem": "solem solems",
  "Nasari": "nasari nasaris",
};
const CONTROL: Record<string, string> = {
  "väg": "väg vägs vägen vägens vägar vägars vägarna vägarnas",
  "lokal": "lokal lokals lokalen lokalens lokaler lokalers lokalerna lokalernas",
  "kostnad": "kostnad kostnads kostnaden kostnadens kostnader kostnaders kostnaderna kostnadernas",
  "förening": "förening förenings föreningen föreningens föreningar föreningars föreningarna föreningarnas",
  "buss": "buss busss bussen bussens bussar bussars bussarna bussarnas",
  "skog": "skog skogs skogen skogens skogar skogars skogarna skogarnas",
  "ungdom": "ungdom ungdoms ungdomen ungdomens ungdomar ungdomars ungdomarna ungdomarnas",
  "verksamhet": "verksamhet verksamhets verksamheten verksamhetens verksamheter verksamheters verksamheterna verksamheternas",
  "klass": "klass klasss klassen klassens klasser klassers klasserna klassernas",
  "nyhet": "nyhet nyhets nyheten nyhetens nyheter nyheters nyheterna nyheternas",
  "resa": "resa resas resan resans resor resors resorna resornas",
  "skatt": "skatt skatts skatten skattens skatter skatters skatterna skatternas",
  "plats": "plats platss platsen platsens platser platsers platserna platsernas",
  "lägenhet": "lägenhet lägenhets lägenheten lägenhetens lägenheter lägenheters lägenheterna lägenheternas",
  "avtal": "avtal avtals avtalet avtalets avtalen avtalens",
  "bidrag": "bidrag bidrags bidraget bidragets bidragen bidragens",
  "medborgare": "medborgare medborgares medborgaren medborgarens medborgarna medborgarnas",
  "politiker": "politiker politikers politikern politikerns politikerna politikernas",
  "bro": "bro bros bron brons broar broars broarna broarnas",
};

function openLocalDatabase(): DatabaseSync {
  const files = globSync(`${import.meta.dirname}/../.wrangler/state/v3/d1/miniflare-D1DatabaseObject/*.sqlite`);
  for (const file of files) {
    const db = new DatabaseSync(file, { readOnly: true });
    if (db.prepare("SELECT 1 FROM sqlite_master WHERE name = 'fts'").get()) return db;
    db.close();
  }
  throw new Error("No local database. Run: manage.py preview");
}

const db = openLocalDatabase();
const matching = db.prepare("SELECT rowid AS id FROM fts WHERE fts MATCH ?");
const documents = (match: string) => new Set(matching.all(match).map((row) => row.id));
const terms = vocabulary(asD1(db));

const asWritten = async (words: string[]) => words.map((word) => [word]);
const STRATEGIES: [string, (word: string) => Promise<string>][] = [
  ["Exakt", (word) => buildMatchQuery(word, asWritten)],
  ["Prefix", (word) => buildMatchQuery(`${word}*`, asWritten)],
  ["Ordformer", (word) => buildMatchQuery(word, (words) => wordForms(words, terms))],
];

const percent = (value: number) => `${Math.round(value * 100)}%`;
const cell = ([recall, precision]: number[]) => `${percent(recall)} / ${percent(precision)}`;
const mean = (values: number[]) => values.reduce((sum, value) => sum + value, 0) / values.length;

console.log(`# Sökevaluering: exakta ord, prefix och ordformer

Facit är handskrivna böjningsformer per ord (\`site/test/evaluate.ts\`);
sammansättningar räknas inte. Varje form som finns i indexet används som sökning,
och raden visar medelvärdet. Täckning = andel relevanta dokument som hittas,
precision = andel träffar som är relevanta.
`);
for (const [label, words] of [["Utvecklingsord", DEVELOPMENT], ["Kontrollord (ej använda vid utveckling)", CONTROL]] as const) {
  console.log(`## ${label}\n`);
  console.log(`| Ord | Former | Relevanta | ${STRATEGIES.map(([name]) => `${name} (täckning / precision)`).join(" | ")} |`);
  console.log(`|---|---|---|${"---|".repeat(STRATEGIES.length)}`);
  const rows: number[][][] = [];
  for (const [word, paradigm] of Object.entries(words)) {
    const indexed = await terms.existing(paradigm.split(" "));
    const forms = paradigm.split(" ").filter((form) => indexed.has(form));
    if (!forms.length) {
      console.log(`| ${word} | 0 | 0 |${" – |".repeat(STRATEGIES.length)}`);
      continue;
    }
    const relevant = documents(forms.map((form) => `"${form}"`).join(" OR "));
    const scores: number[][] = [];
    for (const [, build] of STRATEGIES) {
      const recall: number[] = [];
      const precision: number[] = [];
      for (const form of forms) {
        const found = documents(await build(form));
        const hits = found.intersection(relevant).size;
        recall.push(relevant.size ? hits / relevant.size : 1);
        precision.push(found.size ? hits / found.size : 1);
      }
      scores.push([mean(recall), mean(precision)]);
    }
    rows.push(scores);
    console.log(`| ${word} | ${forms.length} | ${relevant.size} | ${scores.map(cell).join(" | ")} |`);
  }
  const means = STRATEGIES.map((_, i) => `**${cell([0, 1].map((part) => mean(rows.map((row) => row[i][part]))))}**`);
  console.log(`| **Medel** | | | ${means.join(" | ")} |\n`);
}
