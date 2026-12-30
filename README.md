# Klubbat — MVP

Sökbart index över svenska kommunfullmäktige-protokoll, motioner och bilagor.
Källor: **Uppsala kommunfullmäktige** (uppsala.se) och **Stockholms
kommunfullmäktige** (meetingspublic.stockholm.se), med löpande upptäckt av nya
dokument. All data är allmänna handlingar.

## Kom igång (Linux)

Krav: [mise](https://mise.jdx.dev/) (eller [uv](https://docs.astral.sh/uv/)
direkt med Python 3.14). `mise.toml` pinnar Python och uv. Ingen
systeminstallation av Tesseract behövs: xberg har Tesseract inbyggt, och
svenska språkdata ligger projektlokalt i `ingest/tessdata/` (tillsammans med
`eng`/`osd` och Tesseracts `configs/`), utpekat via `TESSDATA_PREFIX` i koden.

```bash
mise trust && mise install                 # första gången: Python 3.14 + uv
uv sync                                    # installera beroenden
.venv/bin/python -m ingest seed_sources    # skapar data/db.sqlite3 med kommuner och organ
.venv/bin/python -m ingest backfill --year 2025   # hämta + extrahera ett helt år
(cd site && npm ci)                        # kräver Node 26
mise run dev                               # http://localhost:8787/ (hela webbplatsen)
```

Under OCR skriver Tesseract `Empty page!!` till stderr för sidor utan text
(tomma sidor, kartor, bilder). Det är ofarligt; verkliga extraktionsfel syns
i `data/logs/app.log` och på `/status/`. Filtrera bort raden vid behov:
`... backfill --year 2025 2> >(grep -v 'Empty page!!' >&2)`.

## Så hänger delarna ihop

- **Python (`ingest/`)** samlar in, tolkar och lagrar allt i `data/db.sqlite3`.
- **TypeScript (`site/`)** läser databasen, bygger alla sidor och publicerar
  dem hos Cloudflare. Där körs också den Worker som svarar på sökningar och
  visar listor, ärenden och ärendepunkter.

Delarna möts bara i databasen. Dess tabeller står i `ingest/schema/`.

Det vanligaste finns som mise-kommandon. Val skrivs efter `--`:

| Kommando | Funktion |
|---|---|
| `mise run dev` | Bygg webbplatsen och kör den på http://localhost:8787/, precis som hos Cloudflare. `-- --no-build` visar det senaste bygget. |
| `mise run check` | Jämför webbplatsen som kör med det senaste bygget. |
| `mise run test` | Kör testerna för båda delarna, och typkontrollen. |
| `mise run ingest` | Hämta nya och ändrade dokument från de senaste 60 dagarna. `-- --days 90` väljer en annan period. |
| `mise run backup` | Kopiera databasen och de extraherade texterna. `-- --dest MAPP` väljer en annan plats, `-- --originals` tar med PDF:erna. |
| `mise run publish -- --dry-run` | Visa vad som skulle laddas upp till Cloudflare. |
| `mise run publish` | Publicera. |

Mer om webbplatsen finns i `site/README.md`.

## Kommandon

Körs med `.venv/bin/python -m ingest <kommando>`; `--help` visar alla val.

| Kommando | Funktion |
|---|---|
| `discover_meetings --year YYYY` (eller `--start/--end`) | Upptäck möten + dokument i ett intervall, ladda ner nya PDF:er. Idempotent. |
| `backfill --year YYYY` | Komplett år: discovery + nedladdning + IR-extraktion + röstningar/beslut/ärenden. `--limit-meetings N` för provkörning. |
| `ingest_recent --days 60` | Återbesök senaste periodens möten, hämta om dokument (senutgåvor/korrigeringar), extrahera + parsa allt. |
| `process_versions --status pending` | Rendera sparade versioner till IR-markdown med xberg. `--document-id`/`--version-id` för riktnade körningar; `--status processed` tvingar omextraktion (sidocachen i `data/derived/` gör omkörningen billig så länge IR-versionen är oförändrad). |
| `extract_votes [--force]` | Parsa röstningar ur IR-markdown. Idempotent, protokoll endast; hoppar över versioner med aktuell parser-version. |
| `extract_decisions [--force]` | Parsa beslutblock ("§ N … Beslut") ur IR-markdown. Idempotent, protokoll endast. |
| `build_cases` | Bygg ärendesidor: länka dokument till ärenden via diarienummer och para interpellationer/frågor via titlar. Idempotent; bygger om alla länkar. Körs automatiskt i `backfill`/`ingest_recent`. |
| `classify_content [--force]` | Ämnestaggar beslut och initiativ per policyområde (närmaste-centroid över svenska menings-embeddings). Märkta exempel i `ingest/labels.json` vägleder klassificeraren; ändrade exempel uppdaterar taggarna vid nästa körning. Körs automatiskt i `backfill`/`ingest_recent`. |
| `retry_failed` | Ladda om misslyckade nedladdningar, köa om misslyckad extraktion. |
| `check_links [--sample N]` | Kontrollera att länkarna till kommunernas PDF:er fungerar, och om någon fil har ändrats. |
| `backup_database [--originals] [--no-derived]` | SQLite-onlinebackup (WAL-säkert) till `backups/`, inklusive `data/derived/` (IR-cachen: markdown + per-sidig text). |

