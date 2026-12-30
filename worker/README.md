# Klubbat på Cloudflare

Den publika webbplatsen. Django på den egna datorn är huvudkällan: där sker
insamling, tolkning och administration, och därifrån exporteras allt som visas.

| Del | Innehåll |
|---|---|
| Statiska filer (`build/public/`) | Alla sidor utom sök och listor, sidskal, CSS, JS |
| Worker (`src/`) | Sök, listorna Röstningar och Beslut, bevarade PDF:er |
| D1 `klubbat` | Sökindex, sidtexter, färdig HTML per röstning och beslut |
| R2 `klubbat-originals` | Original-PDF:er, med samma sökväg som i `data/originals/` |

All HTML renderas av Djangos mallar (`website/publish.py`). Workern filtrerar,
bläddrar och fyller i avsnitten `<!--slot:namn-->`. Sökresultaten är undantaget:
`src/search.ts` motsvarar `_results.html`, och `src/forms.ts`, `src/query.ts`
och `src/search.ts` motsvarar modulerna i `search/`. Ändras de ska båda ändras.

## Publicera

```bash
cd worker && npm install && npx wrangler login       # första gången
.venv/bin/python manage.py publish --dry-run         # i projektroten: visar vad som skulle laddas upp
.venv/bin/python manage.py publish
```

Bara det som ändrats laddas upp. `data/publish-state.json` minns vad som är
publicerat; saknas den, eller stämmer den inte med databasen hos Cloudflare,
laddas hela databasen upp igen (cirka 61 000 av gratisplanens 100 000
radskrivningar per dygn). PDF:er laddas upp i omgångar, så ett avbrutet försök
fortsätter där det slutade. `--skip-files` hoppar över dem.

Kommandot avbryter innan något laddats upp om webbplatsen inte ryms i
gratisplanen: 20 000 filer, 25 MB per fil, 500 MB databas, 100 000 skrivna rader
per dygn, 10 GB PDF:er. Gränserna står i `website/cloudflare.py`.

## Köra lokalt

```bash
.venv/bin/python manage.py export_site       # i projektroten: skriver worker/build/
cd worker && npm install
npx wrangler d1 execute klubbat --local --yes --file build/database.sql
npx wrangler dev --port 8787
```

## Kontroller

```bash
npm run check                                # typer
../.venv/bin/python test/parity.py           # samma svar som Django (kräver wrangler dev)
```
