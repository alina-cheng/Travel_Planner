"""M4c acceptance: an itinerary chained from researched availability, durations and the traveller's criteria.

No fixed time slots. The agent decides which day each saved option goes on and in what order; code
chains exact times: start = previous end + travel time, not before opening or a transport departure,
lasting the researched duration, within the traveller's day window. Every item says where its timing
came from (researched / estimated / placeholder / user) with notes; what does not fit is listed as
unscheduled with a reason. The agent sees the checker's issues and gets one repair round. Users can
move (lock), resize, swap, remove, add and re-plan. Budget and constraint checks. All offline.
"""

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
from backend.app.itinerary import chain_day, plan_itinerary
from backend.app.main import create_app
from backend.app.models import Budget, Claim, ItineraryItem, Option, Stop, Traveler, TripBrief
from backend.app.store import TripStore
from backend.app.tools import Cache, Toolbox

TUE, WED = date(2027, 6, 15), date(2027, 6, 16)


def brief(**overrides):
    data = dict(
        travelers=[Traveler(age=34, notes="manual wheelchair"), Traveler(age=35)],
        stops=[Stop(city="Paris", country="France", nights=4)],
        start_date=date(2027, 6, 14),
        end_date=date(2027, 6, 18),
        budget=Budget(amount=2000, currency="USD", scope="total"),
        day_start="09:00",
        day_end="21:00",
    )
    data.update(overrides)
    return TripBrief(**data)


def hours_claim(text):
    return Claim(value=text, status="confirmed", source_url="https://x.example/", quote=f"Opening hours: {text}")


def researched(minutes):
    return Claim(value=f"about {minutes} minutes", status="confirmed", source_url="https://x.example/", quote=f"Allow about {minutes} minutes")


HOTEL = Option(id="hotel", city="Paris", category="lodging", name="Hotel Lumiere", lat=48.857, lng=2.333, price_usd=100, price_unit="per night")
ORSAY = Option(id="orsay", city="Paris", category="activities", name="Musee d'Orsay", lat=48.86, lng=2.3266, est_duration_min=120, duration=researched(120), hours=hours_claim("09:30-18:00, closed Monday and Thursday"), open_hours={d: ["09:30-18:00"] for d in ["tue", "wed", "fri", "sat", "sun"]}, price_usd=17)
LOUVRE = Option(id="louvre", city="Paris", category="activities", name="Louvre", lat=48.8606, lng=2.3376, est_duration_min=180, duration=researched(180), hours=hours_claim("09:00-18:00, closed Tuesday"), open_hours={d: ["09:00-18:00"] for d in ["mon", "wed", "thu", "fri", "sat", "sun"]}, price_usd=24)
CAFE = Option(id="cafe", city="Paris", category="food", name="Cafe de Flore", lat=48.854, lng=2.3326, est_duration_min=75, duration=Claim(value="about 75 minutes", status="estimated", basis="typical sit-down lunch"), price_usd=35)
VERSAILLES = Option(id="versailles", city="Paris", category="activities", name="Versailles", lat=48.8049, lng=2.1204, price_usd=21)
TRAIN = Option(id="train", city="Paris", category="transport", name="RER C to Versailles", departures=["07:15", "13:00", "16:45"], est_duration_min=45, duration=researched(45), price_usd=4)
BUS = Option(id="bus", city="Paris", category="transport", name="Shuttle bus", est_duration_min=40, duration=researched(40), price_usd=6)
ALL = [HOTEL, ORSAY, LOUVRE, CAFE, VERSAILLES, TRAIN, BUS]
BY_ID = {o.id: o for o in ALL}


def every(minutes):
    return lambda a, b: minutes


def hm(dt):
    return dt.strftime("%H:%M")


# ----------------------------------------------------------------- chaining


