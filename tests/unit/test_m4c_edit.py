"""M4c extras: chaining edge cases, editing helpers and API, checker details, budget, planning fallbacks."""

import json
from datetime import date, datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.agent.fake import FakeLLM
from backend.app.budget import budget_summary
from backend.app.checker import check_itinerary
from backend.app.deps import Deps
from backend.app.events import EventBus
from backend.app.itinerary import add_item, chain_day, plan_itinerary, remove_item, replan_day, swap_item
from backend.app.main import create_app
from backend.app.models import Budget, Claim, ItineraryItem, Option, Stop, Traveler, TripBrief
from backend.app.store import TripStore
from backend.app.tools import Cache, Toolbox

TUE, WED = date(2027, 6, 15), date(2027, 6, 16)


def brief(**overrides):
    data = dict(
        travelers=[Traveler(age=34), Traveler(age=35)],
        stops=[Stop(city="Paris", country="France", nights=4)],
        start_date=date(2027, 6, 14),
        end_date=date(2027, 6, 18),
        budget=Budget(amount=2000, currency="USD", scope="total"),
        day_start="09:00",
        day_end="21:00",
    )
    data.update(overrides)
    return TripBrief(**data)


def opt(id, category="activities", minutes=60, **kw):
    data = dict(id=id, city="Paris", category=category, name=id.title(), lat=48.86, lng=2.34, est_duration_min=minutes)
    data.update(kw)
    return Option(**data)


HOTEL = opt("hotel", "lodging", None, price_usd=100)
A, B, C = opt("a", minutes=60, price_usd=10), opt("b", minutes=60, price_usd=20), opt("c", minutes=60, price_usd=30)
LUNCH, SUPPER = opt("lunch", "food", 60, price_usd=15), opt("supper", "food", 60, price_usd=25)
every20 = lambda a, b: 20


def hm(dt):
    return dt.strftime("%H:%M")


def make_trip(tmp_path, options, saved, **brief_kw):
    store = TripStore(tmp_path)
    trip = store.create(title="t")
    trip.brief = brief(**brief_kw)
    trip.options = options
    trip.saved = saved
    store.save(trip)
    return store, trip


# --------------------------------------------------------------- chaining


def test_second_meal_waits_for_dinner_time_and_the_first_for_lunch_time():
    items, _ = chain_day(TUE, [LUNCH, SUPPER], brief(), every20, lodging=HOTEL)
    assert [(i.option_id, hm(i.start)) for i in items] == [("lunch", "11:30"), ("supper", "18:00")]


def test_transport_with_no_departure_left_is_unscheduled_with_the_reason():
    train = opt("train", "transport", 45, departures=["07:15", "08:00"])
    items, left = chain_day(TUE, [train], brief(), every20, lodging=HOTEL)
    assert items == [] and left[0].reason.startswith("No departure after")


def test_visit_that_would_end_after_the_day_counting_the_way_back_is_unscheduled():
    late = opt("late", minutes=60)
    # 19:40 + 20 travel = 20:00 start, 21:00 end, and 20 min back to the hotel is 21:20: after the 21:00 day end
    items, left = chain_day(TUE, [late], brief(day_start="19:40", day_end="21:00"), every20, lodging=HOTEL)
    assert items == [] and left[0].reason == "Does not fit before 21:00"
    fits, _ = chain_day(TUE, [late], brief(day_start="18:00", day_end="21:00"), every20, lodging=HOTEL)
    assert [hm(i.start) for i in fits] == ["18:20"]


def test_locked_item_in_the_way_with_no_later_gap_is_explained():
    locked = ItineraryItem(id="L", option_id="a", day=TUE, start=datetime(2027, 6, 15, 9, 0), end=datetime(2027, 6, 15, 20, 30), locked=True, timing="user")
    items, left = chain_day(TUE, [B], brief(), every20, lodging=HOTEL, locked=[locked], known={"a": A})
    assert [i.option_id for i in items] == ["a"]
    assert "Overlaps A" in left[0].reason


def test_an_item_that_fits_before_a_locked_one_is_placed_before_it():
    locked = ItineraryItem(id="L", option_id="c", day=TUE, start=datetime(2027, 6, 15, 14, 0), end=datetime(2027, 6, 15, 15, 0), locked=True, timing="user")
    items, left = chain_day(TUE, [A, B], brief(), every20, lodging=HOTEL, locked=[locked], known={"c": C})
    assert left == []
    assert [(i.option_id, hm(i.start)) for i in items] == [("a", "09:20"), ("b", "10:40"), ("c", "14:00")]


