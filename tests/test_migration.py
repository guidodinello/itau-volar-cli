"""Opening a database made by the previous version adds `observations.currency`, safely."""

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest

from itau_volar import cli, db
from itau_volar.db import connect

# The tables as the previous version created them. Frozen on purpose: do not build from db.py.
PREVIOUS_SCHEMA = """
CREATE TABLE products (
    source TEXT NOT NULL,
    id INTEGER NOT NULL,
    name TEXT NOT NULL,
    category TEXT,
    url TEXT,
    currency TEXT,
    price REAL,
    miles INTEGER,
    price_with_miles REAL,
    in_stock INTEGER NOT NULL DEFAULT 1,
    badges TEXT,
    seller TEXT,
    condition TEXT,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    PRIMARY KEY (source, id)
);
CREATE TABLE runs (
    run_id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    scope TEXT NOT NULL,
    started_at TEXT NOT NULL,
    product_count INTEGER NOT NULL
);
CREATE TABLE observations (
    run_id INTEGER NOT NULL REFERENCES runs(run_id),
    source TEXT NOT NULL,
    id INTEGER NOT NULL,
    price REAL,
    miles INTEGER,
    in_stock INTEGER NOT NULL,
    PRIMARY KEY (run_id, source, id)
);
INSERT INTO products (source, id, name, currency, price, first_seen, last_seen) VALUES
    ('tienda', 1, 'made-up speaker', 'U$S', 49, '2026-11-01', '2026-11-02'),
    ('tienda', 2, 'made-up kettle', '$', 3900, '2026-11-01', '2026-11-02');
INSERT INTO runs VALUES (1, 'tienda', 'category:257', '2026-11-01', 2),
    (2, 'tienda', 'category:257', '2026-11-02', 2);
INSERT INTO observations VALUES (1, 'tienda', 1, 50, NULL, 1), (1, 'tienda', 2, 3900, NULL, 1),
    (2, 'tienda', 1, 49, NULL, 1), (2, 'tienda', 2, 3900, NULL, 1);
"""


@pytest.fixture
def previous(tmp_path) -> Path:
    path = tmp_path / "volar.db"
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript(PREVIOUS_SCHEMA)
    return path


def rows(path: Path) -> dict[str, list[tuple]]:
    """Read with plain sqlite, which never updates the database."""
    with closing(sqlite3.connect(path)) as connection:
        return {
            table: connection.execute(f"SELECT * FROM {table} ORDER BY 1, 2, 3").fetchall()
            for table in ("products", "runs", "observations")
        }


def columns(path: Path) -> list[str]:
    with closing(sqlite3.connect(path)) as connection:
        return [row[1] for row in connection.execute("PRAGMA table_info(observations)")]


def copies(path: Path) -> list[Path]:
    return sorted(path.parent.glob(f"{path.name}.before-update-*"))


def test_an_existing_database_keeps_every_row_and_no_currency_is_guessed(previous):
    before = rows(previous)

    connect(previous).close()

    after = rows(previous)
    assert after["products"] == before["products"]
    assert after["runs"] == before["runs"]
    # Even where `products` says U$S.
    assert after["observations"] == [(*row, None) for row in before["observations"]]


def test_the_database_is_copied_once_before_it_is_updated(previous):
    before = rows(previous)

    connect(previous).close()
    connect(previous).close()

    [copy] = copies(previous)
    assert rows(copy) == before
    assert "currency" not in columns(copy)


def test_a_new_database_is_not_copied(tmp_path):
    path = tmp_path / "volar.db"

    connect(path).close()
    connect(path).close()

    assert copies(path) == []
    assert "currency" in columns(path)


def test_an_update_that_stops_halfway_leaves_the_old_table(previous, monkeypatch):
    before = rows(previous)
    with monkeypatch.context() as patch:
        # The first column is added, then SQLite refuses the second.
        patch.setattr(
            db, "_ADDED_COLUMNS", {"observations": {"currency": "TEXT", "x": "TEXT NOT NULL"}}
        )
        with pytest.raises(sqlite3.OperationalError):
            connect(previous)

    assert "currency" not in columns(previous)
    assert rows(previous) == before

    connect(previous).close()
    assert "currency" in columns(previous)


def test_a_failed_copy_stops_the_command_and_changes_nothing(previous, monkeypatch, caplog):
    before = rows(previous)
    monkeypatch.setenv("VOLAR_DB", str(previous))

    def full(self, target):
        raise OSError("no space left on device")

    monkeypatch.setattr(Path, "rename", full)

    assert cli.main(["changes", "tienda"]) == 1

    assert "could not copy the database" in caplog.text
    assert "currency" not in columns(previous)
    assert rows(previous) == before
    assert list(previous.parent.iterdir()) == [previous]


def test_two_commands_opening_an_old_database_at_once_update_it_once(previous, monkeypatch):
    second_has_looked = threading.Event()
    copy, missing = db._copy_database, db._missing_columns
    second = None

    def looking(connection):
        found = missing(connection)
        if threading.current_thread() is not threading.main_thread():
            second_has_looked.set()
        return found

    with ThreadPoolExecutor(max_workers=1) as pool:

        def copy_while_another_opens(path):
            nonlocal second
            if second is None:
                # It sees the column missing while this one holds the write lock.
                second = pool.submit(lambda: connect(previous).close())
                assert second_has_looked.wait(timeout=5)
            copy(path)

        monkeypatch.setattr(db, "_missing_columns", looking)
        monkeypatch.setattr(db, "_copy_database", copy_while_another_opens)
        connect(previous).close()
        second.result(timeout=10)

    assert len(copies(previous)) == 1
    assert "currency" in columns(previous)


def test_the_previous_version_can_still_write_to_an_updated_database(previous):
    connect(previous).close()

    with closing(sqlite3.connect(previous)) as connection, connection:
        connection.execute(
            "INSERT INTO observations (run_id, source, id, price, miles, in_stock) "
            "VALUES (3, 'tienda', 1, 45, NULL, 1)"
        )

    assert rows(previous)["observations"][-1] == (3, "tienda", 1, 45, None, 1, None)
