# Rewrite plan: Hono site, plain-Python ingestion, no Django

Written for an agent that carries it out from start to end without asking
questions. Every phase ends in a gate: a command that exits 0 or not.

**Goal.** `site/` (TypeScript, Hono) builds and serves the public site.
`ingest/` (Python, no Django) fetches and parses documents into SQLite.
Visitors keep the same addresses, content and functions.

**The two parts are separate.** Part A (phases 0–5) replaces the website and is
complete on its own. Part B (phases 6–9) removes Django from ingestion. If B
cannot be finished, A still stands.

## 1. Rules for the run

**Never**
- write to `data/db.sqlite3`, `data/originals/` or `data/derived/` before phase 9.
  Work on the copies made in phase 0;
- run `publish` without `--dry-run`, `wrangler deploy` without `--dry-run`, any
  `wrangler d1 … --remote` write, or `git push`;
- make a gate pass by loosening it. The only accepted differences are in section 4.

**Always**
- work on the branch `hono-rewrite`, created from the commit this plan is on;
  commit at least once per phase, only when its gate passes;
- keep `data/rewrite/progress.md` up to date: phase, last passed gate, open
  problems. Read it first when resuming;
- call tools directly (`.venv/bin/python`, `npm`, `node`). `mise run` fails in
  this checkout until someone runs `mise trust`;
- set `WRANGLER_SEND_METRICS=false`, and start servers in the background, wait for
  the port, and stop them afterwards;
- run independent checks at the same time (Python tests, Node tests, type check),
  but only one job at a time that loads the language model. The machine has
  8 cores and about 7 GB of free memory.

**When something is unclear**, in this order: what the baseline site does; what is
simplest in Hono; note the choice in `progress.md` and go on. Section 4 settles
conflicts between the first two.

**When a gate fails three times for the same reason**, use the fallback written in
the phase. If it has none, finish what does not depend on it, and report the
failure plainly at the end.

## 2. Decisions already made

| Question | Decision | Why |
|---|---|---|
| Templates | `html` from `hono/html`, in `.ts` files | Escapes by default; Node runs `.ts` directly, so no compile step. No JSX |
| Static pages | A Hono app used only by the build, written with `toSSG` and `ssgParams` | Hono's own way. Replaces the link-following crawler |
| Dynamic pages | A second, small Hono app: the Worker | The build app needs `node:sqlite`, which must not end up in the Worker. Two apps avoid `onlySSG`/`disableSSG` conditions |
| Shared code | Templates take plain JSON objects and do no queries | The same template works from SQLite and from D1 |
| Markdown | `markdown-it`, `html: false`, no plugins | Tested: same result as today on all 43,067 pages |
| Agenda items, cases | Worker, from JSON in D1 | 5,192 of today's 8,135 files. The site allows 20,000 |
| Reading SQLite | The build queries the tables directly | A layer of SQL views would repeat every column for no gain. The shared schema file is the contract |
| Table names | Keep `core_…` | Renaming gives visitors nothing and adds risk |
| Python database code | `sqlite3` from the standard library, no ORM | About 100 queries, mostly simple |
| Dependencies | `hono@5.0.6`, `markdown-it@15.3.0`, `@types/markdown-it@14.2.0`, installed with `--save-exact` | Tested. 5.0.7 came out the day this was written |

### Tested before writing this

- Routing `/arenden/:authority/:dnr{.+}/` returns `KS 2018/1049` for
  `/arenden/stockholms-stad/KS%202018/1049/`, in Node and under `wrangler dev`.
- `appendTrailingSlash()` redirects with 301 and keeps the query string.
- **`toSSG` hides failures.** With its default plugin, a page that throws is left
  out and the result still says `success: true`. The build must use its own plugin
  (below).
- Building the 2,537 document pages takes about 4 s in one process. No worker
  threads are needed.
- `toSSG` accepts any `{ writeFile, mkdir }`, so "write only if changed" is a
  small wrapper, and `result.files` lists what to keep when removing old files.

## 3. Target layout

