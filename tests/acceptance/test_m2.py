"""M2 acceptance: research tools (web search, page fetch, geocode, travel time) with cache and rate limit.

All HTTP goes through an injected httpx.Client with a MockTransport: no network.
"""

import json

import httpx
import pytest

from backend.app.agent.loop import Tool
from backend.app.tools import Cache, Toolbox


class Recorder:
    """A MockTransport handler that answers by URL and records every request."""

    def __init__(self, routes):
        self.routes = routes  # list of (predicate(request) -> bool, response factory(request))
        self.requests = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        for match, respond in self.routes:
            if match(request):
                return respond(request)
        return httpx.Response(404, text="no route")


def make_toolbox(routes, tmp_path=None, **kwargs):
    recorder = Recorder(routes)
    client = httpx.Client(transport=httpx.MockTransport(recorder), follow_redirects=True)
    cache = Cache(tmp_path / "cache") if tmp_path is not None else Cache(None)
    box = Toolbox(tavily_api_key=kwargs.pop("key", "tvly-test"), http=client, cache=cache, **kwargs)
    return box, recorder


def tavily(request):
    body = json.loads(request.content)
    assert request.headers.get("authorization") == "Bearer tvly-test" or body.get("api_key") == "tvly-test"
    return httpx.Response(
        200,
        json={
            "results": [
                {"title": "Coron island tours", "url": "https://example.ph/coron-tours", "content": "Tour A costs PHP 1,500 per person." * 3},
                {"title": "Kayangan Lake", "url": "https://example.ph/kayangan", "content": "Environmental fee PHP 300."},
            ]
        },
    )


IS_TAVILY = lambda r: r.url.host == "api.tavily.com"  # noqa: E731


# ------------------------------------------------------------------ search


def test_web_search_returns_results(tmp_path):
    box, rec = make_toolbox([(IS_TAVILY, tavily)], tmp_path)
    out = box.web_search("Coron island hopping tour price", max_results=5)
    assert [r["url"] for r in out["results"]] == ["https://example.ph/coron-tours", "https://example.ph/kayangan"]
    assert set(out["results"][0]) >= {"title", "url", "snippet"}
    assert len(out["results"][0]["snippet"]) <= 500
    sent = json.loads(rec.requests[0].content)
    assert sent["query"] == "Coron island hopping tour price" and sent["max_results"] == 5


def test_web_search_is_cached(tmp_path):
    box, rec = make_toolbox([(IS_TAVILY, tavily)], tmp_path)
    first = box.web_search("same query")
    second = box.web_search("same query")
    assert first == second and len(rec.requests) == 1
    # the cache is on disk: a new toolbox with the same folder does not ask again
    box2, rec2 = make_toolbox([(IS_TAVILY, tavily)], tmp_path)
    assert box2.web_search("same query") == first and rec2.requests == []


def test_web_search_without_key_is_an_error_not_a_request():
    box, rec = make_toolbox([(IS_TAVILY, tavily)], key=None)
    out = box.web_search("anything")
    assert "error" in out and rec.requests == []


def test_web_search_http_failure_is_an_error():
    box, _ = make_toolbox([(IS_TAVILY, lambda r: httpx.Response(500, text="down"))])
    assert "error" in box.web_search("q")


# ------------------------------------------------------------------- fetch

PAGE = """<html><head><title>Ghibli Museum - Tickets</title><style>.x{color:red}</style>
<script>var secret = 1;</script></head><body><nav>Menu Home</nav>
<h1>Tickets</h1><p>Adults 1,000 yen. Children 7-12: 400 yen.</p>
<p>Tickets go on sale on the 10th of the previous month.</p><footer>Copyright</footer></body></html>"""


def test_fetch_page_extracts_readable_text():
    box, _ = make_toolbox([(lambda r: r.url.host == "www.ghibli-museum.jp", lambda r: httpx.Response(200, html=PAGE))])
    out = box.fetch_page("https://www.ghibli-museum.jp/en/tickets/")
    assert out["status"] == 200 and out["title"] == "Ghibli Museum - Tickets"
    assert "Children 7-12: 400 yen." in out["text"]
    assert "secret" not in out["text"] and "color:red" not in out["text"]
    assert out["url"] == "https://www.ghibli-museum.jp/en/tickets/"


def test_fetch_page_truncates():
    long_page = "<html><body><p>" + ("word " * 5000) + "</p></body></html>"
    box, _ = make_toolbox([(lambda r: True, lambda r: httpx.Response(200, html=long_page))])
    assert len(box.fetch_page("https://long.example/", max_chars=1000)["text"]) <= 1000


def test_fetch_page_follows_redirects_and_reports_final_url():
    routes = [
        (lambda r: r.url.path == "/old", lambda r: httpx.Response(301, headers={"location": "https://site.example/new"})),
        (lambda r: r.url.path == "/new", lambda r: httpx.Response(200, html="<html><title>New</title><body>moved here</body></html>")),
    ]
    box, _ = make_toolbox(routes)
    out = box.fetch_page("https://site.example/old")
    assert out["final_url"] == "https://site.example/new" and "moved here" in out["text"]


