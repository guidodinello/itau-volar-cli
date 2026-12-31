"""SQLite store: the current product list plus one observation per product per sync.

Observations are what make price drops, new products and restocks visible.
"""

import json
import os
import sqlite3
import unicodedata
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from logger import get_logger

log = get_logger("volar")

DB_PATH_ENV = "VOLAR_DB"
DEFAULT_DB_PATH = Path.home() / ".local" / "share" / "itau-volar" / "volar.db"


class Source(StrEnum):
    TIENDA = "tienda"
    VOLAR = "volar"
    ML = "ml"  # Mercado Libre: imported from saved pages (`volar import`), never synced


# A sync stores a run only when it read its whole scope, so only these sources can tell that
# a product is gone. A saved Mercado Libre page shows part of a search.
SYNCABLE_SOURCES = (Source.TIENDA, Source.VOLAR)

# What `sync` and `import` store says whether a product is in stock only for these sources. The
# Tienda Volar list has no stock (`volar show` reads it from the live page). The others store the
# column's default, which `search` and `changes` ignore.
STOCK_SOURCES = (Source.VOLAR,)

# Sources whose miles are the whole price, so two amounts can be ranked. On a Tienda Volar card
# they are one part of a miles + cash split.
MILES_PRICE_SOURCES = (Source.VOLAR,)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    source TEXT NOT NULL,
    id INTEGER NOT NULL,
    name TEXT NOT NULL,
    category TEXT,
    url TEXT,
    currency TEXT,
    price REAL,              -- cash price; NULL for miles-only products
    miles INTEGER,           -- volar: full cost in miles; tienda: miles in the card's split
    price_with_miles REAL,   -- tienda: cash left to pay when using `miles`
    in_stock INTEGER NOT NULL DEFAULT 1,
    badges TEXT,
    seller TEXT,             -- ml only
    condition TEXT,          -- ml only: Nuevo / Usado / Reacondicionado, when the page says
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    PRIMARY KEY (source, id)
);
CREATE TABLE IF NOT EXISTS runs (
    run_id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    scope TEXT NOT NULL,     -- what was synced, e.g. 'category:257'; runs compare within a scope
    started_at TEXT NOT NULL,
    product_count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS observations (
    run_id INTEGER NOT NULL REFERENCES runs(run_id),
    source TEXT NOT NULL,
    id INTEGER NOT NULL,
    price REAL,
    miles INTEGER,
    in_stock INTEGER NOT NULL,
    currency TEXT,           -- of `price` in this run; NULL means unknown
    PRIMARY KEY (run_id, source, id)
);
"""

# Columns added after the first release: `CREATE TABLE IF NOT EXISTS` skips existing
# databases, so these get added with ALTER TABLE when missing.
_ADDED_COLUMNS = {
    "products": {"seller": "TEXT", "condition": "TEXT"},
    "observations": {"currency": "TEXT"},
}


@dataclass(frozen=True, slots=True)
class Product:
    source: Source
    id: int
    name: str
    category: str | None = None
    url: str | None = None
    currency: str | None = None
    price: float | None = None
    miles: int | None = None
    price_with_miles: float | None = None
    in_stock: bool = True
    badges: str | None = None
    seller: str | None = None
    condition: str | None = None


def db_path() -> Path:
    return Path(os.environ.get(DB_PATH_ENV) or DEFAULT_DB_PATH)


def fold(text: str | None) -> str:
    """Lowercase and strip accents, so 'tecnologia' matches 'Tecnología'."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    try:
        connection.row_factory = sqlite3.Row
        connection.create_function("fold", 1, fold, deterministic=True)
        connection.executescript(_SCHEMA)
        if _missing_columns(connection):
            _add_columns(connection, path)
    except BaseException:
        connection.close()  # releases the write lock a failed update may hold
        raise
    return connection


def _missing_columns(connection: sqlite3.Connection) -> list[tuple[str, str, str]]:
    missing = []
    for table, columns in _ADDED_COLUMNS.items():
        existing = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
        missing += [(table, name, kind) for name, kind in columns.items() if name not in existing]
    return missing


def _add_columns(connection: sqlite3.Connection, path: Path) -> None:
    """Update an existing database in one transaction, after copying it."""
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        # Again, now holding the write lock: another command may have just done it.
        missing = _missing_columns(connection)
        if not missing:
            return
        _copy_database(path)
        for table, column, kind in missing:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")


def _copy_database(path: Path) -> None:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    copy = path.with_name(f"{path.name}.before-update-{stamp}")
    partial = copy.with_name(f"{copy.name}.partial")
    try:
        with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(partial)) as target:
            source.backup(target)
        partial.rename(copy)
    except OSError as error:
        raise sqlite3.OperationalError(
            f"could not copy the database before updating it: {error}"
        ) from error
    finally:
        partial.unlink(missing_ok=True)  # already gone when the copy worked
    log.info("copied the database to %s before updating it", copy)


