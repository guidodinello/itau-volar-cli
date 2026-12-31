import io
import json
import logging
import os
import urllib.error
from datetime import UTC, datetime

import pytest

from itau_volar import cli
from itau_volar.db import Product, Source, connect, db_path, record_run

from .ml_pages import OFFICIAL_STORE_LISTING, SEARCH_PAGE, SNAPSHOT, results_page
from .pages import gx_page


@pytest.fixture
def database(tmp_path, monkeypatch):
    path = tmp_path / "volar.db"
    monkeypatch.setenv("VOLAR_DB", str(path))
    connection = connect(path)
    record_run(
        connection,
        Source.TIENDA,
        "category:257",
        [
            Product(
                source=Source.TIENDA,
                id=1,
                name="Auriculares JBL Tune",
                currency="U$S",
                price=69.0,
                miles=2760,
                price_with_miles=35.0,
                url="https://example.test/1",
            ),
            Product(source=Source.TIENDA, id=2, name="Parlante JBL Go", currency="U$S", price=49.0),
        ],
        at=datetime(2026, 11, 20, 14, 30, tzinfo=UTC),
    )
    connection.close()


def test_search_json_prints_the_matching_products_as_data(database, capsys):
    exit_code = cli.main(["search", "auriculares", "--json"])

    products = json.loads(capsys.readouterr().out)
    assert exit_code == 0
    assert products == [
        {
            "source": "tienda",
            "id": 1,
            "name": "Auriculares JBL Tune",
            "category": None,
            "currency": "U$S",
            "price": 69.0,
            "miles": 2760,
            "price_with_miles": 35.0,
            "in_stock": None,  # Tienda Volar does not report stock
            "badges": None,
            "seller": None,
            "condition": None,
            "url": "https://example.test/1",
            "last_seen": "2026-11-20T14:30:00+00:00",
        }
    ]


def record_vouchers() -> None:
    connection = connect(db_path())
    record_run(
        connection,
        Source.VOLAR,
        "catalog",
        [
            Product(source=Source.VOLAR, id=10, name="Voucher cine", miles=500),
            Product(source=Source.VOLAR, id=11, name="Voucher cena", miles=900, in_stock=False),
        ],
    )
    connection.close()


def test_search_shows_stock_only_for_the_source_that_reports_it(database, capsys):
    record_vouchers()

    cli.main(["search", "--json"])
    stock = {p["id"]: p["in_stock"] for p in json.loads(capsys.readouterr().out)}
    assert stock == {1: None, 2: None, 10: True, 11: False}

    cli.main(["search"])
    header, *lines = capsys.readouterr().out.splitlines()[:-1]
    start = header.index("stock")
    cells = {line.split()[1]: line[start : start + len("stock")].strip() for line in lines}
    assert cells == {"1": "", "2": "", "10": "in", "11": "out"}


def test_changes_says_how_many_products_it_could_not_check(database, capsys, caplog):
    connection = connect(db_path())
    connection.execute("UPDATE observations SET currency = NULL")  # as a run saved before
    connection.commit()
    record_run(
        connection,
        Source.TIENDA,
        "category:257",
        [
            Product(source=Source.TIENDA, id=1, name="Auriculares", currency="U$S", price=60.0),
            Product(source=Source.TIENDA, id=2, name="Parlante", currency="U$S", price=49.0),
        ],
    )
    connection.close()

    assert cli.main(["changes", "tienda"]) == 0

    header, row, count = capsys.readouterr().out.splitlines()
    assert header.split() == ["change", "id", "name", "before", "before_in", "after", "after_in"]
    assert row.split() == ["not", "comparable", "1", "Auriculares"] + [
        "69",
        "?",
        "60",
        "U$S",
    ]
    assert count == "(1 rows)"
    assert "1 products have the same number in both runs" in caplog.text
    assert "the currency is missing in at least one run" in caplog.text
    assert "from now on" not in caplog.text


def test_search_matches_words_ignoring_accents_and_case(database, capsys):
    cli.main(["search", "AURICULÁRES", "jbl"])

    out = capsys.readouterr().out
    assert "Auriculares JBL Tune" in out
    assert "Parlante" not in out


