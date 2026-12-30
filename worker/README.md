# Klubbat på Cloudflare

Den publika webbplatsen. Django på den egna datorn är huvudkällan: där sker
insamling, tolkning och administration, och därifrån exporteras allt som visas.

| Del | Innehåll |
|---|---|
| Statiska filer (`build/public/`) | Sidskal, CSS, JS |
| Worker (`src/`) | Sök, listorna Röstningar och Beslut, bevarade PDF:er |
| D1 `klubbat` | Sökindex, sidtexter, färdig HTML per röstning och beslut |
| R2 `klubbat-originals` | Original-PDF:er, med samma sökväg som i `data/originals/` |

All HTML renderas av Djangos mallar (`website/publish.py`). Workern filtrerar,
bläddrar och fyller i avsnitten `<!--slot:namn-->`. Sökresultaten är undantaget:
`src/search.ts` motsvarar `_results.html`, och `src/forms.ts`, `src/query.ts`
och `src/search.ts` motsvarar modulerna i `search/`. Ändras de ska båda ändras.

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