def test_fetch_page_errors():
    routes = [
        (lambda r: r.url.path == "/missing", lambda r: httpx.Response(404, text="nope")),
        (lambda r: r.url.path == "/file.pdf", lambda r: httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"})),
    ]
    box, rec = make_toolbox(routes)
    assert "error" in box.fetch_page("https://site.example/missing")
    assert "error" in box.fetch_page("https://site.example/file.pdf")
    before = len(rec.requests)
    for unsafe in ["file:///etc/passwd", "ftp://site.example/x", "http://localhost:8000/api", "http://127.0.0.1/", "http://192.168.1.1/", "http://10.0.0.5/"]:
        assert "error" in box.fetch_page(unsafe), unsafe
    assert len(rec.requests) == before  # unsafe URLs are refused without a request


# ----------------------------------------------------------------- geocode


def nominatim(request):
    assert request.headers.get("user-agent"), "Nominatim requires a User-Agent"
    q = request.url.params.get("q")
    if q == "Nowhere at all":
        return httpx.Response(200, json=[])
    return httpx.Response(200, json=[{"lat": "11.9986", "lon": "120.2043", "display_name": f"{q}, Philippines"}])


IS_NOMINATIM = lambda r: r.url.host == "nominatim.openstreetmap.org"  # noqa: E731


def test_geocode_and_not_found():
    box, _ = make_toolbox([(IS_NOMINATIM, nominatim)])
    out = box.geocode("Coron, Palawan")
    assert out["lat"] == pytest.approx(11.9986) and out["lng"] == pytest.approx(120.2043)
    assert "Philippines" in out["display_name"]
    assert "error" in box.geocode("Nowhere at all")


def test_geocode_rate_limited_to_one_request_per_second():
    now = [100.0]
    slept = []

    def clock():
        return now[0]

    def sleep(seconds):
        slept.append(seconds)
        now[0] += seconds

    box, rec = make_toolbox([(IS_NOMINATIM, nominatim)], clock=clock, sleep=sleep)
    box.geocode("A place")
    now[0] += 0.25
    box.geocode("B place")
    assert len(rec.requests) == 2
    assert slept and sum(slept) == pytest.approx(0.75, abs=0.05)
    box.geocode("A place")  # cached: no request and no wait
    assert len(rec.requests) == 2 and sum(slept) == pytest.approx(0.75, abs=0.05)


# ------------------------------------------------------------- travel time


def osrm_ok(request):
    assert "/route/v1/driving/" in request.url.path
    return httpx.Response(200, json={"code": "Ok", "routes": [{"duration": 1800.0, "distance": 15000.0}]})


IS_OSRM = lambda r: r.url.host == "router.project-osrm.org"  # noqa: E731

LOUVRE = (48.8606, 2.3376)
EIFFEL = (48.8584, 2.2945)


def test_travel_time_osrm():
    box, rec = make_toolbox([(IS_OSRM, osrm_ok)])
    out = box.travel_time(*LOUVRE, *EIFFEL)
    assert out == {"minutes": 30, "km": 15.0, "mode": "driving", "source": "osrm", "status": "estimated"}
    # OSRM takes lng,lat order
    assert f"{LOUVRE[1]},{LOUVRE[0]}" in rec.requests[0].url.path


def test_travel_time_falls_back_to_haversine():
    box, _ = make_toolbox([(IS_OSRM, lambda r: httpx.Response(503, text="busy"))])
    out = box.travel_time(*LOUVRE, *EIFFEL)
    assert out["source"] == "haversine" and out["status"] == "estimated"
    assert 2.5 < out["km"] < 6  # ~3.2 km straight line, x1.3 detour
    assert out["minutes"] >= 1


def test_walking_uses_haversine_without_a_request():
    box, rec = make_toolbox([(IS_OSRM, osrm_ok)])
    out = box.travel_time(*LOUVRE, *EIFFEL, mode="walking")
    assert out["source"] == "haversine" and out["mode"] == "walking" and rec.requests == []
    assert 40 <= out["minutes"] <= 80  # ~4.2 km at 4.5 km/h


# ---------------------------------------------------------------- as tools


def test_as_tools_exposes_agent_tools():
    box, _ = make_toolbox([(IS_TAVILY, tavily)])
    tools = box.as_tools()
    names = {t.name for t in tools}
    assert {"web_search", "fetch_page", "geocode", "travel_time"} <= names
    assert all(isinstance(t, Tool) and t.parameters["type"] == "object" for t in tools)
    search = next(t for t in tools if t.name == "web_search")
    assert "query" in search.parameters["properties"]
    assert search.fn(query="Coron")["results"]
    only = box.as_tools(include=["fetch_page"])
    assert [t.name for t in only] == ["fetch_page"]
