# Webbplatsen

Bygger Klubbats webbplats av `data/db.sqlite3` och publicerar den hos Cloudflare.
Insamlingen sköts av `ingest/` och beskrivs i projektets README.

| Del | Innehåll |
|---|---|
| Statiska filer (`build/public/`) | Möten, dokument, ledamöter, partier och övriga fasta sidor, stilar och skript |
| Worker (`src/worker/`) | Sök, listorna Röstningar och Beslut, ärenden, ärendepunkter |
| D1 `klubbat` (`schema.sql`) | Sökindex, sidtexter och innehållet till Workerns sidor |

Mallarna i `src/templates/` används både av bygget och av Workern. De får
färdiga data och ställer inga frågor själva; frågorna mot databasen finns i
`src/data/`.

PDF:erna ligger inte här: webbplatsen länkar till originalen hos kommunerna, och
de bevarade kopiorna i `data/originals/` finns bara lokalt.
`python -m ingest check_links` visar om någon länk har slutat fungera.

## Köra lokalt

```bash
npm ci              # första gången, kräver Node 26
npm run dev         # bygger och startar http://localhost:8787/
npm run build       # bygger bara
```

Ändringar i `src/worker/` och `src/templates/` syns direkt på Workerns sidor.
De statiska sidorna, stilarna och data kräver ett nytt bygge.

## Publicera

```bash
npx wrangler login             # första gången
npm run publish -- --dry-run   # visar vad som skulle laddas upp
npm run publish
```

Bara det som ändrats laddas upp. `data/publish-state.json` minns vad som är
publicerat; saknas den, eller stämmer den inte med databasen hos Cloudflare,
laddas hela databasen upp igen (cirka 62 000 av gratisplanens 100 000
radskrivningar per dygn). Under en sådan uppladdning visar Workerns sidor ett
meddelande om att de snart är tillbaka.

Kommandot avbryter innan något laddats upp om webbplatsen inte ryms i
gratisplanen. Gränserna står i `src/build/limits.ts`.

## Kontroller

```bash
npm run types                  # typer
npm test                       # kör bygget och Workern mot små databaser i minnet
npm run check [-- URL]         # jämför en webbplats i drift med senaste bygget
npm run --silent evaluate > ../docs/search_evaluation.md   # hur väl ordformerna träffar (kräver ett bygge)
```
