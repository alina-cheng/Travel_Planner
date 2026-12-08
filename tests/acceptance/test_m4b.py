"""M4b acceptance: evidence-backed research.

Every fact is backed by a verbatim quote from a page the agent actually opened, checked in code:
confirmed = quote on the page + value in the quote + an official source (or a second, independent
page that agrees); reported = the same checks from one non-official source; estimated = the agent's
own estimate with a stated basis; unverified = anything that fails. Also: at least 3 viable options per
category per city, "find more", trip essentials, travel times from the lodging, hiding options, and
geocoding that works on real names. All offline (FakeLLM + MockTransport).
"""

import json
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.agent.fake import FakeLLM, tool_call
from backend.app.agent.hooks import SourceLedger
from backend.app.agents.evidence import (
    numbers_in,
    normalize_text,
    registrable_domain,
    short_name,
    source_quality,
    verify_option,
)
from backend.app.agents.viability import assess_viability
from backend.app.deps import Deps
from backend.app.events import EventBus
from backend.app.main import create_app
from backend.app.models import Advisory, Budget, Claim, Option, Stop, Traveler, TripBrief
from backend.app.store import TripStore
from backend.app.tools import Cache, Toolbox

GHIBLI_PAGE = (
    "Ghibli Museum, Mitaka. Tickets. Adults (19 and over): \u00a51,000. "
    "Ages 13\u201318: \u00a5700. Open 10:00\u201318:00, closed on Tuesdays."
)
BLOG_PAGE = "Our visit to the Ghibli Museum: adult tickets cost \u00a51,000 and kids love the cat bus."


def ghibli(**overrides):
    data = dict(
        id="tokyo-activities-ghibli",
        city="Tokyo",
        category="activities",
        name="Studio Ghibli Museum (Mitaka)",
        website="https://www.ghibli-museum.jp/en/",
        sources=["https://www.ghibli-museum.jp/en/tickets/"],
    )
    data.update(overrides)
    return Option(**data)


def ledger_with(**pages):
    ledger = SourceLedger()
    for url, text in pages.items():
        ledger.record_fetch(url, text)
    return ledger


OFFICIAL = "https://www.ghibli-museum.jp/en/tickets/"
HOME = "https://www.ghibli-museum.jp/en/"
BLOG = "https://travelblog.example.com/ghibli"


# -------------------------------------------------------------- text helpers


def test_text_helpers():
    assert normalize_text("Adults\u00a0(19 and over):  \u00a51,000 \u2013 \u201cTickets\u201d") == 'adults (19 and over): \u00a51,000 - "tickets"'
    assert numbers_in("Adults \u00a51,000; open 08:00-18:00, ages 13+") == ["1000", "8:00", "18:00", "13"]
    assert registrable_domain("https://www.ghibli-museum.jp/en/") == "ghibli-museum.jp"
    assert registrable_domain("https://shop.pokemon.co.jp/ja/") == "pokemon.co.jp"
    assert registrable_domain("https://www.mofa.go.jp/j_info/visit/visa/") == "mofa.go.jp"
    assert short_name("Nintendo TOKYO (Shibuya PARCO 6F)") == "Nintendo TOKYO"
    assert short_name("Senso-ji Temple and Nakamise Street, Asakusa") == "Senso-ji Temple"


def test_source_quality():
    ledger = ledger_with(**{HOME: "Welcome to the Ghibli Museum, Mitaka", OFFICIAL: GHIBLI_PAGE})
    option = ghibli()
    assert source_quality(OFFICIAL, option, ledger) == "official"
    assert source_quality(BLOG, option, ledger) == "third_party"
    assert source_quality("https://www.mofa.go.jp/j_info/visit/visa/", option, ledger) == "official"  # government
    assert source_quality("https://travel.state.gov/content/travel.html", option, ledger) == "official"
    # a "website" that is a booking/review site, or whose page never names the place, is not official
    assert source_quality("https://www.tripadvisor.com/x", ghibli(website="https://www.tripadvisor.com/"), ledger_with(**{"https://www.tripadvisor.com/": "Ghibli Museum reviews"})) == "third_party"
    assert source_quality(OFFICIAL, option, ledger_with(**{HOME: "Some other museum", OFFICIAL: "Adults: \u00a51,000"})) == "third_party"


# ---------------------------------------------------------- quote checking


