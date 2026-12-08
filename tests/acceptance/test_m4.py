"""M4 acceptance: fit-score decision model, workspace + compare, itinerary draft, deterministic schedule checker."""

import json
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient

from backend.app.agent.fake import FakeLLM
from backend.app.checker import check_itinerary
from backend.app.deps import Deps
from backend.app.events import EventBus
from backend.app.itinerary import draft_itinerary
from backend.app.main import create_app
from backend.app.models import Budget, Claim, ItineraryItem, Option, Priorities, Stop, Traveler, TripBrief
from backend.app.scoring import fit_score, score_options
from backend.app.store import TripStore


def brief(**overrides):
    data = dict(
        travelers=[Traveler(age=29), Traveler(age=31)],
        stops=[Stop(city="Paris", country="France", nights=4)],
        start_date=date(2027, 6, 14),
        end_date=date(2027, 6, 18),
        budget=Budget(amount=2000, currency="USD", scope="total"),
        interests=["museums", "cafes"],
    )
    data.update(overrides)
    return TripBrief(**data)


def opt(id, **overrides):
    data = dict(id=id, city="Paris", category="activities", name=id.title(), lat=48.86, lng=2.34)
    data.update(overrides)
    return Option(**data)


# ------------------------------------------------------------------ scoring


def test_breakdown_sums_to_score_and_is_in_range():
    option = opt("louvre", description="World famous art museums", price_usd=22, tags=["museum"])
    score, breakdown = fit_score(option, brief())
    assert 0 <= score <= 100
    assert sum(breakdown.values()) == pytest.approx(score, abs=0.1)
    assert set(breakdown) == {"budget", "interests", "proximity"}  # accessibility is not asked for


def test_weights_change_the_ranking():
    cheap_far = opt("cheap", price_usd=5, lat=48.95, lng=2.50, description="museums")
    pricey_near = opt("pricey", price_usd=400, lat=48.860, lng=2.340, description="museums")
    others = [opt(f"o{i}", lat=48.86, lng=2.34) for i in range(3)]

    def ranking(priorities):
        b = brief(priorities=priorities)
        scored = score_options([cheap_far, pricey_near, *others], b)
        mine = [o for o in scored if o.id in {"cheap", "pricey"}]
        return [o.id for o in sorted(mine, key=lambda o: o.fit_score, reverse=True)]

    assert ranking(Priorities(budget=1.0, interests=0.0, accessibility=0.0, proximity=0.0)) == ["cheap", "pricey"]
    assert ranking(Priorities(budget=0.0, interests=0.0, accessibility=0.0, proximity=1.0)) == ["pricey", "cheap"]


def test_score_options_sets_fields_without_reordering():
    options = [opt("a", price_usd=10), opt("b", price_usd=900)]
    scored = score_options(options, brief())
    assert [o.id for o in scored] == ["a", "b"]
    assert all(o.fit_score is not None and o.fit_breakdown for o in scored)
    assert scored[0].fit_breakdown["budget"] > scored[1].fit_breakdown["budget"]


def test_interest_match_raises_score():
    match = opt("match", description="Cozy cafes and small museums")
    miss = opt("miss", description="Nightclub")
    b = brief(priorities=Priorities(budget=0, interests=1, accessibility=0, proximity=0))
    assert fit_score(match, b)[0] > fit_score(miss, b)[0]


def test_accessibility_counts_when_the_traveller_needs_it():
    b = brief(constraints=["wheelchair user, cannot manage stairs"], priorities=Priorities(budget=0, interests=0, accessibility=1, proximity=0))
    step_free = opt("good", accessibility=Claim(value="Step-free entrance and elevator to all floors", status="confirmed"))
    stairs = opt("bad", accessibility=Claim(value="Stairs only, no elevator", status="confirmed"))
    unknown = opt("unknown")
    good, bad, unk = (fit_score(o, b) for o in (step_free, stairs, unknown))
    assert good[0] > unk[0] > bad[0]
    assert "accessibility" in good[1]


