"""How a source fails. Each of these stores nothing from that source."""

from collections.abc import Iterator
from contextlib import contextmanager

# Text that only appears in a block or challenge page. Look for it only once the expected
# structure is missing, so a product name can't pass for a challenge.
_BLOCK_PAGE_MARKERS = (
    "Just a moment",
    "cf-browser-verification",
    "Attention Required",
    "Access Denied",
    "Request unsuccessful",
)


class SourceError(RuntimeError):
    """A source could not be read. Raised as is for network failures and other HTTP errors."""


class RefusedError(SourceError):
    """The site refused the request: 403, 429 or a challenge page."""


class UnreadableError(SourceError):
    """The answer does not have the expected structure."""


class IncompleteError(SourceError):
    """The answer did not cover its scope; storing it would report products as gone."""


def unexpected_page(body: str, problem: str) -> SourceError:
    """The error for an answer that is not what was asked for."""
    if any(marker in body for marker in _BLOCK_PAGE_MARKERS):
        return RefusedError("got a block or challenge page")
    return UnreadableError(problem)


@contextmanager
def reading(what: str) -> Iterator[None]:
    """Turn what goes wrong while reading an unexpected structure into `UnreadableError`."""
    try:
        yield
    except KeyError as error:
        raise UnreadableError(f"{what}: no {error} field") from error
    except (AttributeError, TypeError, ValueError) as error:
        raise UnreadableError(f"{what}: {error}") from error


def ensure_complete(source: str, expected: int, read: int) -> None:
    """The one rule for "did we see everything": what arrived is what the site announced.

    An empty list is refused too: stored, it would report the whole catalog as gone.
    """
    if read != expected:
        raise IncompleteError(f"{source}: incomplete: read {read} of {expected} products")
    if not read:
        raise IncompleteError(f"{source}: incomplete: the site listed no products")