def test_official_quote_with_the_value_is_confirmed():
    ledger = ledger_with(**{HOME: "Welcome to the Ghibli Museum", OFFICIAL: GHIBLI_PAGE})
    option = ghibli(price=Claim(value="\u00a51,000 per adult", status="confirmed", source_url=OFFICIAL, quote="Adults (19 and over): \u00a51,000"))
    out = verify_option(option, ledger)
    assert out.price.status == "confirmed" and out.price.source_quality == "official"
    assert out.price.quote == "Adults (19 and over): \u00a51,000"


def test_quote_matching_ignores_case_spacing_and_typography():
    ledger = ledger_with(**{HOME: "Ghibli Museum home", OFFICIAL: GHIBLI_PAGE})
    option = ghibli(hours=Claim(value="10:00-18:00", status="confirmed", source_url=OFFICIAL, quote="open 10:00-18:00,  CLOSED on tuesdays"))
    assert verify_option(option, ledger).hours.status == "confirmed"


def test_third_party_alone_is_reported_and_corroboration_confirms():
    ledger = ledger_with(**{BLOG: BLOG_PAGE})
    claim = Claim(value="\u00a51,000", status="confirmed", source_url=BLOG, quote="adult tickets cost \u00a51,000")
    reported = verify_option(ghibli(website=None, sources=[BLOG], price=claim), ledger)
    assert reported.price.status == "reported" and reported.price.source_quality == "third_party"

    second = "https://another-guide.example.org/tokyo-museums"
    ledger.record_fetch(second, "The Ghibli Museum charges \u00a51,000 for adults; book ahead.")
    corroborated = verify_option(ghibli(website=None, sources=[BLOG, second], price=claim.model_copy(update={"corroborated_by": [second]})), ledger)
    assert corroborated.price.status == "confirmed" and corroborated.price.corroborated_by == [second]

    # the same site twice, or a page that does not name the place, does not corroborate
    same_site = "https://travelblog.example.com/ghibli-2"
    ledger.record_fetch(same_site, "Ghibli Museum adult tickets: \u00a51,000")
    unrelated = "https://prices.example.net/"
    ledger.record_fetch(unrelated, "Many museums charge \u00a51,000.")
    weak = verify_option(ghibli(website=None, sources=[BLOG, same_site, unrelated], price=claim.model_copy(update={"corroborated_by": [same_site, unrelated]})), ledger)
    assert weak.price.status == "reported" and weak.price.corroborated_by == []


def test_failed_evidence_is_unverified_with_a_reason():
    ledger = ledger_with(**{HOME: "Ghibli Museum home", OFFICIAL: GHIBLI_PAGE})
    ledger.record_seen("https://snippet.example/ghibli", "adults 1,000 yen")
    cases = {
        "quote not on the page": Claim(value="\u00a51,000", status="confirmed", source_url=OFFICIAL, quote="Adults pay 1,000 yen at the door"),
        "value not in the quote": Claim(value="\u00a51,200", status="confirmed", source_url=OFFICIAL, quote="Adults (19 and over): \u00a51,000"),
        "no quote": Claim(value="\u00a51,000", status="confirmed", source_url=OFFICIAL),
        "page never opened": Claim(value="\u00a51,000", status="confirmed", source_url="https://snippet.example/ghibli", quote="adults 1,000 yen"),
        "quote too short": Claim(value="1,000", status="confirmed", source_url=OFFICIAL, quote="1,000"),
    }
    for reason, claim in cases.items():
        out = verify_option(ghibli(price=claim, sources=[OFFICIAL, "https://snippet.example/ghibli"]), ledger)
        assert out.price.status == "unverified", reason
        assert any("price" in gap for gap in out.gaps), reason


def test_estimates_need_a_basis_and_words_are_checked_without_numbers():
    ledger = ledger_with(**{HOME: "Ghibli Museum home", OFFICIAL: GHIBLI_PAGE + " The museum is wheelchair accessible with an elevator."})
    option = ghibli(
        duration=Claim(value="about 2 hours", status="estimated", basis="typical visit length reported by visitors"),
        age_restriction=Claim(value="no minimum age", status="estimated"),
        accessibility=Claim(value="Wheelchair accessible, elevator", status="confirmed", source_url=OFFICIAL, quote="The museum is wheelchair accessible with an elevator."),
    )
    out = verify_option(option, ledger)
    assert out.duration.status == "estimated"
    assert out.age_restriction.status == "unverified"  # an estimate without a basis is not evidence of anything
    assert out.accessibility.status == "confirmed"


# ---------------------------------------------------------------- viability