def test_search_shows_the_day_each_product_was_last_seen(database, capsys):
    cli.main(["search", "auriculares"])

    header, row = capsys.readouterr().out.splitlines()[:2]
    assert header.split()[-1] == "last_seen"
    assert row.split()[-1] == "2026-11-20"


def test_show_json_prints_the_product_detail_as_data(web, capsys):
    page = gx_page(
        {
            "vPRODUCTUI": {
                "Info": {
                    "Id": 7,
                    "Name": "Auriculares",
                    "StandardPrice": "75",
                    "StandardPriceCurrencySymbol": "U$S",
                    "SellPointValue": "0.0125",
                }
            }
        }
    )
    web(lambda _url: page)

    exit_code = cli.main(["show", "7", "--json"])

    shown = json.loads(capsys.readouterr().out)
    assert exit_code == 0
    assert (shown["id"], shown["price"], shown["mile_value"]) == (7, 75.0, 0.0125)


def test_a_challenge_page_exits_with_the_blocked_code(web, caplog):
    web(lambda _url: "<title>Just a moment...</title>")

    assert cli.main(["show", "7"]) == 3
    assert "blocked" in caplog.text


@pytest.mark.parametrize("status", [403, 429])
def test_a_refusing_http_status_exits_with_the_blocked_code(web, status):
    def refuse(url):
        raise urllib.error.HTTPError(url, status, "refused", None, io.BytesIO())

    web(refuse)

    assert cli.main(["show", "7"]) == 3


def test_a_changed_layout_exits_with_the_generic_error_code(web, caplog):
    web(lambda _url: "<html>new design</html>")

    assert cli.main(["show", "7"]) == 1
    assert "layout probably changed" in caplog.text


def test_a_server_error_is_not_reported_as_blocked(web):
    def fail(url):
        raise urllib.error.HTTPError(url, 500, "boom", None, io.BytesIO())

    web(fail)

    assert cli.main(["show", "7"]) == 1


def saved_page(tmp_path, name: str, text: str, saved_at: datetime):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    os.utime(path, (saved_at.timestamp(), saved_at.timestamp()))
    return path


def test_import_stores_ml_pages_dated_when_they_were_saved(database, tmp_path, capsys):
    saved_at = datetime(2026, 11, 28, 3, 52, tzinfo=UTC)
    search = saved_page(tmp_path, "search.txt", SEARCH_PAGE, saved_at)
    listing = saved_page(tmp_path, "listing.txt", OFFICIAL_STORE_LISTING, saved_at)

    exit_code = cli.main(["import", "ml", str(search), str(listing)])

    cli.main(
        [
            "sql",
            "SELECT seller, currency, price, condition, last_seen FROM products "
            "WHERE source = 'ml' AND seller = 'GLIC' ORDER BY price",
        ]
    )
    assert exit_code == 0
    assert capsys.readouterr().out.splitlines()[1:3] == [
        "GLIC    $         6,672             2026-11-28T03:52:00+00:00",
        "GLIC    $         9,344  Nuevo      2026-11-28T03:52:00+00:00",
    ]


def test_import_skips_an_unreadable_file_but_keeps_the_others(database, tmp_path, caplog):
    saved_at = datetime(2026, 11, 28, tzinfo=UTC)
    snapshot = saved_page(tmp_path, "snapshot.txt", SNAPSHOT, saved_at)
    listing = saved_page(tmp_path, "listing.txt", OFFICIAL_STORE_LISTING, saved_at)

    exit_code = cli.main(["import", "ml", str(snapshot), str(listing)])

    rows = (
        connect(tmp_path / "volar.db")
        .execute("SELECT id FROM products WHERE source = 'ml'")
        .fetchall()
    )
    assert exit_code == 1
    assert "snapshot.txt: skipped" in caplog.text
    assert [row["id"] for row in rows] == [1519754514]


@pytest.fixture
def empty_database(tmp_path, monkeypatch):
    path = tmp_path / "volar.db"
    monkeypatch.setenv("VOLAR_DB", str(path))
    return path


