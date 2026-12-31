from dataclasses import replace
from datetime import UTC, datetime

import pytest

from itau_volar.db import Product, Source, changes, connect, fold, record_run


@pytest.fixture
def connection(tmp_path):
    connection = connect(tmp_path / "volar.db")
    yield connection
    connection.close()


def tienda_product(
    pid: int, price: float | None, *, currency: str | None = "U$S", miles: int | None = None
) -> Product:
    return Product(
        source=Source.TIENDA,
        id=pid,
        name=f"producto {pid}",
        currency=currency,
        price=price,
        miles=miles,
    )


def volar_product(pid: int, miles: int, *, in_stock: bool = True) -> Product:
    return Product(
        source=Source.VOLAR, id=pid, name=f"producto {pid}", miles=miles, in_stock=in_stock
    )


def reported(connection, source=Source.TIENDA) -> set[tuple]:
    rows = changes(connection, source).rows
    return {(row["change"], row["id"], row["before"], row["after"]) for row in rows}


def test_fold_ignores_case_and_accents():
    assert fold("Tecnología") == fold("TECNOLOGIA") == "tecnologia"


def test_changes_report_every_kind_of_difference_between_two_syncs(connection):
    record_run(
        connection,
        Source.VOLAR,
        "catalog",
        [
            volar_product(1, 100),
            volar_product(2, 100),
            volar_product(3, 100),
            volar_product(4, 100),
            volar_product(5, 100, in_stock=False),
            volar_product(6, 100),
            volar_product(7, 100),
        ],
    )
    record_run(
        connection,
        Source.VOLAR,
        "catalog",
        [
            volar_product(1, 100),
            volar_product(2, 80),
            volar_product(3, 120),
            volar_product(5, 100),
            volar_product(6, 100, in_stock=False),
            volar_product(8, 50),
        ],
    )

    assert reported(connection, Source.VOLAR) == {
        ("cheaper", 2, 100, 80),
        ("pricier", 3, 100, 120),
        ("gone", 4, 100, None),
        ("restocked", 5, 100, 100),
        ("out of stock", 6, 100, 100),
        ("gone", 7, 100, None),
        ("new", 8, None, 50),
    }


@pytest.mark.parametrize("source", [Source.TIENDA, Source.ML])
def test_a_source_that_does_not_report_stock_never_shows_it_changing(connection, source):
    for in_stock in (True, False, True):
        product = Product(source=source, id=1, name="x", currency="$", price=10, in_stock=in_stock)
        record_run(connection, source, "scope", [product])

        if in_stock is False:
            assert reported(connection, source) == set()

    assert reported(connection, source) == set()


def after_two_syncs(connection, before: Product, after: Product):
    record_run(connection, Source.TIENDA, "category:257", [before])
    record_run(connection, Source.TIENDA, "category:257", [after])
    return changes(connection, Source.TIENDA)


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        pytest.param(
            tienda_product(1, 100),
            tienda_product(1, 3900, currency="$"),
            ("not comparable", 100, "U$S", 3900, "$"),
            id="dollars-to-pesos",
        ),
        pytest.param(
            tienda_product(1, 75),
            tienda_product(1, None, miles=3000),
            ("not comparable", 75, "U$S", 3000, "miles"),
            id="cash-to-miles",
        ),
        pytest.param(
            tienda_product(1, None, miles=3000),
            tienda_product(1, 75),
            ("not comparable", 3000, "miles", 75, "U$S"),
            id="miles-to-cash",
        ),
        pytest.param(
            tienda_product(1, 50),
            tienda_product(1, None),
            ("not comparable", 50, "U$S", None, None),
            id="price-to-no-price",
        ),
        pytest.param(
            tienda_product(1, 9),
            tienda_product(1, 9, currency="$"),
            ("not comparable", 9, "U$S", 9, "$"),
            id="same-number-another-currency",
        ),
        pytest.param(
            tienda_product(1, 100, currency=None),
            tienda_product(1, 80),
            ("not comparable", 100, "?", 80, "U$S"),
            id="unknown-to-known",
        ),
        pytest.param(
            tienda_product(1, 100, currency=None),
            tienda_product(1, 80, currency=None),
            ("not comparable", 100, "?", 80, "?"),
            id="two-unknown-currencies",
        ),
        pytest.param(
            tienda_product(1, 100),
            tienda_product(1, 80),
            ("cheaper", 100, "U$S", 80, "U$S"),
            id="same-currency-cheaper",
        ),
        pytest.param(
            tienda_product(1, 100, currency="$"),
            tienda_product(1, 120, currency="$"),
            ("pricier", 100, "$", 120, "$"),
            id="same-currency-pricier",
        ),
        # The card's split: 3,000 miles + U$S 35, then 2,000 miles + U$S 60. The cash part rose.
        pytest.param(
            replace(tienda_product(1, None, miles=3000), price_with_miles=35),
            replace(tienda_product(1, None, miles=2000), price_with_miles=60),
            ("not comparable", 3000, "miles", 2000, "miles"),
            id="tienda-card-split-miles",
        ),
    ],
)
def test_only_prices_in_the_same_unit_are_ranked(connection, before, after, expected):
    [row] = after_two_syncs(connection, before, after).rows

    keys = ("change", "before", "before_in", "after", "after_in")
    assert tuple(row[key] for key in keys) == expected


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(tienda_product(1, None), tienda_product(1, None), id="never-priced"),
        pytest.param(tienda_product(1, 100), tienda_product(1, 100), id="same-price"),
        pytest.param(
            tienda_product(1, None, miles=3000),
            tienda_product(1, None, miles=3000),
            id="same-card-split-miles",
        ),
        pytest.param(
            tienda_product(1, 100, miles=2000),
            tienda_product(1, 100, miles=1000),
            id="only-the-card-split-changed",
        ),
    ],
)
def test_nothing_is_reported_when_the_price_did_not_change(connection, before, after):
    found = after_two_syncs(connection, before, after)

    assert (found.rows, found.unchecked) == ([], 0)