def test_unknown_price_and_budget_are_neutral():
    score, breakdown = fit_score(opt("x"), brief(budget=Budget(), priorities=Priorities(budget=1, interests=0, accessibility=0, proximity=0)))
    assert score == pytest.approx(50, abs=0.1)


# ------------------------------------------------------------------ checker

DAY = date(2027, 6, 15)  # a Tuesday


def item(id, option_id, start, end, day=DAY):
    h1, m1 = map(int, start.split(":"))
    h2, m2 = map(int, end.split(":"))
    return ItineraryItem(id=id, option_id=option_id, day=day, start=datetime(day.year, day.month, day.day, h1, m1), end=datetime(day.year, day.month, day.day, h2, m2))


LOUVRE = opt("louvre", name="Louvre", lat=48.8606, lng=2.3376, open_hours={"mon": ["09:00-18:00"], "wed": ["09:00-21:00"], "thu": ["09:00-18:00"], "fri": ["09:00-21:00"], "sat": ["09:00-18:00"], "sun": ["09:00-18:00"]})
ORSAY = opt("orsay", name="Musee d'Orsay", lat=48.8600, lng=2.3266, open_hours={d: ["09:30-18:00"] for d in ["tue", "wed", "fri", "sat", "sun"]})
VERSAILLES = opt("versailles", name="Versailles", lat=48.8049, lng=2.1204)
CAFE = opt("cafe", name="Cafe de Flore", category="food", lat=48.8541, lng=2.3326)
OPTIONS = {o.id: o for o in (LOUVRE, ORSAY, VERSAILLES, CAFE)}


def kinds(issues):
    return sorted({i.kind for i in issues})


def test_clean_day_has_no_issues():
    items = [item("1", "orsay", "10:00", "12:00"), item("2", "cafe", "12:30", "13:30")]
    assert check_itinerary(items, OPTIONS, brief()) == []


def test_overlap():
    items = [item("1", "orsay", "10:00", "12:00"), item("2", "cafe", "11:30", "12:30")]
    issues = check_itinerary(items, OPTIONS, brief())
    assert kinds(issues) == ["overlap"]
    assert "Musee d'Orsay" in issues[0].message and "Cafe de Flore" in issues[0].message


def test_closed_day_and_outside_hours():
    closed = check_itinerary([item("1", "louvre", "10:00", "12:00")], OPTIONS, brief())  # Louvre is closed on Tuesdays
    assert kinds(closed) == ["closed"] and closed[0].item_id == "1"
    late = check_itinerary([item("1", "orsay", "17:00", "19:00")], OPTIONS, brief())
    assert kinds(late) == ["closed"]


def test_not_enough_travel_time():
    items = [item("1", "orsay", "09:30", "11:00"), item("2", "versailles", "11:05", "14:00")]
    issues = check_itinerary(items, OPTIONS, brief(), travel=lambda a, b: 45)
    assert kinds(issues) == ["travel"]
    assert issues[0].item_id == "2" and "45" in issues[0].message
    # without a travel function, distance gives the estimate (about 17 km here)
    assert kinds(check_itinerary(items, OPTIONS, brief())) == ["travel"]


def test_overloaded_day():
    items = [
        item("1", "orsay", "09:30", "12:30"),
        item("2", "cafe", "12:45", "13:45"),
        item("3", "versailles", "15:00", "20:00"),
        item("4", "cafe", "20:45", "22:30"),
    ]
    issues = check_itinerary(items, OPTIONS, brief(), travel=lambda a, b: 10)
    assert "overload" in kinds(issues)


def test_outside_the_trip():
    outside = date(2027, 7, 1)
    issues = check_itinerary([item("1", "cafe", "12:00", "13:00", day=outside)], OPTIONS, brief())
    assert kinds(issues) == ["outside_trip"]


# ---------------------------------------------------------------- itinerary


def paris_trip(store):
    trip = store.create(title="Paris")
    trip.brief = brief()
    trip.options = [LOUVRE, ORSAY, VERSAILLES, CAFE, opt("hotel", category="lodging", name="Hotel")]
    trip.saved = ["louvre", "orsay", "versailles", "cafe", "hotel"]
    store.save(trip)
    return trip


