# Klubbat på Cloudflare

Den publika webbplatsen. Django på den egna datorn är huvudkällan: där sker
insamling, tolkning och administration, och därifrån exporteras allt som visas.

| Del | Innehåll |
|---|---|
| Statiska filer (`build/public/`) | Alla sidor utom sök och listor, sidskal, CSS, JS |
| Worker (`src/`) | Sök, listorna Röstningar och Beslut |
| D1 `klubbat` | Sökindex, sidtexter, färdig HTML per röstning och beslut |

PDF:erna ligger inte här: den publika webbplatsen länkar till originalen hos
kommunerna, och de bevarade kopiorna i `data/originals/` finns bara lokalt.
`manage.py check_links` visar om någon länk har slutat fungera. Tidigare kod för
att lägga PDF:erna i R2 finns i git (commit 93919db).

HTML:en renderas av Djangos mallar (`publishing/export.py`), utom sökresultaten
som renderas i `src/search.ts`. Workern filtrerar, bläddrar och fyller i sidskalen
vid `<!--slot:namn-->`. `schema.sql` används både av exporten och av testerna.

## Publicera

```bash
cd worker && npm install && npx wrangler login       # första gången
.venv/bin/python manage.py publish --dry-run         # i projektroten: visar vad som skulle laddas upp
.venv/bin/python manage.py publish
```

Bara det som ändrats laddas upp. `data/publish-state.json` minns vad som är
publicerat; saknas den, eller stämmer den inte med databasen hos Cloudflare,
laddas hela databasen upp igen (cirka 61 000 av gratisplanens 100 000
radskrivningar per dygn).

Kommandot avbryter innan något laddats upp om webbplatsen inte ryms i
gratisplanen: 20 000 filer, 25 MB per fil, 500 MB databas och 100 000
skrivna rader per dygn. Gränserna står i `publishing/cloudflare.py`.

## Köra lokalt

```bash
.venv/bin/python manage.py preview               # i projektroten: bygger och startar http://localhost:8787/
.venv/bin/python manage.py preview --no-build    # visar det senaste bygget
```

Ändringar i `src/` syns direkt medan den kör. Ändrade mallar, stilar och data
kräver ett nytt bygge.

## Kontroller

```bash
npm run check                                # typer
npm test                                     # kör Workern mot en liten databas i minnet
npm run --silent evaluate > ../docs/search_evaluation.md   # hur väl ordformerna träffar (kräver preview)
../.venv/bin/python ../manage.py check_site [URL]          # jämför en webbplats i drift med senaste bygget
```
