# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- `volar sync` downloads Tienda Volar (one category, Tecnología by default) and the Itaú
  Volar catalog into a local SQLite history.
- `volar search`, `show`, `changes` and `sql` to query it; `search` and `show` take `--json`.
- Blocked or challenged requests exit with code 3, separate from parse errors (code 1).
- dev-standards baseline: CI, pre-commit, Dependabot.
- `volar import ml` stores Mercado Libre search and listing pages saved as text (for example
  by the Firefox MCP), so their prices can be queried next to Tienda Volar's. Products gain
  `seller` and `condition` columns; existing databases get them on first use.
- Each observation keeps the currency of its price. Existing databases get the column on first
  use, after being copied to `volar.db.before-update-<UTC time>`; older rows stay unknown.

### Changed
- `volar sync` only offers the sources it can download (`tienda`, `volar`).
- Requires Python 3.15.
- Logging goes through the shared `logger` package, still on stderr.
- `volar sync` stores a source only if it read the whole list the site announced; otherwise it
  stores nothing for it and exits 1. An empty list is refused too.
- `volar search` shows `last_seen`.
- `volar changes ml` never reports "gone", and reports "new" only if no earlier import of that
  search had the product.
- `volar changes` shows the unit on each side (`before_in`, `after_in`).
- `search` and `changes` only use stock for `volar`; `search --json` gives `in_stock: null` for
  `tienda` and `ml`.

### Fixed
- A missing field or an unexpected price format is now an error instead of an empty or wrong
  price in the history.
- Volar challenge pages exit 3, and dropped connections and unexpected answers exit 1, instead
  of ending in a traceback.
- Importing an older page after a newer one no longer replaces current values, and `changes`
  compares runs by date instead of import order.
- Importing the same page twice stores it once, and `changes ml` does not compare a page with
  copies of itself that an earlier version stored.
- `volar changes` no longer calls a change of currency, of cash to miles or to no price
  "cheaper" or "pricier": it says "not comparable". The same goes for Tienda Volar miles without
  a cash price, which are only part of a miles + cash split.