def test_forced_placement_never_drops_and_the_checker_reports_the_break():
    closed_tuesdays = opt("museum", open_hours={d: ["09:00-18:00"] for d in ["mon", "wed"]})
    items, left = chain_day(TUE, [closed_tuesdays], brief(), every20, lodging=HOTEL, force=True)
    assert left == [] and len(items) == 1
    issues = check_itinerary(items, {"museum": closed_tuesdays}, brief())
    assert "closed" in {i.kind for i in issues}


def test_travel_from_prev_is_zero_without_a_lodging_and_filled_otherwise():
    items, _ = chain_day(TUE, [A, B], brief(), every20)
    assert [i.travel_from_prev_min for i in items] == [0, 20]
    with_hotel, _ = chain_day(TUE, [A, B], brief(), every20, lodging=HOTEL)
    assert [i.travel_from_prev_min for i in with_hotel] == [20, 20]


def test_a_day_window_placeholder_is_only_claimed_for_the_first_and_last_items():
    items, _ = chain_day(TUE, [A, B, C], brief(day_start=None, day_end=None), every20, lodging=HOTEL)
    assert [i.timing for i in items] == ["placeholder", "estimated", "placeholder"]
    assert any("start" in n.lower() for n in items[0].timing_notes)
    assert any("end" in n.lower() for n in items[2].timing_notes)


# ------------------------------------------------------------- checker


def item(id, option_id, start, end, day=TUE):
    s, e = (datetime.combine(day, datetime.strptime(t, "%H:%M").time()) for t in (start, end))
    return ItineraryItem(id=id, option_id=option_id, day=day, start=s, end=e)


def test_starting_before_the_day_start_is_a_day_window_issue():
    issues = check_itinerary([item("1", "a", "07:30", "08:30")], {"a": A}, brief())
    assert [i.kind for i in issues] == ["day_window"] and "07:30" in issues[0].message


def test_transit_limit_counts_the_legs_to_and_from_the_lodging_only_when_given():
    day = [item("1", "a", "10:00", "11:00"), item("2", "b", "12:00", "13:00")]
    options = {"a": A, "b": B, "hotel": HOTEL}
    limit = brief(max_transit_min_per_day=50)
    assert "transit_limit" not in {i.kind for i in check_itinerary(day, options, limit, travel=every20)}  # 20 between items
    with_hotel = check_itinerary(day, options, limit, travel=every20, lodging={"Paris": HOTEL})
    assert "transit_limit" in {i.kind for i in with_hotel}  # 20 + 20 + 20


def test_no_age_or_access_issue_when_nothing_is_known():
    plain = opt("plain")
    assert check_itinerary([item("1", "plain", "10:00", "11:00")], {"plain": plain}, brief(travelers=[Traveler(age=5)])) == []


# -------------------------------------------------------------- editing


def test_replan_keeps_ids_and_locked_items(tmp_path):
    _store, trip = make_trip(tmp_path, [HOTEL, A, B, C], ["hotel", "a", "b", "c"])
    first = plan_itinerary(trip, llm=None, travel=every20)
    trip.itinerary = first.items
    day = first.items[0].day
    before = {i.id: i for i in first.items if i.day == day}
    locked_id = next(iter(before))
    trip.itinerary = [i.model_copy(update={"locked": True}) if i.id == locked_id else i for i in trip.itinerary]
    items, _left = replan_day(trip, day, every20)
    after = {i.id: i for i in items if i.day == day}
    assert set(after) == set(before)
    assert after[locked_id].start == before[locked_id].start


def test_swap_keeps_the_id_rechains_later_items_and_explains_the_swapped_out_option(tmp_path):
    _store, trip = make_trip(tmp_path, [HOTEL, A, B, C], ["hotel", "a", "b", "c"])
    day_plan = FakeLLM([json.dumps({"days": {"2027-06-15": ["a", "b"]}})])
    result = plan_itinerary(trip, llm=day_plan, travel=every20)
    trip.itinerary, trip.unscheduled = result.items, result.unscheduled
    first = next(i for i in result.items if i.option_id == "a")
    second = next(i for i in result.items if i.option_id == "b")
    items, unscheduled = swap_item(trip, first.id, "c", every20)
    swapped = next(i for i in items if i.id == first.id)
    assert swapped.option_id == "c" and swapped.start == first.start
    moved = next(i for i in items if i.id == second.id)
    assert moved.start == swapped.end + (moved.start - swapped.end) and moved.start >= swapped.end
    assert any(u.option_id == "a" and u.reason.startswith("Swapped out") for u in unscheduled)
    assert all(u.option_id != "c" for u in unscheduled)


def test_swap_of_a_locked_item_keeps_the_users_start(tmp_path):
    _store, trip = make_trip(tmp_path, [HOTEL, A, B], ["hotel", "a", "b"])
    locked = ItineraryItem(id="L", option_id="a", day=TUE, start=datetime(2027, 6, 15, 15, 0), end=datetime(2027, 6, 15, 16, 0), locked=True, timing="user")
    trip.itinerary = [locked]
    items, _ = swap_item(trip, "L", "b", every20)
    assert (items[0].id, items[0].option_id, hm(items[0].start), items[0].timing) == ("L", "b", "15:00", "user")