def _timestamp(at: datetime) -> str:
    return at.isoformat(timespec="seconds")


# Whether two runs are one import is decided without the currency, here and in
# `already_recorded`: a page imported before it was saved must still match its own rows.
def _observations(connection: sqlite3.Connection, run_id: int) -> set[tuple]:
    rows = connection.execute(
        "SELECT id, price, miles, in_stock FROM observations WHERE run_id = ?", (run_id,)
    )
    return {tuple(row) for row in rows}


def _same_import_ids(
    connection: sqlite3.Connection,
    source: str,
    scope: str,
    started_at: str,
    observations: set[tuple],
) -> list[int]:
    """The stored runs that are one import: same scope, date and observations."""
    same_date = connection.execute(
        "SELECT run_id FROM runs WHERE source = ? AND scope = ? AND started_at = ?",
        (source, scope, started_at),
    ).fetchall()
    return [
        run["run_id"]
        for run in same_date
        if _observations(connection, run["run_id"]) == observations
    ]


def already_recorded(
    connection: sqlite3.Connection,
    source: Source,
    scope: str,
    products: list[Product],
    at: datetime,
) -> bool:
    """Whether a run with this date and these observations is stored.

    The currency isn't compared.
    """
    observations = {(p.id, p.price, p.miles, p.in_stock) for p in products}
    return bool(_same_import_ids(connection, source, scope, _timestamp(at), observations))


def record_run(
    connection: sqlite3.Connection,
    source: Source,
    scope: str,
    products: list[Product],
    at: datetime | None = None,
) -> int:
    """Store one sync: upsert the products and add an observation for each.

    `at` is when the sync happened; it defaults to the current time. A run older than
    what a product already holds only extends its history: current values stay.
    """
    now = _timestamp(at or datetime.now(UTC))
    with connection:
        run_id = connection.execute(
            "INSERT INTO runs (source, scope, started_at, product_count) VALUES (?, ?, ?, ?)",
            (source, scope, now, len(products)),
        ).lastrowid
        for p in products:
            connection.execute(
                """
                INSERT INTO products (source, id, name, category, url, currency, price, miles,
                                      price_with_miles, in_stock, badges, seller, condition,
                                      first_seen, last_seen)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (source, id) DO UPDATE SET
                    name = excluded.name,
                    category = COALESCE(excluded.category, products.category),
                    url = excluded.url, currency = excluded.currency, price = excluded.price,
                    miles = excluded.miles, price_with_miles = excluded.price_with_miles,
                    in_stock = excluded.in_stock, badges = excluded.badges,
                    seller = excluded.seller,
                    condition = COALESCE(excluded.condition, products.condition),
                    last_seen = excluded.last_seen
                WHERE excluded.last_seen >= products.last_seen
                """,
                (
                    p.source,
                    p.id,
                    p.name,
                    p.category,
                    p.url,
                    p.currency,
                    p.price,
                    p.miles,
                    p.price_with_miles,
                    p.in_stock,
                    p.badges,
                    p.seller,
                    p.condition,
                    now,
                    now,
                ),
            )
            # What an older run can still add; a no-op after a newer one.
            connection.execute(
                """
                UPDATE products SET first_seen = MIN(first_seen, ?),
                    category = COALESCE(category, ?), condition = COALESCE(condition, ?)
                WHERE source = ? AND id = ?
                """,
                (now, p.category, p.condition, p.source, p.id),
            )
            connection.execute(
                "INSERT INTO observations (run_id, source, id, price, miles, in_stock, currency) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (run_id, p.source, p.id, p.price, p.miles, p.in_stock, p.currency),
            )
    if run_id is None:
        raise RuntimeError("sqlite did not return a run id")
    return run_id


def _copies_of(connection: sqlite3.Connection, run: sqlite3.Row) -> str:
    """The run ids holding the same import as `run`, as a JSON list to leave out of its past.

    Earlier versions stored a page again on each import. Two syncs are never copies.
    """
    if run["source"] in SYNCABLE_SOURCES:
        return "[]"
    observations = _observations(connection, run["run_id"])
    return json.dumps(
        _same_import_ids(connection, run["source"], run["scope"], run["started_at"], observations)
    )


@dataclass(frozen=True, slots=True)
class Changes:
    """What differs between the newest run of a source and the previous one of its scope."""

    previous: sqlite3.Row
    newest: sqlite3.Row
    rows: list[sqlite3.Row]
    unchecked: int  # same number in both runs, but at least one did not save the currency