@pytest.mark.parametrize("currency", [None, "U$S"])
def test_the_same_number_with_an_unsaved_currency_is_counted_not_listed(connection, currency):
    found = after_two_syncs(
        connection,
        tienda_product(1, 100, currency=None),
        tienda_product(1, 100, currency=currency),
    )

    assert (found.rows, found.unchecked) == ([], 1)


def test_changes_compare_miles_for_products_without_a_cash_price(connection):
    voucher = Product(source=Source.VOLAR, id=1, name="voucher", miles=2000)
    cheaper = Product(source=Source.VOLAR, id=1, name="voucher", miles=1500)
    record_run(connection, Source.VOLAR, "catalog", [voucher])
    record_run(connection, Source.VOLAR, "catalog", [cheaper])

    assert reported(connection, Source.VOLAR) == {("cheaper", 1, 2000, 1500)}


def test_runs_with_a_different_scope_are_not_compared(connection):
    record_run(connection, Source.TIENDA, "category:257", [tienda_product(1, 100)])
    record_run(connection, Source.TIENDA, "category:0", [tienda_product(1, 100)])

    assert changes(connection, Source.TIENDA) is None


def test_runs_of_another_source_are_not_compared(connection):
    record_run(connection, Source.TIENDA, "category:257", [tienda_product(1, 100)])
    record_run(connection, Source.VOLAR, "catalog", [])
    record_run(connection, Source.TIENDA, "category:257", [tienda_product(1, 90)])

    assert reported(connection) == {("cheaper", 1, 100, 90)}


def test_a_resync_keeps_first_seen_and_updates_the_current_price(connection):
    monday, tuesday = datetime(2026, 11, 16, tzinfo=UTC), datetime(2026, 11, 17, tzinfo=UTC)
    record_run(connection, Source.TIENDA, "category:257", [tienda_product(1, 100)], at=monday)
    record_run(connection, Source.TIENDA, "category:257", [tienda_product(1, 90)], at=tuesday)

    row = connection.execute(
        "SELECT first_seen, last_seen, price, COUNT(*) AS n FROM products"
    ).fetchone()

    assert tuple(row) == ("2026-11-16T00:00:00+00:00", "2026-11-17T00:00:00+00:00", 90, 1)


def ml_product(pid: int, price: float) -> Product:
    return Product(source=Source.ML, id=pid, name=f"producto {pid}", currency="$", price=price)


def record_page(connection, day: int, *products: Product) -> None:
    """One imported search page, straight into the store: `import` no longer stores copies."""
    at = datetime(2026, 11, day, tzinfo=UTC)
    record_run(connection, Source.ML, "search:beats", list(products), at=at)


def test_a_page_stored_twice_is_not_compared_with_its_own_copy(connection):
    pages = [(1, [ml_product(1, 100)]), (2, [ml_product(1, 80), ml_product(2, 50)])]
    # What an earlier version left behind after importing the same two files twice: A, B, A, B.
    for day, products in pages * 2:
        record_page(connection, day, *products)

    assert reported(connection, Source.ML) == {("cheaper", 1, 100, 80), ("new", 2, None, 50)}


def test_a_single_page_stored_twice_has_nothing_to_compare_with(connection):
    record_page(connection, 1, ml_product(1, 100))
    record_page(connection, 1, ml_product(1, 100))

    assert changes(connection, Source.ML) is None


def test_two_different_pages_saved_in_the_same_second_are_compared(connection):
    record_page(connection, 1, ml_product(1, 100))
    record_page(connection, 1, ml_product(1, 80))

    assert reported(connection, Source.ML) == {("cheaper", 1, 100, 80)}


def test_two_identical_syncs_in_the_same_second_are_still_two_runs(connection):
    at = datetime(2026, 11, 16, tzinfo=UTC)
    for _ in range(2):
        record_run(connection, Source.TIENDA, "category:257", [tienda_product(1, 100)], at=at)

    assert reported(connection) == set()