def test_remove_then_add_round_trip_and_the_forced_item_is_reported(tmp_path):
    museum = opt("museum", open_hours={d: ["09:00-18:00"] for d in ["mon", "wed"]})
    _store, trip = make_trip(tmp_path, [HOTEL, A, museum], ["hotel", "a", "museum"])
    trip.itinerary = [item("1", "a", "10:00", "11:00")]
    items, unscheduled = remove_item(trip, "1")
    assert items == [] and [(u.option_id, u.reason) for u in unscheduled] == [("a", "Removed by you")]
    trip.itinerary, trip.unscheduled = [item("1", "a", "10:00", "11:00")], []
    added, left = add_item(trip, "museum", TUE, every20)  # closed on Tuesdays, still added
    placed = next(i for i in added if i.option_id == "museum")
    assert placed.start >= datetime(2027, 6, 15, 11, 20) and left == []
    assert "closed" in {i.kind for i in check_itinerary(added, {o.id: o for o in trip.options}, trip.brief, every20)}


def client_for(store, llm=None):
    return TestClient(create_app(Deps(store=store, llm=llm or FakeLLM(lambda m, t: "no idea"), events=EventBus())))


def test_put_marks_only_moved_items_as_the_users_and_returns_dropped_ones_as_unscheduled(tmp_path):
    store, trip = make_trip(tmp_path, [HOTEL, A, B], ["hotel", "a", "b"])
    client = client_for(store)
    base = f"/api/trips/{trip.id}"
    draft = client.post(f"{base}/itinerary/draft").json()
    assert {i["timing"] for i in draft["items"]} <= {"researched", "estimated", "placeholder"}
    kept, dropped = draft["items"][0], draft["items"][1]
    same = client.put(f"{base}/itinerary", json={"items": [kept]}).json()
    assert same["items"][0]["timing"] == kept["timing"] and not same["items"][0]["locked"]
    assert [(u["option_id"], u["reason"]) for u in same["unscheduled"] if u["option_id"] == dropped["option_id"]] == [(dropped["option_id"], "Removed by you")]
    assert client.put(f"{base}/itinerary", json={"items": [dict(kept, option_id="nope")]}).status_code == 400


def test_edit_endpoints_404_on_unknown_ids(tmp_path):
    store, trip = make_trip(tmp_path, [HOTEL, A], ["hotel", "a"])
    client = client_for(store)
    base = f"/api/trips/{trip.id}"
    assert client.post(f"{base}/itinerary/swap", json={"item_id": "x", "option_id": "a"}).status_code == 404
    assert client.delete(f"{base}/itinerary/items/x").status_code == 404
    assert client.post(f"{base}/itinerary/add", json={"option_id": "x", "day": "2027-06-15"}).status_code == 404


def test_only_saved_visible_options_can_be_swapped_in_or_added(tmp_path):
    store, trip = make_trip(tmp_path, [HOTEL, A, B, C], ["hotel", "a", "c"])  # b exists but is not saved
    client = client_for(store)
    base = f"/api/trips/{trip.id}"
    draft = client.post(f"{base}/itinerary/draft").json()
    first = draft["items"][0]
    assert client.post(f"{base}/itinerary/swap", json={"item_id": first["id"], "option_id": "b"}).status_code == 409
    assert client.post(f"{base}/itinerary/add", json={"option_id": "b", "day": "2027-06-16"}).status_code == 409
    assert client.post(f"{base}/hidden", json={"option_id": "c", "hidden": True}).status_code == 200
    assert client.post(f"{base}/itinerary/swap", json={"item_id": first["id"], "option_id": "c"}).status_code == 409
    assert [i.id for i in store.get(trip.id).itinerary] == [i["id"] for i in draft["items"]]  # nothing was changed


def test_over_budget_is_an_issue_in_the_api_results(tmp_path):
    pricey = opt("pricey", price_usd=5000)
    store, trip = make_trip(tmp_path, [HOTEL, pricey], ["hotel", "pricey"])
    result = client_for(store).post(f"/api/trips/{trip.id}/itinerary/draft").json()
    assert result["budget"]["status"] == "over"
    assert "over_budget" in {i["kind"] for i in result["issues"]}


# ---------------------------------------------------------------- planning


