import io
import urllib.request

import pytest


@pytest.fixture
def web(monkeypatch):
    """Replace the network under `Client`, so its error handling runs too.

    `web(respond)`: `respond(url)` returns the body as text, returns a response
    object of its own, or raises what `urlopen` would.
    """

    def serve(respond) -> None:
        def urlopen(request, timeout=None):
            answer = respond(request.full_url)
            return io.BytesIO(answer.encode()) if isinstance(answer, str) else answer

        monkeypatch.setattr(urllib.request, "urlopen", urlopen)

    return serve