def test_chain_day_uses_travel_opening_times_and_durations():
    items, unscheduled = chain_day(TUE, [ORSAY, CAFE, VERSAILLES], brief(), every(20), lodging=HOTEL)
    assert [(i.option_id, hm(i.start), hm(i.end)) for i in items] == [
        ("orsay", "09:30", "11:30"),  # 09:00 + 20 min from the hotel = 09:20, but it opens at 09:30
        ("cafe", "11:50", "13:05"),  # 11:30 + 20 min travel; 75 min estimated
        ("versailles", "13:25", "15:25"),  # no duration in research: a 120 min placeholder
    ]
    assert unscheduled == []
    timing = {i.option_id: i for i in items}
    assert timing["orsay"].timing == "researched"
    assert timing["cafe"].timing == "estimated" and any("typical sit-down lunch" in n for n in timing["cafe"].timing_notes)
    assert timing["versailles"].timing == "placeholder" and any("duration" in n.lower() for n in timing["versailles"].timing_notes)
    assert timing["cafe"].travel_from_prev_min == 20
    assert all(i.day == TUE for i in items)


def test_transport_waits_for_its_next_researched_departure():
    items, _ = chain_day(TUE, [ORSAY, TRAIN, VERSAILLES], brief(), every(20), lodging=HOTEL)
    train = next(i for i in items if i.option_id == "train")
    assert hm(train.start) == "13:00" and hm(train.end) == "13:45"  # orsay ends 11:30, +20 = 11:50, next departure 13:00
    after = next(i for i in items if i.option_id == "versailles")
    assert hm(after.start) == "14:05"


def test_transport_without_a_departure_time_is_a_transparent_placeholder():
    items, _ = chain_day(TUE, [BUS], brief(), every(20), lodging=HOTEL)
    assert items[0].timing == "placeholder"
    assert any("departure" in n.lower() for n in items[0].timing_notes)


def test_missing_day_window_is_a_placeholder_not_a_silent_default():
    items, _ = chain_day(TUE, [ORSAY], brief(day_start=None, day_end=None), every(20), lodging=HOTEL)
    assert items[0].timing == "placeholder"
    assert any("start" in n.lower() for n in items[0].timing_notes)


def test_what_does_not_fit_is_unscheduled_with_a_reason():
    items, unscheduled = chain_day(TUE, [LOUVRE, ORSAY, VERSAILLES, CAFE], brief(day_end="13:30"), every(20), lodging=HOTEL)
    reasons = {u.option_id: u.reason for u in unscheduled}
    assert "louvre" in reasons and "closed" in reasons["louvre"].lower()  # closed on Tuesdays
    assert "versailles" in reasons and "13:30" in reasons["versailles"]  # 11:50-13:50 would end after the day ends
    # cafe still fits: 11:30 + 20 = 11:50, 75 min -> 13:05, and 20 min back to the hotel by 13:25
    assert [i.option_id for i in items] == ["orsay", "cafe"]


def test_locked_items_stay_and_others_chain_around_them():
    locked = ItineraryItem(id="L", option_id="cafe", day=TUE, start=datetime(2027, 6, 15, 12, 0), end=datetime(2027, 6, 15, 13, 0), locked=True, timing="user")
    items, unscheduled = chain_day(TUE, [ORSAY, VERSAILLES], brief(), every(20), lodging=HOTEL, locked=[locked])
    by = {i.option_id: i for i in items}
    assert hm(by["cafe"].start) == "12:00" and by["cafe"].locked
    assert hm(by["orsay"].start) == "09:30"
    assert by["versailles"].start >= datetime(2027, 6, 15, 13, 20)  # after the locked lunch + travel
    starts = sorted((i.start, i.end) for i in items)
    assert all(a[1] <= b[0] for a, b in zip(starts, starts[1:]))


# ------------------------------------------------------------ agent planning


def paris_trip(store, saved=("hotel", "orsay", "louvre", "cafe", "versailles")):
    trip = store.create(title="Paris")
    trip.brief = brief()
    trip.options = list(ALL)
    trip.saved = list(saved)
    store.save(trip)
    return trip