def family_brief(**overrides):
    data = dict(
        travelers=[Traveler(age=42), Traveler(age=40), Traveler(age=12), Traveler(age=11)],
        stops=[Stop(city="Tokyo", country="Japan", nights=6)],
        start_date=date(2027, 3, 30),  # Tuesday
        end_date=date(2027, 3, 31),  # Wednesday
        budget=Budget(amount=6000, currency="USD", scope="total"),
    )
    data.update(overrides)
    return TripBrief(**data)


def test_viability_rules():
    brief = family_brief()
    ok, reasons = assess_viability(ghibli(price_usd=7), brief)
    assert ok and reasons == []
    too_young, why = assess_viability(ghibli(age_restriction=Claim(value="Ages 13 and over only", status="confirmed")), brief)
    assert not too_young and any("age" in r.lower() for r in why)
    closed, why = assess_viability(ghibli(open_hours={"mon": ["10:00-18:00"]}), brief)  # closed Tue and Wed
    assert not closed and any("closed" in r.lower() for r in why)
    pricey, why = assess_viability(ghibli(price_usd=5000), brief)
    assert not pricey and any("budget" in r.lower() for r in why)
    wheelchair = family_brief(constraints=["wheelchair user"])
    stairs, why = assess_viability(ghibli(accessibility=Claim(value="Stairs only, no elevator", status="confirmed")), wheelchair)
    assert not stairs and any("access" in r.lower() for r in why)
    unknown, why = assess_viability(ghibli(), wheelchair)
    assert unknown  # unknown is not a reason to reject; it is a gap


# ------------------------------------------------------ fakes for the agents


def page_routes(request: httpx.Request) -> httpx.Response:
    host = request.url.host
    if host == "api.tavily.com":
        query = json.loads(request.content)["query"]
        slug = abs(hash(query)) % 10**8
        return httpx.Response(200, json={"results": [{"title": query, "url": f"https://www.venue{slug}.example/", "content": "snippet"}]})
    if host.startswith("www.venue") or host == "www.official.example":
        return httpx.Response(200, text=f"Welcome to Place A Place B Place C Place D Place E Place F. Admission: 1,500 PHP per person. Open 08:00-17:00.", headers={"content-type": "text/html"})
    if host == "www.mofa.go.jp":
        return httpx.Response(200, text="Canadian citizens may stay visa-free for up to 90 days.", headers={"content-type": "text/html"})
    if host == "nominatim.openstreetmap.org":
        q = request.url.params.get("q", "")
        if q in {"Coron, Philippines", "Tokyo, Japan"}:
            return httpx.Response(200, json=[{"lat": "11.998", "lon": "120.204", "display_name": q}])
        if q.startswith("Short Place,"):
            return httpx.Response(200, json=[{"lat": "12.000", "lon": "120.200", "display_name": q}])
        if q.startswith("Far Place,"):
            return httpx.Response(200, json=[{"lat": "35.0", "lon": "139.0", "display_name": "Japan"}])
        return httpx.Response(200, json=[])
    if host == "photon.komoot.io":
        q = request.url.params.get("q", "")
        if q.startswith("Fuzzy Museum"):
            return httpx.Response(200, json={"features": [{"geometry": {"coordinates": [120.21, 12.01]}, "properties": {"name": "Fuzzy"}}]})
        return httpx.Response(200, json={"features": []})
    if host == "router.project-osrm.org":
        return httpx.Response(200, json={"code": "Ok", "routes": [{"duration": 900.0, "distance": 6000.0}]})
    return httpx.Response(404)


def toolbox():
    return Toolbox(tavily_api_key="k", http=httpx.Client(transport=httpx.MockTransport(page_routes), follow_redirects=True), cache=Cache(None))


def evidence_option(name, url, **extra):
    data = {
        "name": name,
        "website": url,
        "price": {"value": "1,500 PHP", "status": "confirmed", "source_url": url, "quote": "Admission: 1,500 PHP per person."},
        "hours": {"value": "08:00-17:00", "status": "confirmed", "source_url": url, "quote": "Open 08:00-17:00."},
        "price_usd": 26,
        "sources": [url],
        "lat": 12.0,
        "lng": 120.2,
    }
    data.update(extra)
    return data


