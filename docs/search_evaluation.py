"""Search evaluation: exact words vs. prefix matching vs. Swedish word forms.

Ground truth is hand-written, not derived from the stemmer: for every query,
FORMS lists the inflections a reader would accept as the same word (compounds
do not count). A document is relevant when it contains any of them.

Run after ingestion:  .venv/bin/python docs/search_evaluation.py > docs/search_evaluation.md
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django

django.setup()

from django.db import connection

from search import service
from search.forms import word_forms
from search.query import build_match_query

# search/forms.py was adjusted against the "development" words. The "control"
# words were written afterwards, without looking at the index.
FORMS = {
    "development": {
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
    },
    "control": {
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
    },
}

STRATEGIES = {
    "Exakt": lambda word: build_match_query(word),
    "Prefix": lambda word: build_match_query(word + "*"),
    "Ordformer": lambda word: build_match_query(word, expand=word_forms),
}


def _indexed(forms: list[str]) -> list[str]:
    with connection.cursor() as cursor:
        marks = ", ".join(["%s"] * len(forms))
        cursor.execute(f"SELECT term FROM search_documentvocab WHERE term IN ({marks})", forms)
        found = {term for (term,) in cursor.fetchall()}
    return [form for form in forms if form in found]


def main() -> int:
    print("# Sökevaluering: exakta ord, prefix och ordformer\n")
    print("Facit är handskrivna böjningsformer per ord (`docs/search_evaluation.py`);")
    print("sammansättningar räknas inte. Varje form som finns i indexet används som sökning,")
    print("och raden visar medelvärdet. Täckning = andel relevanta dokument som hittas,")
    print("precision = andel träffar som är relevanta.\n")
    for group, label in (("development", "Utvecklingsord"), ("control", "Kontrollord (ej använda vid utveckling)")):
        print(f"## {label}\n")
        print("| Ord | Former | Relevanta | " + " | ".join(f"{name} (täckning / precision)" for name in STRATEGIES) + " |")
        print("|---|---|---|" + "---|" * len(STRATEGIES))
        rows = []
        for word, paradigm in FORMS[group].items():
            forms = _indexed(paradigm.split())
            if not forms:
                print(f"| {word} | 0 | 0 |" + " – |" * len(STRATEGIES))
                continue
            relevant = service.matching_document_ids(" OR ".join(f'"{form}"' for form in forms))
            scores = []
            for build in STRATEGIES.values():
                recall = precision = 0.0
                for form in forms:
                    found = service.matching_document_ids(build(form))
                    hits = len(found & relevant)
                    recall += hits / len(relevant) if relevant else 1.0
                    precision += hits / len(found) if found else 1.0
                scores.append((recall / len(forms), precision / len(forms)))
            rows.append(scores)
            cells = " | ".join(f"{r:.0%} / {p:.0%}" for r, p in scores)
            print(f"| {word} | {len(forms)} | {len(relevant)} | {cells} |")
        means = [
            f"**{sum(r[i][0] for r in rows) / len(rows):.0%} / {sum(r[i][1] for r in rows) / len(rows):.0%}**"
            for i in range(len(STRATEGIES))
        ]
        print("| **Medel** | | | " + " | ".join(means) + " |\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
