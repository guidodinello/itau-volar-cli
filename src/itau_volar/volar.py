"""Itaú Volar catalog (itauvolar.com.uy): vouchers and experiences paid in miles.

The web app talks to a JSON API that answers without login.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .db import Source
from .errors import ensure_complete, reading, unexpected_page

BASE = "https://www.itauvolar.com.uy/volar"
SEARCH_URL = f"{BASE}/api/catalog/search"

# The payload the web app itself sends; unknown fields make the server return 500.
_FULL_CATALOG_QUERY = {"orderBy": "miles", "order": "asc", "channelName": "VOLAR"}


@dataclass(frozen=True, slots=True)
class CatalogItem:
    id: int
    name: str
    category: str | None
    miles: int | None
    in_stock: bool
    is_external: bool
    url: str


def parse_catalog(body: str) -> list[CatalogItem]:
    """The whole catalog: as many distinct products as its `count` says, or an error."""
    try:
        payload = json.loads(body)
    except ValueError as error:
        raise unexpected_page(body, "the catalog is not JSON") from error
    with reading("catalog"):
        expected = int(payload["count"])
        items = {item.id: item for item in map(_item, payload["products"])}
    ensure_complete(Source.VOLAR, expected, len(items))
    return list(items.values())


def _item(raw: dict[str, Any]) -> CatalogItem:
    # A missing field is a changed layout; an empty one is a product without that value.
    miles, category, out_of_stock = raw["miles"], raw["category"], raw["isOutOfStock"]
    if not isinstance(miles, int | None):
        raise TypeError(f"miles is not a whole number: {miles!r}")
    if not isinstance(out_of_stock, bool):
        raise TypeError(f"isOutOfStock is not true or false: {out_of_stock!r}")
    return CatalogItem(
        id=int(raw["id"]),
        name=raw["name"].strip(),
        category=category["description"] if category else None,
        miles=miles,
        in_stock=not out_of_stock,
        is_external=bool(raw.get("isExternal")),
        url=f"{BASE}/#/productos/{raw['id']}",
    )


def fetch_catalog(post_json: Callable[[str, dict[str, object]], str]) -> list[CatalogItem]:
    """Download the whole catalog in one request (about 15 seconds)."""
    return parse_catalog(post_json(SEARCH_URL, dict(_FULL_CATALOG_QUERY)))