def changes(connection: sqlite3.Connection, source: Source) -> Changes | None:
    """What changed for `source`, or None when there are no two runs to compare."""
    runs = _last_two_runs(connection, source)
    if runs is None:
        return None
    previous, newest = runs
    compared = connection.execute(
        _CHANGES_SQL,
        {
            "old": previous["run_id"],
            "new": newest["run_id"],
            "source": newest["source"],
            "scope": newest["scope"],
            "started_at": newest["started_at"],
            "complete": newest["source"] in SYNCABLE_SOURCES,
            "stock": newest["source"] in STOCK_SOURCES,
            "miles_are_price": newest["source"] in MILES_PRICE_SOURCES,
            "copies": _copies_of(connection, newest),
        },
    ).fetchall()
    rows = [row for row in compared if row["change"] != _UNCHECKED]
    return Changes(previous, newest, rows, unchecked=len(compared) - len(rows))


def _last_two_runs(
    connection: sqlite3.Connection, source: Source
) -> tuple[sqlite3.Row, sqlite3.Row] | None:
    """The newest run of `source` and the previous run with the same scope.

    Newest by date, not by insertion: pages can be imported in any order.
    """
    newest = connection.execute(
        "SELECT * FROM runs WHERE source = ? ORDER BY started_at DESC, run_id DESC LIMIT 1",
        (source,),
    ).fetchone()
    if newest is None:
        return None
    previous = connection.execute(
        "SELECT * FROM runs WHERE source = ? AND scope = ? AND (started_at, run_id) < (?, ?) "
        "AND run_id NOT IN (SELECT value FROM json_each(?)) "
        "ORDER BY started_at DESC, run_id DESC LIMIT 1",
        (
            source,
            newest["scope"],
            newest["started_at"],
            newest["run_id"],
            _copies_of(connection, newest),
        ),
    ).fetchone()
    return None if previous is None else (previous, newest)


_UNCHECKED = "unchecked"

# Each run is compared by its cash price in its currency or, only without a cash price, by its
# miles. Only the same unit is ranked, and miles only where they are the whole price; an unknown
# currency matches nothing, not even another unknown one. A NULL `change` is nothing to report.
#
# A partial run proves nothing by leaving a product out: no 'gone', and 'new' only when no
# earlier run of the scope had it.
_CHANGES_SQL = f"""
WITH sides AS (
  SELECT p.id, p.name,
         old.id IS NOT NULL AS was_listed, new.id IS NOT NULL AS is_listed,
         old.in_stock AS was_in_stock, new.in_stock AS is_in_stock,
         old.price IS NOT NULL AS was_cash, new.price IS NOT NULL AS is_cash,
         old.currency AS old_currency, new.currency AS new_currency,
         CAST(COALESCE(old.price, old.miles) AS REAL) AS before,
         CAST(COALESCE(new.price, new.miles) AS REAL) AS after
  FROM products p
  LEFT JOIN observations old ON old.source = p.source AND old.id = p.id AND old.run_id = :old
  LEFT JOIN observations new ON new.source = p.source AND new.id = p.id AND new.run_id = :new
  WHERE p.source = :source
    AND (old.id IS NOT NULL OR new.id IS NOT NULL)
    AND (:complete OR new.id IS NOT NULL)
    AND (:complete OR old.id IS NOT NULL OR NOT EXISTS (
          SELECT 1 FROM observations seen JOIN runs ON runs.run_id = seen.run_id
          WHERE seen.source = p.source AND seen.id = p.id AND runs.scope = :scope
            AND (runs.started_at, runs.run_id) < (:started_at, :new)
            AND runs.run_id NOT IN (SELECT value FROM json_each(:copies))))
),
compared AS (
  SELECT *,
         CASE
           WHEN NOT was_listed THEN 'new'
           WHEN NOT is_listed THEN 'gone'
           WHEN :stock AND is_in_stock AND NOT was_in_stock THEN 'restocked'
           WHEN :stock AND was_in_stock AND NOT is_in_stock THEN 'out of stock'
           WHEN before IS NULL AND after IS NULL THEN NULL
           WHEN was_cash AND is_cash AND old_currency = new_currency
             OR NOT was_cash AND NOT is_cash AND before IS NOT NULL AND after IS NOT NULL
               AND (:miles_are_price OR before = after)
             THEN CASE WHEN after < before THEN 'cheaper' WHEN after > before THEN 'pricier' END
           WHEN was_cash AND is_cash AND before = after
             AND (old_currency IS NULL OR new_currency IS NULL) THEN '{_UNCHECKED}'
           ELSE 'not comparable'
         END AS change
  FROM sides
)
SELECT change, id, name,
       before,
       CASE WHEN was_cash THEN COALESCE(old_currency, '?')
            WHEN before IS NOT NULL THEN 'miles' END AS before_in,
       after,
       CASE WHEN is_cash THEN COALESCE(new_currency, '?')
            WHEN after IS NOT NULL THEN 'miles' END AS after_in
FROM compared
WHERE change IS NOT NULL
ORDER BY change, name
"""