```
ingest/                     Python package, run as: python -m ingest <command>
  __main__.py               argparse; today's command and option names
  config.py                 constants and paths; KLUBBAT_DATA_DIR overrides data/
  db.py                     connection, transaction(), now(), schema version
  schema/001_initial.sql    the whole schema, also used by the site's tests
  labels.json               labelled examples (today none), replaces the admin
  adapters/ fetch.py ir.py protocols.py votes.py decisions.py stockholm.py
  agenda_links.py cases.py classify.py links.py pipeline.py locking.py
  dnrs.py parties.py textmatch.py          from core/
  tests/
site/
  package.json  tsconfig.json  wrangler.jsonc  schema.sql (D1)
  static/                   css, js, vendor, as today
  src/
    templates/              layout.ts, parts.ts, one file per page
    format.ts               labels, parties, dates, truncate, slugify, dnr, urls
    types.ts                the JSON objects that templates take
    data/                   node:sqlite queries → those objects
    build/                  app.ts, assets.ts, d1.ts, wrangler.ts, main.ts
    worker/                 index.ts, lists.ts, search.ts, query.ts, forms.ts,
                            stem.ts, params.ts
  test/
```

`templates/`, `format.ts`, `types.ts` and `worker/` must not import from `data/`,
`build/` or `node:`. A test checks this by reading their imports.

Removed at the end: `config/`, `core/`, `ingestion/`, `publishing/`, `website/`,
`worker/`, `static/`, `manage.py`, `tests/`.

### D1 schema

Keep `meta`, `vocab`, `fts`, `chunk`, `doc`, `doc_meeting`, `doc_topic`, `page`.

- `vote_row` and `decision_row`: replace `html` with `data` (JSON).
- New: `detail(path TEXT PRIMARY KEY, data TEXT) WITHOUT ROWID`, one row per agenda
  item (`/arende/5/`) and case (`/arenden/stockholms-stad/KS 2018/1049/`), with the
  path decoded and the case number normalised.
- `meta` also holds `options`: what the filter forms offer (municipalities, bodies,
  topics, years, parties per municipality). This replaces the page shells and
  `lookup.json`.

A full upload grows from about 61,000 written rows to about 66,000. The free
plan's limit is 100,000 a day.

## 4. What must stay, what may change

**Must stay the same**
- every address, including `#page-N` and `#vote-N`, and query parameters (`q`, `typ`,
  `myndighet`, `organ`, `fran`, `till`, `amne`, `rostning`, `kommun`, `parti`, `ar`, `sida`);
- visible text, figures, links and their order on every page;
- search: same hits in the same order, same snippets and page numbers;
- what the browser scripts look for. Every id, class and `data-` attribute named in
  `ai.js` and `votes.js` must exist in the new pages;
- htmx on the search form, the security headers, the 5-minute caching, `robots.txt`;
- uploading only what changed, and stopping before the free plan's limits.

