# itau-volar-cli

Personal CLI to browse and compare what Itaú Volar miles can buy. It reads two public sites,
without login, and keeps a local SQLite history so price drops and new products show up.
Mercado Libre prices can be added from pages saved in a browser, to compare against.

| Source | Site | What it has | How it is read |
| --- | --- | --- | --- |
| `tienda` | tiendavolar.com.uy | Physical products, paid in cash and/or miles | `GXState` JSON embedded in each HTML page |
| `volar` | itauvolar.com.uy/volar | Vouchers and experiences, paid in miles | `POST /volar/api/catalog/search` |
| `ml` | mercadolibre.com.uy | Mercado Libre results and listings, to compare prices | Imported from page text saved in a browser (`volar import ml`); never fetched |

It never logs in: no miles balance, no redemptions.

## Use

```bash
uv sync
uv run volar sync                  # Tecnología (category 257) + the Volar catalog, ~1 minute
uv run volar sync tienda --category 0   # whole Tienda Volar store
uv run volar search auriculares jbl --max-price 150
uv run volar show 1595883          # live product page: brand, specs, stock, max miles
uv run volar changes tienda        # what changed since the previous sync
uv run volar sql "SELECT name, price FROM products WHERE source = 'tienda' ORDER BY price LIMIT 5"
uv run volar import ml ~/.firefox-mcp/output/page-text-*.txt   # Mercado Libre pages, see below
```

`search` and `show` take `--json` for structured output. `search` includes `last_seen`: a product
with an old date was not in the latest runs, so its price and stock may be out of date.

Exit codes: `0` ok, `1` error (network, HTTP error, unreadable or incomplete answer, database),
`3` the site refused or challenged the request.

The database lives at `~/.local/share/itau-volar/volar.db` (override with `VOLAR_DB`).
Tables: `products` (current state), `runs`, `observations` (one row per product per sync).
When a new version needs to change an existing database, it first copies it to
`volar.db.before-update-<UTC time>` in the same folder.
`search` and `sql` match accents loosely through the `fold()` SQL function.

## What `changes` reports

It compares each product's cash price or, only when it has no cash price, its miles.

| Change | Meaning |
| --- | --- |
| `new`, `gone` | The product is in only one of the two runs. |
| `restocked`, `out of stock` | `volar` only. The Tienda Volar list that `sync` stores has no stock (`volar show` reads it from the live page), and neither do saved Mercado Libre pages. |
| `cheaper`, `pricier` | Both runs have the price in the same currency, or, for `volar`, both in miles. |
| `not comparable` | Anything else: another currency, cash on one side and miles on the other, no price on one side, a currency that wasn't saved (shown as `?`), or different `tienda` miles without a cash price (they are only part of a miles + cash split). |

Runs saved by an earlier version have no currency, and it is never guessed. When a price has the
same number in both runs and at least one currency is missing, the product is not listed; a line
on stderr says how many there are.

For `tienda` and `ml`, `search` leaves the stock blank (`null` with `--json`). In `sql`, their
`in_stock` column is always 1 and means nothing.

## When a sync is refused

A sync stores a source only if it read all of it, because `changes` reports whatever is missing
as gone. When it can't, it stores nothing for that source and says why:

| Message | Exit | What to do |
| --- | --- | --- |
| `tienda: incomplete: the total changed from 550 to 549 during the walk; that source stored nothing. Run the sync again.` | 1 | Run it again: a product entered or left the store during the walk. |
| `tienda: incomplete: read 549 of 550 products; ...` | 1 | Run it again. If it keeps failing with the same numbers, the site's own total is wrong; open an issue. |
| `could not read the page: ...` | 1 | The site changed its layout. The parser needs a fix. |
| `network error: ...` or `the site answered HTTP 500 ...` | 1 | Run it again later. |
| `blocked: ...` | 3 | Wait a while, raise `--delay`, or check whether a VPN is on. |

An empty list is refused as incomplete too, so a category with no products always exits 1. In a
default `sync`, Tienda Volar is stored before the Volar catalog is read, and a failed Tienda
sync ends the command before Volar.

## Mercado Libre

Mercado Libre refuses plain HTTP clients, so `volar` never requests it. Open the page in
Firefox (the [Firefox MCP](https://github.com/mozilla/firefox-mcp) works: `get_page_text`
with `saveTo` writes the visible text to `~/.firefox-mcp/output/`), then import the files.
Each file becomes one run, dated by the file's modification time. Files can be imported in any
order: an older page adds history without replacing current prices. A page already imported (same
search or publication, date and prices) is not stored twice.

A saved page shows only part of a search, so `changes ml` never reports a product as gone, and
reports it as new only if no earlier import of that search had it. It compares only the last two
imported pages of a search, so a price change on a product the previous page did not have is not
shown.

- **Search pages** (`listado.mercadolibre.com.uy/<query>`) give one row per result card: title,
  seller, current price. The text has no item links, ids or condition, so a row's id is a hash
  of title and seller, its `url` is the search page, and **it may be a used item**.
- **Listing pages** (one publication) give the publication number, a direct link
  (`articulo.mercadolibre.com.uy/MLU-<n>`), the seller and the condition (Nuevo/Usado).
- Anything else (a snapshot, another site) is skipped with an error and stores nothing.
- Dollar prices use Tienda Volar's `U$S`; peso prices are `$` in both sources.

## Things worth knowing

- **Miles have a fixed value in Tienda Volar.** The product page gives it (`SellPointValue`,
  U$S 0.0125 per mile when checked on 2026-11-17), and the slider only chooses how much of the
  price to cover. A good deal there is a low cash price compared with other shops, not a
  particular miles split. In `products`, `miles` and `price_with_miles` are the split the card
  advertises (about half), not the maximum.
- **Requests are sequential and one second apart.** Tienda Volar's footer says product and
  price data is for strictly personal use and forbids collecting it for reproduction or resale.
  Keep this tool personal and low-volume.
- **All parsers depend on undocumented page structure.** A missing field or an unexpected price
  format is an error, never an empty price in the history.

## Develop

```bash
uv run pytest
uv run ruff check .
```