def test_agent_orders_days_code_chains_and_the_agent_repairs_its_issues(tmp_path):
    trip = paris_trip(TripStore(tmp_path))
    first = json.dumps({"days": {"2027-06-15": ["louvre", "cafe"], "2027-06-16": ["orsay", "versailles"]}})
    repaired = json.dumps({"days": {"2027-06-15": ["orsay", "cafe"], "2027-06-16": ["louvre", "versailles"]}})
    llm = FakeLLM([first, repaired])
    result = plan_itinerary(trip, llm=llm, travel=every(20))
    assert len(llm.calls) == 2
    prompt = json.dumps(llm.calls[0][0])
    for needed in ["manual wheelchair", "21:00", "09:30-18:00", "Hotel Lumiere"]:
        assert needed in prompt, needed  # the agent sees the criteria, research and lodging
    assert "travel" in prompt.lower() and "minutes" in prompt.lower()  # and the travel times between places
    repair = json.dumps(llm.calls[1][0])
    assert "Louvre" in repair and "closed" in repair.lower()  # the checker's issue was sent back
    days = {i.option_id: i.day for i in result.items}
    assert days["louvre"] == WED and days["orsay"] == TUE
    assert not [u for u in result.unscheduled if u.option_id == "louvre"]


def test_without_a_model_the_draft_is_still_chained_not_slotted(tmp_path):
    trip = paris_trip(TripStore(tmp_path))
    trip.brief = brief(day_start="08:10")
    result = plan_itinerary(trip, llm=None, travel=every(25))
    assert result.items
    firsts = {}
    for i in sorted(result.items, key=lambda i: i.start):
        firsts.setdefault(i.day, i)
    for day, first in firsts.items():
        option = BY_ID[first.option_id]
        if option.category == "food":
            continue  # meals follow lunch/dinner hours, labelled as such
        opening = min((r.split("-")[0] for r in (option.open_hours or {}).get(first.start.strftime("%a").lower(), [])), default="08:35")
        assert hm(first.start) == max("08:35", opening)  # 08:10 + 25 min from the hotel, or opening time
    issues = check_itinerary(result.items, BY_ID, trip.brief, travel=every(25))
    assert not [i for i in issues if i.kind in {"overlap", "closed", "outside_trip", "travel", "day_window"}]
    placed = {i.option_id for i in result.items} | {u.option_id for u in result.unscheduled}
    assert placed == {"orsay", "louvre", "cafe", "versailles"}  # every saved non-lodging option is placed or explained


# -------------------------------------------------------- constraint checks


def item(id, option_id, start, end, day=TUE):
    s, e = (datetime.combine(day, datetime.strptime(t, "%H:%M").time()) for t in (start, end))
    return ItineraryItem(id=id, option_id=option_id, day=day, start=s, end=e)


def kinds(issues):
    return sorted({i.kind for i in issues})


def test_day_window_and_daily_transit_limits():
    late = check_itinerary([item("1", "cafe", "20:30", "21:45")], BY_ID, brief())
    assert kinds(late) == ["day_window"]
    hop = [item("1", "orsay", "09:30", "11:30"), item("2", "versailles", "12:30", "14:30"), item("3", "cafe", "15:30", "16:30")]
    over = check_itinerary(hop, BY_ID, brief(max_transit_min_per_day=60), travel=every(45))
    assert "transit_limit" in kinds(over)
    assert "transit_limit" not in kinds(check_itinerary(hop, BY_ID, brief(max_transit_min_per_day=120), travel=every(45)))


def test_age_and_access_conflicts_are_flagged_when_scheduled():
    canyon = Option(id="canyon", city="Paris", category="activities", name="Canyoneering", age_restriction=Claim(value="Ages 12 and over", status="reported"))
    stairs = Option(id="tower", city="Paris", category="activities", name="Tower climb", accessibility=Claim(value="Stairs only, no elevator", status="confirmed"))
    options = {**BY_ID, "canyon": canyon, "tower": stairs}
    family = brief(travelers=[Traveler(age=40), Traveler(age=9)])
    assert "age" in kinds(check_itinerary([item("1", "canyon", "10:00", "12:00")], options, family))
    assert "access" in kinds(check_itinerary([item("1", "tower", "10:00", "12:00")], options, brief()))


# -------------------------------------------------------------------- budget