def batch_responder(batches, essentials=None, calls=None):
    """Researchers: search -> open the result -> submit the next batch of options. The validator returns nothing new."""
    state = {"batch": 0}

    def respond(messages, tools):
        names = {t["function"]["name"] for t in tools or []}
        if calls is not None:
            calls.append(messages[1]["content"] if len(messages) > 1 else "")
        if not tools:
            return json.dumps({"fields": {}, "gaps": []})
        done = [m for m in messages if m.get("role") == "tool"]
        if "submit_essentials" in names:
            if not done:
                return tool_call("fetch_page", {"url": "https://www.mofa.go.jp/j_info/visit/visa/"})
            if len(done) == 1:
                return tool_call("submit_essentials", {"advisories": essentials or []})
            return "done"
        if not done:
            return tool_call("web_search", {"query": messages[1]["content"][:60]})
        if len(done) == 1:
            url = json.loads(done[0]["content"])["results"][0]["url"]
            return tool_call("fetch_page", {"url": url})
        if len(done) == 2:
            url = json.loads(done[1]["content"])["url"]
            batch = batches[min(state["batch"], len(batches) - 1)]
            state["batch"] += 1
            return tool_call("submit_options", {"options": [evidence_option(n, url, **extra) for n, extra in batch]})
        return "Submitted."

    return respond


def coron_brief(**overrides):
    data = dict(
        travelers=[Traveler(age=18), Traveler(age=18)],
        stops=[Stop(city="Coron", country="Philippines", nights=2)],
        start_date=date(2027, 1, 3),
        end_date=date(2027, 1, 5),
        budget=Budget(amount=2200, currency="USD", scope="total"),
    )
    data.update(overrides)
    return TripBrief(**data)


# --------------------------------------------------- at least 3 viable options


def test_research_keeps_going_until_three_viable_options():
    from backend.app.agents.planner import plan_tasks
    from backend.app.agents.researcher import research_until_viable

    seen = []
    batches = [
        [("Place A", {}), ("Place B", {"age_restriction": {"value": "Ages 21 and over", "status": "estimated", "basis": "bar"}})],
        [("Place A", {}), ("Place C", {}), ("Place D", {})],
    ]
    llm = FakeLLM(batch_responder(batches, calls=seen))
    task = plan_tasks(coron_brief(), categories=["activities"])[0]
    options = research_until_viable(task, coron_brief(), llm, toolbox(), SourceLedger(), min_viable=3, max_batches=3)
    names = [o.name for o in options]
    assert names.count("Place A") == 1  # duplicates are dropped
    assert {"Place A", "Place B", "Place C", "Place D"} == set(names)
    assert sum(o.viable for o in options) >= 3
    place_b = next(o for o in options if o.name == "Place B")
    assert place_b.viable is False and place_b.viability  # kept, flagged, with the reason
    follow_up = [c for c in seen if "Place A" in c and "Task: research activities in Coron" in c]
    assert follow_up, "the second batch must be told what was already found"
    assert all(o.price.status in {"confirmed", "reported"} for o in options)


def test_research_stops_after_one_batch_when_three_are_viable():
    from backend.app.agents.planner import plan_tasks
    from backend.app.agents.researcher import research_until_viable

    llm = FakeLLM(batch_responder([[("Place A", {}), ("Place B", {}), ("Place C", {})]]))
    task = plan_tasks(coron_brief(), categories=["food"])[0]
    options = research_until_viable(task, coron_brief(), llm, toolbox(), SourceLedger(), min_viable=3, max_batches=3)
    assert len(options) == 3
    assert sum(1 for messages, tools in llm.calls if tools and len(messages) == 2) == 1  # one researcher run


def test_unquoted_claims_never_come_out_confirmed():
    from backend.app.agents.planner import plan_tasks
    from backend.app.agents.researcher import research_until_viable

    no_quote = {"price": {"value": "1,500 PHP", "status": "confirmed", "source_url": None}}
    llm = FakeLLM(batch_responder([[("Place A", no_quote), ("Place B", {}), ("Place C", {})]]))
    task = plan_tasks(coron_brief(), categories=["activities"])[0]
    options = research_until_viable(task, coron_brief(), llm, toolbox(), SourceLedger())
    place_a = next(o for o in options if o.name == "Place A")
    assert place_a.price.status == "unverified"


# -------------------------------------------------------------- essentials


