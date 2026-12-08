"""Round-2 regressions: validator cross-check budget, shared research guard, estimate-without-basis gap."""

import json
import threading
from datetime import date

import httpx
from fastapi.testclient import TestClient

from backend.app.agent.fake import FakeLLM
from backend.app.agent.hooks import SourceLedger
from backend.app.agents.evidence import verify_option
from backend.app.agents.validator import validate
from backend.app.deps import Deps
from backend.app.events import EventBus
from backend.app.main import create_app
from backend.app.models import Claim, Option, Stop, Traveler, TripBrief
from backend.app.store import TripStore
from backend.app.tools import Cache, Toolbox

BLOG = "https://travelblog.example.com/ghibli"
OTHER = "https://another-guide.example.org/museums"


def _brief():
    return TripBrief(
        travelers=[Traveler(age=30)],
        stops=[Stop(city="Tokyo", country="Japan", nights=2)],
        start_date=date(2027, 3, 1),
        end_date=date(2027, 3, 3),
    )


def _toolbox(search_urls, pages, log):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            log.append("search")
            results = [{"title": "t", "url": u, "content": "s"} for u in search_urls]
            return httpx.Response(200, json={"results": results})
        url = str(request.url)
        log.append(url)
        if url in pages:
            return httpx.Response(200, text=pages[url], headers={"content-type": "text/html"})
        return httpx.Response(404, text="gone")

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    return Toolbox(tavily_api_key="k", http=client, cache=Cache(None))


def _option(**extra):
    data = dict(
        id="o",
        city="Tokyo",
        category="activities",
        name="Ghibli Museum",
        price=Claim(value="1,000 yen", status="confirmed", source_url=BLOG, quote="adult tickets cost 1,000 yen"),
        sources=[BLOG],
    )
    data.update(extra)
    return Option(**data)


def test_reported_claim_with_an_opened_page_still_gets_one_search_for_a_second_source():
    log: list[str] = []
    pages = {
        BLOG: "Our visit to the Ghibli Museum: adult tickets cost 1,000 yen.",
        OTHER: "The Ghibli Museum charges 1,000 yen for adults.",
    }
    box = _toolbox([OTHER], pages, log)
    ledger = SourceLedger()
    ledger.record_fetch(BLOG, pages[BLOG])  # the researcher already opened it
    seen_payload = []

    def respond(messages, tools):
        seen_payload.append(messages[1]["content"])
        return json.dumps(
            {
                "fields": {
                    "price": {
                        "value": "1,000 yen",
                        "status": "confirmed",
                        "source_url": BLOG,
                        "quote": "adult tickets cost 1,000 yen",
                        "corroborated_by": [OTHER],
                    }
                },
                "gaps": [],
            }
        )

    out = validate([_option()], _brief(), FakeLLM(respond), box, ledger)[0]
    assert log.count("search") == 1
    assert OTHER in seen_payload[0]
    assert out.price.status == "confirmed" and out.price.corroborated_by == [OTHER]


def test_failed_search_result_fetches_count_against_the_three_fetch_limit():
    log: list[str] = []
    bad_sources = ["https://dead1.example/a", "https://dead2.example/b"]
    results = [f"https://dead{i}.example/r" for i in range(3, 9)]
    box = _toolbox(results, {}, log)
    option = _option(
        price=Claim(value="1,000 yen", status="estimated", basis="guess", source_url=bad_sources[0]),
        sources=bad_sources,
    )
    validate([option], _brief(), FakeLLM(lambda m, t: json.dumps({"fields": {}, "gaps": []})), box, SourceLedger())
    fetches = [entry for entry in log if entry != "search"]
    assert log.count("search") == 1
    assert len(fetches) <= 3


def test_estimate_without_basis_is_unverified_with_a_field_gap():
    option = _option(
        duration=Claim(value="about 2 hours", status="estimated"),
        price=Claim(),
        sources=[],
    )
    out = verify_option(option, SourceLedger())
    assert out.duration.status == "unverified"
    assert any(g.startswith("duration:") and "basis" in g for g in out.gaps)


def test_research_and_research_more_share_one_guard(tmp_path, monkeypatch):
    import backend.app.api.trips as trips_api

    started = threading.Event()
    release = threading.Event()
    calls = []

    def slow_more(trip, deps, city, category, **kw):
        calls.append("more")
        started.set()
        release.wait(5)
        return trip

    def fake_research(trip, deps, categories=None):
        calls.append("research")
        return trip

    monkeypatch.setattr(trips_api, "run_more", slow_more)
    monkeypatch.setattr(trips_api, "run_research", fake_research)
    deps = Deps(store=TripStore(tmp_path / "trips"), llm=FakeLLM(lambda m, t: "x"), events=EventBus())
    trip = deps.store.create(title="t")
    trip.brief = _brief()
    deps.store.save(trip)
    client = TestClient(create_app(deps))
    base = f"/api/trips/{trip.id}"
    try:
        assert client.post(f"{base}/research/more?city=Tokyo&category=food").status_code == 202
        assert started.wait(5)
        assert client.post(f"{base}/research?wait=true").status_code == 409
        assert client.post(f"{base}/research/more?city=Tokyo&category=food").status_code == 409
    finally:
        release.set()
    assert calls == ["more"]
