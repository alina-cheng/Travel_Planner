"""fetch_page reports the URL httpx actually requested (normalised), not the string we built."""

import httpx

from backend.app.tools import Cache, Toolbox


def test_final_url_is_the_percent_encoded_url_that_was_requested():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path == "/start":
            return httpx.Response(302, headers=[(b"location", "/café".encode("utf-8"))])
        return httpx.Response(200, html="<html><title>Cafe</title><body>hello</body></html>")

    box = Toolbox(None, http=httpx.Client(transport=httpx.MockTransport(handler)), cache=Cache(None))
    out = box.fetch_page("https://site.example/start")
    assert "error" not in out
    assert out["final_url"] == seen[-1]
    assert "caf%C3%A9" in out["final_url"]
    assert "é" not in out["final_url"]