def import_on(tmp_path, day: int, text: str) -> int:
    page = saved_page(tmp_path, f"day-{day}.txt", text, datetime(2026, 11, day, tzinfo=UTC))
    return cli.main(["import", "ml", str(page)])


def changed(capsys) -> list[list[str]]:
    """The (change, title) pairs `changes ml` prints."""
    capsys.readouterr()
    assert cli.main(["changes", "ml"]) == 0
    lines = capsys.readouterr().out.splitlines()
    if lines == ["(no rows)"]:
        return []
    return [[line.split()[0], " ".join(line.split()[2:4])] for line in lines[1:-1]]


def test_an_older_page_imported_last_does_not_replace_the_current_price(
    empty_database, tmp_path, capsys
):
    import_on(tmp_path, 28, OFFICIAL_STORE_LISTING.replace("9.344", "8.000"))
    import_on(tmp_path, 20, OFFICIAL_STORE_LISTING)

    [product] = (
        connect(empty_database)
        .execute("SELECT price, first_seen, last_seen FROM products")
        .fetchall()
    )
    assert tuple(product) == (8000.0, "2026-11-20T00:00:00+00:00", "2026-11-28T00:00:00+00:00")
    assert [change for change, _ in changed(capsys)] == ["cheaper"]


def test_importing_the_same_page_twice_stores_it_once(empty_database, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    assert import_on(tmp_path, 28, OFFICIAL_STORE_LISTING) == 0

    assert import_on(tmp_path, 28, OFFICIAL_STORE_LISTING) == 0

    assert "already imported" in caplog.text
    assert len(connect(empty_database).execute("SELECT * FROM runs").fetchall()) == 1


def test_a_page_imported_before_the_currency_was_saved_is_not_stored_again(
    empty_database, tmp_path, caplog
):
    caplog.set_level(logging.INFO)
    import_on(tmp_path, 28, OFFICIAL_STORE_LISTING)
    connection = connect(empty_database)
    connection.execute("UPDATE observations SET currency = NULL")
    connection.commit()

    import_on(tmp_path, 28, OFFICIAL_STORE_LISTING)

    assert "already imported" in caplog.text
    assert len(connection.execute("SELECT * FROM runs").fetchall()) == 1


def test_two_pages_of_a_search_saved_in_the_same_second_are_both_stored(empty_database, tmp_path):
    import_on(tmp_path, 28, results_page("beats", ("Auriculares Uno", "100")))
    import_on(tmp_path, 28, results_page("beats", ("Auriculares Dos", "200")))

    assert len(connect(empty_database).execute("SELECT * FROM runs").fetchall()) == 2


def test_a_search_page_never_reports_a_product_as_gone(empty_database, tmp_path, capsys):
    first = results_page("beats", ("Auriculares Uno", "100"))
    second = results_page("beats", ("Auriculares Dos", "200"))

    import_on(tmp_path, 1, first)
    import_on(tmp_path, 2, second)
    assert changed(capsys) == [["new", "Auriculares Dos"]]

    # Back to page 1: its products were seen before, so they are not new either.
    import_on(tmp_path, 3, first)
    assert changed(capsys) == []


def test_a_product_no_earlier_page_of_the_search_had_is_new(empty_database, tmp_path, capsys):
    import_on(tmp_path, 1, results_page("beats", ("Auriculares Uno", "100")))

    import_on(
        tmp_path,
        2,
        results_page("beats", ("Auriculares Uno", "100"), ("Auriculares Tres", "300")),
    )

    assert changed(capsys) == [["new", "Auriculares Tres"]]


def test_a_search_page_sorted_above_its_result_count_is_skipped(empty_database, tmp_path, caplog):
    assert import_on(tmp_path, 1, "Ordenar por\nBeats fit pro\n33 resultados") == 1

    assert "skipped" in caplog.text


def test_sync_does_not_offer_mercado_libre(capsys):
    with pytest.raises(SystemExit):
        cli.main(["sync", "ml"])

    assert "invalid choice: 'ml'" in capsys.readouterr().err