**May differ without further thought**
- whitespace, attribute order, how entities are spelled (`&#39;` or `&#x27;`);
- POST gives 404 instead of 405 (Hono's default);
- which pages are files and which come from the Worker.

**Improvements, made in phase 5 after parity is proven**
1. The 404 and 503 pages use the normal layout, with navigation.
2. Search uses the same page navigation as the lists (`<nav>`, `rel="prev"`).
3. "1 träff" / "45 träffar" instead of "träff(i)ar".
4. On meeting pages, the 98 agenda items without a number link to their page.
   Today those pages exist but nothing on the meeting page leads to them.
5. The empty meeting list no longer tells visitors to run ingestion commands.

**Dropped, because only the local Django site had them**
- the admin. Requeueing already exists as `process_versions --document-id N
  --status processed` and `retry_failed`; labelled examples move to `labels.json`;
- the pages for one version and for the saved PDF. All 2,537 documents have exactly
  one version today. The Worker keeps redirecting `/dokument/version/N/`.

**When Hono and today's behaviour pull apart**, use Hono's way if the visitor sees no
difference or a listed one. Otherwise write the few lines needed in our own code.
Do not patch, wrap or subclass Hono, and add no other framework.

## 5. Part A: the website

### Phase 0. Baseline

1. Create the branch and `data/rewrite/` (`data/` is not in git).
2. Copy the database with `sqlite3 data/db.sqlite3 ".backup data/rewrite/frozen.sqlite3"`.
3. `git worktree add data/rewrite/baseline <starting commit>`. In it: `uv sync`,
   `npm ci` in `worker/`, `data/db.sqlite3` copied from the frozen copy, `data/derived`
   copied, and `data/originals` and `data/snapshots` as symlinks that are only read.
   Run its `manage.py migrate` (the real database lacks migration 0017).
4. In the baseline, run `manage.py preview --port 8790` in the background. It builds
   the site and serves it.
5. Save the dynamic responses in `data/rewrite/golden/`: status, `location` and body for
   about 150 addresses. Cover the words in `docs/search_evaluation.md`; phrases, `prefix*`,
   empty and nonsense searches; every filter alone and some together; first, middle, last
   and too high page numbers; lists for each municipality, party, type and year; addresses
   without the last slash; version redirects; missing pages.
6. Stop the server. Static pages are compared with `baseline/worker/build/public`.
7. Write `data/rewrite/compare.ts`. It parses old and new HTML (use `parse5`, installed in
   `data/rewrite/`, not in the site) and compares the title, visible text with collapsed
   whitespace, links in order (`href` and text), ids, classes, `data-`, `hx-` and `title`
   attributes, and form fields with their values. It prints the first 20 differences and
   a count per kind, and exits 1 if there are any.

**Gate 0.** 174 Python and 43 Worker tests pass; the baseline has 8,135 files, give or
take `build.txt`; `compare.ts` finds nothing between the baseline and itself, and does
find a changed figure, a missing link and a lost id in three doctored copies.

### Phase 1. Site skeleton

1. `git mv worker site`, and `static` to `site/static`. Install the dependencies. Keep
   the name and `database_id` in `wrangler.jsonc`.
2. `format.ts`, with tests that compare against values computed by the baseline:
   - `truncate(text, n)`: Django's `truncatechars`. Counts characters, not UTF-16
     units, includes the "…" in `n`, and normalises to NFC;
   - `slugify`: Django's, checked against all 327 member names;
   - dates: UTC in the database, Europe/Stockholm on the page; confidence as `0,56`;
   - `percent`: Python's `round` goes to the even number at .5, `Math.round` does not;
   - sorting by code point, never `localeCompare`;
   - labels for the choices in `core/models.py`, parties, `normalizeDnr`, `cleanTitle`,
     and one function per kind of address.
3. `templates/layout.ts` and `parts.ts`: vote card, vote row, decision row, topic chips,
   document list, select, page navigation.

**Gate 1.** Type check and tests pass.

### Phase 2. Static pages

1. `data/`: port the queries in `website/views.py`. One connection, read-only, in one
   transaction, so that the whole build sees one state. Load small tables once into
   maps instead of querying per page. Refuse to build while `data/ingestion.lock` is held
   by a live process.
2. `build/app.ts`: meetings, meeting, document, member, party, status, settings and
   `robots.txt`. `ssgParams` lists the ids; members and parties come from the vote
   records in current versions.
3. `build/assets.ts`: `toSSG` with the change-only writer and this plugin **in place of**
   the default one, then stop if `result.success` is false:

   ```ts
   const strict = {
     afterResponseHook(response: Response) {
       if (response.status !== 200) throw new Error(`Page failed: ${response.status}`);
       return response;
     },
   };
   ```

   Then copy `static/`, write `_headers`, and remove files that are no longer part of the
   site. Removal matters: an old `arende/5/index.html` would hide the Worker's page.
4. A link check over the finished files and the JSON in phase 3: every internal link must
   lead to a file, a `detail` path or a Worker route.

**Gate 2.** `compare.ts` finds nothing for all static pages. The build is run twice, and
the second run writes 0 files.
*Fallback:* none. This is the core of the work.

### Phase 3. Data for D1

1. Port `publishing/rows.py` and the SQL part of `export.py` to `build/d1.ts`: statement
   splitting, hash per key, change-only updates, text keys for `detail`.
2. Include `options` in the revision, and upload when the revision differs. Today an
   upload is skipped when no table row changed, which would miss a new filter choice.
3. Port the tests on splitting, round trips, updates that end up like a full upload, and
   refusal of oversized rows.

**Gate 3.** Tests pass. Loaded into an in-memory SQLite, the new `doc`, `doc_meeting`,
`doc_topic`, `fts` and `page` tables equal the baseline's row for row. `page` may be
normalised with JavaScript's `\s` instead of Python's; if so, compare the page numbers
in search results instead. `detail` has 5,192 rows.

### Phase 4. Worker and commands

1. `worker/index.ts` as a Hono app: `appendTrailingSlash()`, headers, caching with
   `hono/cache` except on `localhost`, `notFound`, `onError` (503, logs the error), and
   routes for search, votes, decisions, agenda item, case and version redirect.
2. Search and lists: keep the SQL, `query.ts`, `forms.ts`, `stem.ts` and `params.ts` as they
   are. Replace the string editing in `html.ts` with templates that take the chosen
   values. Delete `html.ts`.
3. `build/main.ts`: `build`, `dev`, `publish [--dry-run]`, `check [URL]`, ported from the
   commands in `publishing/`. Keep the order (limits, pages, database, wait until live),
   the state file per database, and the size estimates. `dev` builds and starts Wrangler;
   running `npm run build` in another terminal updates the pages. No watch mode is
   needed when a build takes seconds.
4. Port the Worker's tests. The test site inserts JSON instead of HTML rows.

**Gate 4.** All of:
- tests and type check pass, and `wrangler deploy --dry-run` bundles without warnings
  about `node:` modules;
- with `npm run dev -- --port 8791`, `compare.ts` finds nothing against
  `data/rewrite/golden/`, or between the baseline's `arende/` and `arenden/` files and the
  same addresses here (all 5,192, at most 6 at a time);
- `npm run evaluate` gives the figures in `docs/search_evaluation.md`;
- rendering the largest `detail` row takes under 5 ms in Node after warm-up (the free
  plan allows 10 ms of CPU). The largest of these pages today is 53 KB.

*Fallback for the last point:* write the few slow pages as static files.

### Phase 5. Improvements, and Django's website removed

1. Make the improvements in section 4, one commit each, with a test for each.
2. Delete `website/`, `publishing/`, `core/admin.py` and their tests. Before deleting,
   move every Python test that goes through a page or the `listed` fixture: checks of
   parsing are rewritten to look at the rows, checks of pages become Node tests. List in
   `progress.md` where each one went.
3. Shrink `config/` to what the ORM and commands need. Update `mise.toml` and the README.

**Gate 5.** All tests pass; the only differences `compare.ts` finds are the five
improvements; `manage.py` still runs every ingestion command's `--help`.
**Part A is complete here.**

## 6. Part B: ingestion without Django

### Phase 6. Record what Django does

In the baseline worktree, write a small runner (not committed) that runs the pipeline on
a copy of the data and dumps every table as sorted JSON. Leave out timestamps, and replace
ids with natural keys (address, number, version hash, sequence). Two scenarios:

- **Replay.** Empty database. `discover_meeting_urls` returns the 49 stored meeting
  addresses, and `Fetcher.get` answers from `data/snapshots/` (latest per meeting) and
  `data/originals/` (by `original_url`). `data/derived/` holds the extracted text, so no
  OCR is needed. Then votes, decisions and cases. Each adapter reads exactly one page
  per meeting, so the stored pages are enough.
- **Reprocess.** Frozen database. `extract_votes --force`, `extract_decisions --force`,
  `build_cases`, then all again without `--force`, which must change nothing.

Replace the language model with vectors computed from a hash of the text in both
scenarios. Separately, record one real `classify_content --force` in the background with
`HF_HUB_OFFLINE=1`. The model is already downloaded, and the last full run took 102 s.

**Gate 6.** Two runs of the runner on Django give identical dumps.

### Phase 7. Schema and database layer

1. `schema/001_initial.sql`: today's 17 `core_…` tables after migration 0017, without
   `core_labelledexample`. **Add `ON DELETE CASCADE` / `SET NULL` / `RESTRICT` as in
   `core/models.py`**: Django does this in Python, and the tables lack it, so plain
   deletes would fail or leave rows behind. Add the unique and partial indexes.
2. `db.py`: connection with today's four pragmas, `sqlite3.Row`, `transaction()`, `now()`
   in Django's stored form (`2026-10-14 21:15:34.194115`, UTC), and numbered schema files
   applied by `PRAGMA user_version`.
3. `ingest/convert.py`, used once: make a **new** file from the schema, copy the tables with
   their ids and `sqlite_sequence`, leave out Django's own tables and the old search index,
   then check row counts, `foreign_key_check` and `integrity_check`.

**Gate 7.** The frozen copy converts; every kept table is equal row for row; the site
built from the converted file is byte for byte the one built from the frozen file.

### Phase 8. Port the pipeline

1. Move the modules to `ingest/`. Parser code moves unchanged. Rewrite the database code in
   `pipeline.py`, `votes.py`, `decisions.py`, `agenda_links.py`, `cases.py`, `classify.py`,
   `textmatch.py` and `links.py` as SQL next to where it is used. Add no repository
   classes and no query builder.
2. Spell out what Django did silently: default values, `first_seen_at` and `last_seen_at`,
   ordering from `Meta`, one short transaction per meeting, version or document, and no
   extraction inside a transaction.
3. `labels.json`: a list of `{topic, title, text, source_url}`. An empty list must give
   today's classifier stamp, so that nothing is tagged again.
4. `__main__.py`: every command and option in the README except `runserver`,
   `createsuperuser`, `migrate` and those that moved to the site.
5. Port the tests, with a fixture that makes a database from the schema file.

**Gate 8.** Tests pass. Replay and Reprocess give dumps identical to phase 6. The real
classification gives the same topics, with confidence within 0.0001. A replay stopped
halfway and started again ends the same.
*Fallback:* if the dumps cannot be made equal, keep Django for ingestion, leave this work on
the branch `hono-rewrite-ingest`, skip phase 9.2 and 9.3, and report which tables differ.

### Phase 9. Switch over and clean up

1. Run everything once more, at the same time where possible: Python tests, Node tests,
   type check, a build from the converted copy, `compare.ts`.
2. Convert the real database: take the ingestion lock, write a backup to `backups/`,
   convert to a new file, run the checks from phase 7, then rename it into place and
   build the site from it. If any check fails, leave the original where it is.
3. Delete the Django directories, `manage.py` and the Django packages, and run `uv sync`.
   `grep -ri django` finds nothing outside this plan and git history.
4. Rewrite the README and `site/README.md` in Swedish, including the cron lines
   (`.venv/bin/python -m ingest ingest_recent --days 60`).
5. Remove the worktree and `data/rewrite/`, except `progress.md`. Keep the backup.

**Gate 9.** From a clean checkout with a copy of the data: `uv sync`, `npm ci`, all tests,
`python -m ingest --help`, `npm run build`, and `npm run check` against a local server.

## 7. Left for the owner

The run ends with the site working locally and nothing published. Then:

1. Look at it: `cd site && npm run dev`, http://localhost:8787/.
2. Publish: `npm run publish -- --dry-run`, then `npm run publish`.

The first publish replaces the whole D1 database, because its tables change. Search,
lists, cases and agenda items show the 503 page for the minutes it takes. It needs about
66,000 of the day's 100,000 written rows, so do not do it on a day with another full
upload. To go back, publish from the commit before the rewrite, on another day.

## 8. Final report

State which gates passed and with what figures, every choice noted in `progress.md`, the
differences visitors will see, the number of files and D1 rows before and after, lines of
code before and after, and anything that was skipped or failed.
