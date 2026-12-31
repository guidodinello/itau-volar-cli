"""`volar sync` stores a run only when it read everything the site announced."""

import http.client
import io
import urllib.error

import pytest

from itau_volar import cli, volar
from itau_volar.db import connect

from .pages import catalog, gx_page, raw_product, search_page, volar_product

SYNC_TIENDA = ["sync", "tienda", "--delay", "0"]
SYNC_VOLAR = ["sync", "volar", "--delay", "0"]


@pytest.fixture
def database(tmp_path, monkeypatch):
    path = tmp_path / "volar.db"
    monkeypatch.setenv("VOLAR_DB", str(path))
    return path


def stored(database) -> dict[str, list[tuple]]:
    connection = connect(database)
    return {
        table: [tuple(row) for row in connection.execute(f"SELECT * FROM {table}")]
        for table in ("runs", "products", "observations")
    }


def assert_nothing_stored(database, caplog, argv, exit_code, message) -> None:
    before = stored(database)
    assert cli.main(argv) == exit_code
    assert message in caplog.text
    assert stored(database) == before


def shop(web, *pages: str, voucher_catalog: str = "") -> None:
    """Serve the Tienda Volar result pages by page number, and the Volar catalog."""

    def respond(url: str) -> str:
        if url == volar.SEARCH_URL:
            return voucher_catalog
        return pages[int(url.rsplit(",", 1)[1])]

    web(respond)


def results(*ids: int, total: int) -> str:
    return search_page([raw_product(pid) for pid in ids], total=total)


def without(row: dict, field: str) -> dict:
    return {key: value for key, value in row.items() if key != field}


def test_a_complete_sync_stores_both_catalogs(database, web):
    shop(
        web,
        results(1, 2, total=3),
        results(3, total=3),
        voucher_catalog=catalog(volar_product(10), volar_product(11)),
    )

    assert cli.main(["sync", "--delay", "0"]) == 0

    assert [(run[1], run[4]) for run in stored(database)["runs"]] == [("tienda", 3), ("volar", 2)]


@pytest.mark.parametrize(
    "pages",
    [
        pytest.param([results(1, 2, total=4), results(total=4)], id="page-2-is-empty"),
        pytest.param([results(1, 2, total=4), results(4, total=3)], id="a-product-left-mid-walk"),
        pytest.param(
            [results(1, 2, total=4), results(2, 3, total=4), results(total=4)],
            id="a-product-repeats-instead-of-a-new-one",
        ),
        pytest.param([results(total=0)], id="the-category-is-empty"),
    ],
)
def test_a_tienda_walk_that_misses_products_stores_nothing(database, web, caplog, pages):
    shop(web, *pages)

    assert_nothing_stored(database, caplog, SYNC_TIENDA, 1, "incomplete")


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(catalog(count=2), id="empty-list-with-a-count"),
        pytest.param(catalog(), id="empty-catalog"),
        pytest.param(catalog(volar_product(1), count=2), id="fewer-than-counted"),
        pytest.param(catalog(volar_product(1), volar_product(1)), id="the-same-product-twice"),
    ],
)
def test_a_volar_catalog_that_misses_products_stores_nothing(database, web, caplog, body):
    shop(web, voucher_catalog=body)

    assert_nothing_stored(database, caplog, SYNC_VOLAR, 1, "incomplete")