Webbplatsens kommandon körs i `site/`: `npm run dev`, `build`, `publish` och `check`.

`discover_meetings`, `backfill` och `ingest_recent` gäller alla konfigurerade
källor. Begränsa med `--source stockholms-stad` (en kommun) eller
`--source uppsala-kommun/kommunfullmaktige` (ett organ). Nya källor läggs till
som adaptrar i `ingest/adapters/__init__.py`.

Alla kommandon som ändrar databasen tar ett lås (`data/ingestion.lock`); överlappande
körningar avvisas, och en låst process med död PID bryts automatiskt.

## Schemaläggning (cron)

Uppdateringar sker genom att köra `ingest_recent` regelbundet, t.ex. varje
dygn. Anropa venv:ens Python direkt så att cron inte behöver mise/uv i `PATH`
(`crontab -e`):

```
0 3 * * * cd /home/adami/Work/klubbat && .venv/bin/python -m ingest ingest_recent --days 60
0 4 * * 0 cd /home/adami/Work/klubbat && .venv/bin/python -m ingest backup_database
```

Den andra raden kör `backup_database` veckovis. En systemd user-timer fungerar
lika bra om du föredrar det.

## Backup och återställning

Backup: `.venv/bin/python -m ingest backup_database` skriver en konsistent kopia
av databasen (SQLite backup-API, hanterar WAL korrekt) till
`backups/db-<tidsstämpel>.sqlite3`. `--originals` kopierar även
`data/originals/` (de bevarade original-PDF:erna, innehållsadresserade med
SHA-256 — kopior är per definition identiska). Extraktionscachen
`data/derived/` (sidecar-JSON med per-sidig text samt OCR-ade PDF:er, som är
dyra att återskapa) kopieras som standard till `backups/derived-<tidsstämpel>/`;
`--no-derived` hoppas över den.

Återställning:

1. Stoppa schemalagda jobb.
2. Kopiera `backups/db-<stamp>.sqlite3` till `data/db.sqlite3` (ta bort
   `db.sqlite3-wal`/`-shm` om de finns kvar från en krasch).
3. `--originals`-kopieras tillbaka: `cp -a backups/originals-<stamp>/. data/originals/`. Kopiera på samma sätt
   tillbaka `backups/derived-<stamp>/` till `data/derived/` för att slippa
   göra om OCR.

En kopia som är äldre än koden uppdateras av sig själv när nästa kommando körs.
Undantaget är kopior från tiden före `ingest/` (Django): kör `python -m ingest.convert`
en gång på dem. Den gamla filen sparas i `backups/`.

## Arkitektur

| Del | Plats |
|---|---|
| Datamodell | `ingest/schema/` — SQL-filer som körs i ordning. En ändring blir en ny fil; `ingest/db.py` kör dem som saknas nästa gång databasen öppnas |
| Källadaptrar | `ingest/adapters/uppsala.py`, `ingest/adapters/stockholm.py` — selectors/URL-regler endast här |
| Fetch/HTTP | `ingest/fetch.py` — timeouts, begränsade retries, PDF-validering |
| IR-extraktion | `ingest/ir.py` — xberg renderar PDF till strukturerad markdown (rubrikträd, tabeller, sidtext), OCR via tesseract (swe), sidecar-JSON i `data/derived/` |
| Pipeline | `ingest/pipeline.py` — orkestrering, korta transaktioner, locking, versionering |
| Parsning (stage C) | `ingest/protocols.py` väljer parser per kommun: `ingest/votes.py` + `ingest/decisions.py` (Uppsala, grammatik över plattad markdown) eller `ingest/stockholm.py` (rubrikstyrd); `ingest/agenda_links.py` — kopplar beslut och röstningar till mötets ärendepunkter via titlar; `ingest/cases.py` — ärendestygning via diarienummer |
| Kommandon | `ingest/__main__.py` |
| Tester | `ingest/tests/` (sparade källsidor i `fixtures/`) och `site/test/` |
| Utvärderingar | `ingest/evaluation/` (ämnesklassificering) och `site/test/evaluate.ts` (sök) |
| Sidor | `site/src/templates/` (Hono `html`), `site/src/data/` (frågor mot databasen), `site/static/` (stilar och skript) |
| Bygge och publicering | `site/src/build/` — sidor, databas för Cloudflare, gränser, uppladdning, kontroll |
| Sök och listor | `site/src/worker/` — FTS5 per dokument (`site/schema.sql`; unicode61, diakriter bevarade), BM25 med titelvikt, svenska ordformer via `forms.ts`, sidreferens per träff |
| AI (BYO-modell) | `site/static/js/ai.js` + Inställningar-sidan — sammanfattning direkt från webbläsaren |