def test_greedy_draft_is_clean_and_uses_saved_options(tmp_path):
    trip = paris_trip(TripStore(tmp_path))
    items = draft_itinerary(trip, llm=None, travel=lambda a, b: 15)
    used = {i.option_id for i in items}
    assert used <= {"louvre", "orsay", "versailles", "cafe"} and "hotel" not in used
    assert {"orsay", "versailles", "cafe"} <= used
    assert all(trip.brief.start_date <= i.day <= trip.brief.end_date for i in items)
    issues = check_itinerary(items, {o.id: o for o in trip.options}, trip.brief, travel=lambda a, b: 15)
    assert [i for i in issues if i.kind in {"overlap", "closed", "outside_trip"}] == []
    assert len({i.id for i in items}) == len(items)


def test_llm_draft_is_used_when_valid_and_ignored_when_not(tmp_path):
    trip = paris_trip(TripStore(tmp_path))
    # M4c: the agent picks days and order; code chains the times (09:00 placeholder start + 15 min, Orsay opens 09:30)
    reply = json.dumps({"days": {"2027-06-16": ["orsay", "ghost"]}})
    items = draft_itinerary(trip, llm=FakeLLM(lambda m, t: reply), travel=lambda a, b: 15)
    assert [(i.option_id, i.day.isoformat(), i.start.strftime("%H:%M")) for i in items] == [("orsay", "2027-06-16", "09:30")]
    assert items[0].end > items[0].start
    fallback = draft_itinerary(trip, llm=FakeLLM(["no idea"]), travel=lambda a, b: 15)
    assert {"orsay", "versailles", "cafe"} <= {i.option_id for i in fallback}


# ----------------------------------------------------------------------- API


def test_workspace_compare_and_itinerary_api(tmp_path):
    store = TripStore(tmp_path)
    trip = paris_trip(store)
    trip.saved = []
    store.save(trip)
    client = TestClient(create_app(Deps(store=store, llm=FakeLLM(lambda m, t: "no idea"), events=EventBus())))
    base = f"/api/trips/{trip.id}"

    assert client.post(f"{base}/saved", json={"option_id": "orsay", "saved": True}).json() == {"saved": ["orsay"]}
    client.post(f"{base}/saved", json={"option_id": "cafe", "saved": True})
    client.post(f"{base}/saved", json={"option_id": "versailles", "saved": True})
    assert client.post(f"{base}/saved", json={"option_id": "cafe", "saved": False}).json() == {"saved": ["orsay", "versailles"]}
    assert client.post(f"{base}/saved", json={"option_id": "nope", "saved": True}).status_code == 404

    compare = client.get(f"{base}/compare?ids=orsay,louvre").json()
    assert compare["options"] == ["orsay", "louvre"]
    rows = {row["field"]: row for row in compare["rows"]}
    assert {"price", "hours", "age_restriction", "accessibility", "address", "fit_score", "sources"} <= set(rows)
    assert set(rows["price"]["values"]) == {"orsay", "louvre"}
    assert rows["price"]["values"]["orsay"]["status"] == "unverified"
    assert client.get(f"{base}/compare?ids=orsay").status_code == 400

    draft = client.post(f"{base}/itinerary/draft").json()
    assert draft["items"] and isinstance(draft["issues"], list)
    assert {i["option_id"] for i in draft["items"]} <= {"orsay", "versailles"}

    items = draft["items"]
    clash = dict(items[0], id="clash")
    put = client.put(f"{base}/itinerary", json={"items": items + [clash]})
    assert put.status_code == 200
    assert "overlap" in {i["kind"] for i in put.json()["issues"]}
    assert len(store.get(trip.id).itinerary) == len(items) + 1

    checked = client.post(f"{base}/itinerary/check", json={"items": items}).json()
    assert "overlap" not in {i["kind"] for i in checked["issues"]}
    assert len(store.get(trip.id).itinerary) == len(items) + 1  # check does not save