def test_an_unusable_agent_reply_falls_back_and_a_worse_repair_is_ignored(tmp_path):
    _store, trip = make_trip(tmp_path, [HOTEL, A, B], ["hotel", "a", "b"])
    fallback = plan_itinerary(trip, llm=FakeLLM(["not json"]), travel=every20)
    assert {i.option_id for i in fallback.items} == {"a", "b"}

    good = json.dumps({"days": {"2027-06-15": ["a"]}})  # b is not placed: one problem
    worse = json.dumps({"days": {"2027-06-15": ["zzz"], "2030-01-01": ["a"]}})  # nothing usable: ignored
    llm = FakeLLM([good, worse])
    result = plan_itinerary(trip, llm=llm, travel=every20)
    assert [i.option_id for i in result.items] == ["a"] and len(llm.calls) == 2
    assert [(u.option_id, u.reason) for u in result.unscheduled] == [("b", "Not placed by the planner")]


def test_default_travel_is_used_without_a_function_and_dates_missing_are_explained(tmp_path):
    _store, trip = make_trip(tmp_path, [HOTEL, A], ["hotel", "a"], start_date=None, end_date=None)
    result = plan_itinerary(trip, llm=None)
    assert result.items == [] and result.unscheduled[0].reason == "Trip dates are not set"


def test_options_closed_every_day_of_the_stop_are_explained_in_the_fallback(tmp_path):
    never = opt("never", open_hours={"sun": ["10:00-12:00"]})
    _store, trip = make_trip(tmp_path, [HOTEL, never], ["hotel", "never"], start_date=date(2027, 6, 14), end_date=date(2027, 6, 18))
    result = plan_itinerary(trip, llm=None, travel=every20)
    assert [(u.option_id, u.reason) for u in result.unscheduled] == [("never", "Closed on every day of this stop")]


# ------------------------------------------------------------------ budget


def test_budget_scopes_unknown_nights_and_meal_counts(tmp_path):
    _store, trip = make_trip(tmp_path, [HOTEL, LUNCH, A], ["hotel", "lunch", "a"], budget=Budget(amount=500, currency="USD", scope="per_person"))
    trip.itinerary = [item("1", "lunch", "12:00", "13:00"), item("2", "lunch", "12:00", "13:00", day=WED)]
    summary = budget_summary(trip)
    assert summary["budget_usd"] == 1000  # per person x 2 travellers
    assert summary["total_usd"] == 100 * 4 * 2 + 15 * 2 * 2 + 10 * 2
    assert summary["fx_source"] is None
    trip.brief.stops = [Stop(city="Paris", country="France"), Stop(city="Nice", country="France")]
    assert "hotel" in budget_summary(trip)["unknown"]  # nights unknown with several stops


def test_an_unpriced_option_stops_the_budget_saying_within_but_over_is_still_over(tmp_path):
    unpriced = opt("unpriced", price_usd=None)
    _store, trip = make_trip(tmp_path, [HOTEL, A, unpriced], ["a", "unpriced"], budget=Budget(amount=1000, currency="USD", scope="total"))
    partial = budget_summary(trip)
    assert partial["total_usd"] == 20 and partial["unknown"] == ["unpriced"] and partial["status"] == "unknown"
    trip.brief.budget = Budget(amount=10, currency="USD", scope="total")
    assert budget_summary(trip)["status"] == "over"  # the priced options alone already exceed it
    trip.saved = ["a"]
    trip.brief.budget = Budget(amount=1000, currency="USD", scope="total")
    assert budget_summary(trip)["status"] == "within"


def test_budget_without_an_exchange_rate_is_unknown_not_a_guess(tmp_path):
    _store, trip = make_trip(tmp_path, [HOTEL, A], ["hotel", "a"], budget=Budget(amount=500, currency="EUR", scope="total"))
    no_box = budget_summary(trip)
    assert no_box["status"] == "unknown" and no_box["budget_usd"] is None and "EUR" in no_box["fx_source"]
    down = Toolbox(None, http=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503))), cache=Cache(None))
    assert budget_summary(trip, toolbox=down)["status"] == "unknown"


def test_fx_rate_is_cached_and_reports_errors():
    calls = []

    def handler(request):
        calls.append(request.url.params["from"])
        return httpx.Response(200, json={"base": "EUR", "date": "2027-06-01", "rates": {"USD": 1.1}})

    box = Toolbox(None, http=httpx.Client(transport=httpx.MockTransport(handler)), cache=Cache(None))
    first, second = box.fx_rate("eur", "usd"), box.fx_rate("EUR", "USD")
    assert first["rate"] == 1.1 and first["date"] == "2027-06-01" and second == first and calls == ["EUR"]
    assert box.fx_rate("USD", "USD")["rate"] == 1.0
    assert "error" in box.fx_rate("", "USD")


def test_a_pace_word_the_interviewer_may_use_is_accepted():
    assert TripBrief(pace="balanced").pace == "moderate"
    assert TripBrief(pace="packed").pace == "packed"
    assert TripBrief(pace="").pace is None