def test_essentials_are_researched_with_quotes():
    from backend.app.agents.essentials import research_essentials

    advisories = [
        {"country": "Japan", "topic": "entry", "title": "Visa-free stay", "severity": "info",
         "detail": {"value": "Visa-free for up to 90 days", "status": "confirmed", "source_url": "https://www.mofa.go.jp/j_info/visit/visa/", "quote": "Canadian citizens may stay visa-free for up to 90 days."}},
        {"country": "Japan", "topic": "holidays", "title": "Invented closure", "severity": "warning",
         "detail": {"value": "Everything closes on March 31", "status": "confirmed", "source_url": "https://www.mofa.go.jp/j_info/visit/visa/", "quote": "Everything in Tokyo closes on March 31."}},
    ]
    out = research_essentials(family_brief(), FakeLLM(batch_responder([], essentials=advisories)), toolbox(), SourceLedger())
    assert all(isinstance(a, Advisory) for a in out)
    visa = next(a for a in out if a.topic == "entry")
    assert visa.detail.status == "confirmed" and visa.detail.source_quality == "official"
    invented = next(a for a in out if a.title == "Invented closure")
    assert invented.detail.status == "unverified"  # the quote is not on the page


# ------------------------------------------------------------- geocoding


def test_geocoding_tries_short_name_address_and_photon_and_rejects_far_results():
    from backend.app.agents.researcher import locate

    box = toolbox()
    brief = coron_brief()
    short = Option(id="a", city="Coron", category="activities", name="Short Place (Island Tour) - Coron")
    fuzzy = Option(id="b", city="Coron", category="activities", name="Fuzzy Museum of Coron")
    far = Option(id="c", city="Coron", category="activities", name="Far Place")
    lost = Option(id="d", city="Coron", category="activities", name="Nowhere Inn")
    out = {o.id: locate(o, brief, box) for o in (short, fuzzy, far, lost)}
    assert out["a"].lat == pytest.approx(12.0)
    assert out["b"].lat == pytest.approx(12.01) and out["b"].lng == pytest.approx(120.21)
    assert out["c"].lat is None and any("map" in g.lower() for g in out["c"].gaps)  # 1,000+ km away: rejected
    assert out["d"].lat is None and any("Location not found" in g for g in out["d"].gaps)


# ------------------------------------------------------------------- API


def api_client(tmp_path, llm):
    deps = Deps(store=TripStore(tmp_path / "trips"), llm=llm, toolbox=toolbox(), events=EventBus())
    return TestClient(create_app(deps)), deps


def test_find_more_hide_essentials_and_travel_times_api(tmp_path):
    batches = [
        [("Place A", {}), ("Place B", {}), ("Place C", {})],
        [("Place D", {}), ("Place E", {})],
    ]
    advisories = [{"country": "Philippines", "topic": "entry", "title": "Entry", "severity": "info",
                   "detail": {"value": "90 days", "status": "confirmed", "source_url": "https://www.mofa.go.jp/j_info/visit/visa/", "quote": "Canadian citizens may stay visa-free for up to 90 days."}}]
    client, deps = api_client(tmp_path, FakeLLM(batch_responder(batches, essentials=advisories)))
    trip_id = client.post("/api/trips", json={"title": "Coron"}).json()["id"]
    trip = deps.store.get(trip_id)
    trip.brief = coron_brief()
    deps.store.save(trip)
    base = f"/api/trips/{trip_id}"

    first = client.post(f"{base}/research?wait=true&category=activities").json()
    assert len(first["options"]) == 3
    more = client.post(f"{base}/research/more?wait=true&city=Coron&category=activities").json()
    assert len(more["options"]) == 5 and {o["name"] for o in first["options"]} <= {o["name"] for o in more["options"]}

    target = more["options"][0]["id"]
    assert client.post(f"{base}/hidden", json={"option_id": target, "hidden": True}).json() == {"hidden": [target]}
    assert client.get(f"{base}/compare?ids={target},{more['options'][1]['id']}").status_code == 400  # hidden options are not compared

    essentials = client.post(f"{base}/essentials?wait=true").json()
    assert essentials["essentials"][0]["detail"]["status"] == "confirmed"

    # saving a lodging gives every option in that city a travel time from it
    trip = deps.store.get(trip_id)
    from backend.app.models import Option as Opt

    trip.options.append(Opt(id="hotel", city="Coron", category="lodging", name="Hotel One", lat=12.01, lng=120.21))
    deps.store.save(trip)
    client.post(f"{base}/saved", json={"option_id": "hotel", "saved": True})
    options = {o["id"]: o for o in client.get(base).json()["options"]}
    travel = options[more["options"][1]["id"]]["travel_from_lodging"]
    assert travel["from_name"] == "Hotel One" and travel["status"] == "estimated"
    assert travel["minutes"] > 0 and travel["mode"] in {"walking", "driving"} and travel["source"] in {"osrm", "haversine"}