@pytest.mark.parametrize(
    "page",
    [
        pytest.param(
            gx_page({"vSEARCHRESPONSE": {"TotalCount": 4, "Items": [raw_product(1)]}}),
            id="the-product-list-is-renamed",
        ),
        pytest.param(gx_page({"vSEARCHRESPONSE": {"Product": [raw_product(1)]}}), id="no-total"),
        pytest.param(gx_page({}), id="no-search-response"),
        pytest.param(
            "<input name=\"GXState\" value='{not json' />", id="the-page-state-is-not-json"
        ),
        pytest.param(
            search_page([raw_product(1, CurrencySymbol=7)], total=1), id="currency-not-text"
        ),
        *(
            pytest.param(search_page([without(raw_product(1), field)], total=1), id=f"no-{field}")
            for field in [
                "Id",
                "Name",
                "CurrencySymbol",
                "Price",
                "Points",
                "PriceAndPoints",
                "MarketingBadges",
                "PromoBadges",
            ]
        ),
        *(
            pytest.param(search_page([raw_product(1, Price=price)], total=1), id=price)
            for price in ["U$S 75.50", "U$S 1,299.00", "Desde U$S 75 a U$S 99"]
        ),
    ],
)
def test_a_tienda_page_that_cannot_be_read_stores_nothing(database, web, caplog, page):
    shop(web, page)

    assert_nothing_stored(database, caplog, SYNC_TIENDA, 1, "could not read the page")


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("<html>new design</html>", id="not-json"),
        pytest.param('{"count": 1, "items": []}', id="no-products"),
        pytest.param('{"products": []}', id="no-count"),
        *(
            pytest.param(catalog(without(volar_product(1), field)), id=f"no-{field}")
            for field in ["id", "name", "miles", "category", "isOutOfStock"]
        ),
        pytest.param(catalog(volar_product(1, category={"name": "x"})), id="no-category-name"),
        pytest.param(catalog(volar_product(1, miles="2.000")), id="miles-as-text"),
    ],
)
def test_a_volar_catalog_that_cannot_be_read_stores_nothing(database, web, caplog, body):
    shop(web, voucher_catalog=body)

    assert_nothing_stored(database, caplog, SYNC_VOLAR, 1, "could not read the page")


def test_each_observation_keeps_the_currency_the_site_gave(database, web):
    symbols = ["U$S", "", "  ", " UYU "]
    products = [
        raw_product(pid, CurrencySymbol=symbol, Price="75") for pid, symbol in enumerate(symbols, 1)
    ]
    shop(web, search_page(products, total=len(products)))

    assert cli.main(SYNC_TIENDA) == 0

    for table in ("observations", "products"):
        rows = connect(database).execute(f"SELECT currency FROM {table} ORDER BY id")
        assert [row["currency"] for row in rows] == ["U$S", None, None, "UYU"]


@pytest.mark.parametrize("empty", [None, ""])
def test_a_price_that_is_present_but_empty_means_no_price(database, web, empty):
    shop(web, search_page([raw_product(1, Price=empty)], total=1))

    assert cli.main(SYNC_TIENDA) == 0

    assert connect(database).execute("SELECT price FROM products").fetchone()["price"] is None


def test_miles_that_are_present_but_empty_mean_no_price(database, web):
    shop(web, voucher_catalog=catalog(volar_product(1, miles=None, category=None)))

    assert cli.main(SYNC_VOLAR) == 0

    assert connect(database).execute("SELECT miles FROM products").fetchone()["miles"] is None


class Dropped(io.BytesIO):
    """A response whose connection fails while the body is being read."""

    def __init__(self, error: Exception):
        super().__init__()
        self.error = error

    def read(self, *args):
        raise self.error


@pytest.mark.parametrize("argv", [SYNC_TIENDA, SYNC_VOLAR], ids=["tienda", "volar"])
@pytest.mark.parametrize(
    ("moment", "error"),
    [
        ("waiting", http.client.RemoteDisconnected("closed without response")),
        ("waiting", ConnectionResetError("reset")),
        ("waiting", TimeoutError("timed out")),
        ("waiting", urllib.error.URLError("no route")),
        ("reading", http.client.IncompleteRead(b"")),
        ("reading", ConnectionResetError("reset")),
        ("reading", TimeoutError("timed out")),
    ],
)
def test_a_dropped_connection_is_a_network_error(database, web, caplog, argv, moment, error):
    def respond(_url):
        if moment == "waiting":
            raise error
        return Dropped(error)

    web(respond)

    assert_nothing_stored(database, caplog, argv, 1, "network error")


@pytest.mark.parametrize("argv", [SYNC_TIENDA, SYNC_VOLAR], ids=["tienda", "volar"])
@pytest.mark.parametrize(
    ("status", "exit_code", "message"),
    [(403, 3, "blocked"), (429, 3, "blocked"), (500, 1, "HTTP 500")],
)
def test_an_http_error_status_stores_nothing(
    database, web, caplog, argv, status, exit_code, message
):
    def respond(url):
        raise urllib.error.HTTPError(url, status, "nope", None, io.BytesIO())

    web(respond)

    assert_nothing_stored(database, caplog, argv, exit_code, message)


@pytest.mark.parametrize("argv", [SYNC_TIENDA, SYNC_VOLAR], ids=["tienda", "volar"])
def test_a_challenge_page_is_blocked(database, web, caplog, argv):
    web(lambda _url: "<title>Just a moment...</title>")

    assert_nothing_stored(database, caplog, argv, 3, "blocked")