## Ämnesklassificering (stage D)

Beslut och initiativ (motioner, interpellationer, frågor) taggas automatiskt
med policyområden — skola, trafik, miljö, ekonomi m.fl. (fast taxonomi i
`ingest/classify.py`). Klassificeraren är en **närmaste-centroid över
svenska menings-embeddings** (`KBLab/sentence-bert-swedish-cased`, Kungliga
biblioteket): varje ämnes centroid förankras i ämnets definition + seedfraser
och vägleder klassificeringen med sparade märkta exempel. BERT-modellen
ändras inte; exemplen påverkar endast ämnenas centroider.

- Märkta exempel skrivs i `ingest/labels.json`, en lista av
  `{"topic": "skola", "title": "…", "text": "…", "source_url": "…"}`.
  De är fristående kopior och finns kvar när ett beslut parsas om eller ett
  källdokument ändras.
- Alla beslut och initiativ klassificeras, även exemplens källor. Ändrade
  exempel ändrar klassificerarens stämpel, så nästa `classify_content`
  uppdaterar resultaten utan `--force`.
- Taggarna bär `classifier_version` och konfidens, och kan inte skriva över
  tryckt metadata.
- Sökningen har ett ämnesfilter (`?amne=`), och beslut-/ärendesidor visar
  ämnes-chips.
- Första körningen laddar ner modellen (~500 MB) från HuggingFace.

## AI-funktioner (bring your own model)

Dokumentsidan har en knapp **Sammanfatta** som låter en vald LLM sammanfatta
dokumentets aktuella text. Modellen konfigureras under **Inställningar**
(`/installningar/`) och anropas direkt från webbläsaren mot ett Chat
Completions-API (t.ex. OpenRouter: bas-URL `https://openrouter.ai/api/v1`).

- API-nyckeln lagras endast i webbläsarens localStorage — aldrig på servern,
  i databasen eller i loggar. Inga inloggningar krävs.
- API-nyckeln kan lämnas tomt för endpoint:er utan autentisering (t.ex. lokal
  Ollama, som kräver `OLLAMA_ORIGINS` satt för CORS).
- Inga AI-svar sparas; varje klick gör ett nytt anrop. Dokumentets text skickas
  till modellens leverantör och behandlas enligt deras villkor.

### Datamodellens nyckelregler

- En **hash identifierar filinnehåll**, aldrig ett logiskt dokument. Ändrade
  byte → ny `DocumentVersion`; gamla versioner bevaras och blir inte sökbara
  (men finns på dokumentsidan).
- Dokumentets logiska identitet är dess första käll-URL. En försvunnen länk
  raderar aldrig insamlat material.
- Ett ärende identifieras av kommun + diarienummer; samma nummer kan finnas i
  flera kommuner.
- Ärendenummer, protokollparagrafnummer och diarienummer är separata fält.
  Okänd metadata förblir okänd — inget härleds.
- Protokollets paragrafnummer löper över hela året, medan ärendenumren börjar om
  vid varje möte. Beslut och röstningar kopplas därför till ärendepunkter via
  titeln, aldrig via numret. Utan tydlig motsvarighet lämnas de okopplade.

### Kända begränsningar (MVP)

- Bara kommunfullmäktige i Uppsala och Stockholm; regioner och andra kommuner
  ej påbörjade.
- Uppsalas äldre arkiv (2003–2010, aldrehandlingar.uppsala.se) ingår inte.
- Sökningen hittar böjningsformer (`detaljplan` → `detaljplanen`,
  `detaljplaner`) men inte sammansättningar; använd `detaljplan*` för dem.
  Citerade fraser matchas exakt. Mätning: `site/test/search_evaluation.md`.
- Stavningsfel-tolerans och semantisk sökning ingår inte.
- Sidreferenser är återinförda: röstningar/beslut får "Visa i text (s. N)"
  och sökträffar visar sidnummer, via textmatchning mot IR-sidocachens
  sidtexter. Referensen är bäst-effort — röstningar utan resultatsats kan
  sakna sida.
- Statistiktabeller i stora bilagor: xberg återger tabellytan läsbart men
  cellmängden är inte utförlig på de värsta dokumenten.