def test_budget_summary_in_usd_and_converted(tmp_path):
    trip = paris_trip(TripStore(tmp_path), saved=("hotel", "orsay", "cafe"))
    summary = budget_summary(trip)
    # hotel 100 x 4 nights x 2 travellers + orsay 17 x 2 + cafe 35 x 2
    assert summary["total_usd"] == pytest.approx(800 + 34 + 70)
    assert summary["budget_usd"] == pytest.approx(2000) and summary["status"] == "within"
    assert summary["status_label"] == "estimated"
    assert {line["option_id"] for line in summary["lines"]} == {"hotel", "orsay", "cafe"}
    trip.saved.append("versailles")
    trip.options = [o.model_copy(update={"price_usd": None}) if o.id == "versailles" else o for o in trip.options]
    assert "versailles" in budget_summary(trip)["unknown"]

    def fx_handler(request):
        assert request.url.host == "api.frankfurter.app"
        return httpx.Response(200, json={"amount": 1.0, "base": "GBP", "date": "2027-06-01", "rates": {"USD": 1.25}})

    box = Toolbox(tavily_api_key=None, http=httpx.Client(transport=httpx.MockTransport(fx_handler)), cache=Cache(None))
    trip.brief = brief(budget=Budget(amount=600, currency="GBP", scope="total"))
    gbp = budget_summary(trip, toolbox=box)
    assert gbp["budget_usd"] == pytest.approx(750) and gbp["status"] == "over"
    assert "frankfurter" in gbp["fx_source"].lower() or "ecb" in gbp["fx_source"].lower()


# ----------------------------------------------------------------------- API


def test_itinerary_editing_api(tmp_path):
    store = TripStore(tmp_path)
    trip = paris_trip(store)
    client = TestClient(create_app(Deps(store=store, llm=FakeLLM(lambda m, t: "no idea"), events=EventBus())))
    base = f"/api/trips/{trip.id}"

    draft = client.post(f"{base}/itinerary/draft").json()
    assert set(draft) >= {"items", "issues", "unscheduled", "budget"}
    assert all(i["timing"] in {"researched", "estimated", "placeholder", "user"} for i in draft["items"])
    first = draft["items"][0]

    # move + resize: what the user sets stays and is labelled as theirs
    moved = dict(first, start=first["start"][:11] + "16:00:00", end=first["start"][:11] + "17:30:00", locked=True)
    put = client.put(f"{base}/itinerary", json={"items": [moved] + draft["items"][1:]}).json()
    mine = next(i for i in put["items"] if i["id"] == first["id"])
    assert mine["start"].endswith("16:00:00") and mine["end"].endswith("17:30:00") and mine["timing"] == "user"

    # re-plan that day: the locked item stays put
    replanned = client.post(f"{base}/itinerary/replan", json={"day": first["day"]}).json()
    assert next(i for i in replanned["items"] if i["id"] == first["id"])["start"].endswith("16:00:00")

    # swap an item for another saved option
    target = next(i for i in replanned["items"] if i["option_id"] != first["option_id"])
    other = "versailles" if target["option_id"] != "versailles" else "cafe"  # no opening-hours limits: always fits
    swapped = client.post(f"{base}/itinerary/swap", json={"item_id": target["id"], "option_id": other}).json()
    assert next(i for i in swapped["items"] if i["id"] == target["id"])["option_id"] == other

    # remove: the option goes to the unscheduled list, with the reason
    gone = swapped["items"][-1]
    removed = client.delete(f"{base}/itinerary/items/{gone['id']}").json()
    assert all(i["id"] != gone["id"] for i in removed["items"])
    assert any(u["option_id"] == gone["option_id"] and "removed" in u["reason"].lower() for u in removed["unscheduled"])

    # add it back onto a day: chained after that day's last item
    added = client.post(f"{base}/itinerary/add", json={"option_id": gone["option_id"], "day": "2027-06-18"}).json()  # a Friday: all open
    assert any(i["option_id"] == gone["option_id"] and i["day"] == "2027-06-18" for i in added["items"])
    assert all(u["option_id"] != gone["option_id"] for u in added["unscheduled"])

    stored = store.get(trip.id)
    assert {u.option_id for u in stored.unscheduled} == {u["option_id"] for u in added["unscheduled"]}

    budget = client.get(f"{base}/budget").json()
    assert budget["status"] in {"within", "over", "unknown"} and "total_usd" in budget
