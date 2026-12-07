"""Regression: subsequent-stop transport is fixed at 08:00 on the stop's first day, or omitted."""

from datetime import date

from backend.app.checker import check_itinerary
from backend.app.itinerary import draft_itinerary
from backend.app.models import Budget, Option, Stop, Traveler, TripBrief
from backend.app.store import TripStore


def _brief():
    # Paris nights 2 (14-15 June), Lyon the rest (16-17 June). 2027-06-16 is a Wednesday.
    return TripBrief(
        travelers=[Traveler(age=30)],
        stops=[Stop(city="Paris", country="France", nights=2), Stop(city="Lyon", country="France", nights=2)],
        start_date=date(2027, 6, 14),
        end_date=date(2027, 6, 17),
        budget=Budget(amount=2000, currency="USD", scope="total"),
    )


def _opt(id, **kw):
    data = dict(id=id, city="Paris", category="activities", name=id.title())
    data.update(kw)
    return Option(**data)


def _trip(store, options, saved):
    trip = store.create(title="Test")
    trip.brief = _brief()
    trip.options = options
    trip.saved = saved
    store.save(trip)
    return trip


LYON_TRAIN_CLOSED_AT_8 = _opt(
    "train_closed", city="Lyon", category="transport", name="Train closed",
    open_hours={"wed": ["09:00-18:00"]},
)
LYON_TRAIN_A = _opt("train_a", city="Lyon", category="transport", name="Train A")
LYON_TRAIN_B = _opt("train_b", city="Lyon", category="transport", name="Train B")
LYON_MUSEUM = _opt("museum", city="Lyon", category="activities", name="Museum")
PARIS_MUSEUM = _opt("louvre", city="Paris", category="activities", name="Louvre")


def _transport_items(items):
    return [i for i in items if i.option_id.startswith("train_")]


def test_unavailable_0800_transport_is_omitted_not_moved_to_activity_slots(tmp_path):
    trip = _trip(TripStore(tmp_path), [PARIS_MUSEUM, LYON_TRAIN_CLOSED_AT_8, LYON_MUSEUM], ["louvre", "train_closed", "museum"])
    items = draft_itinerary(trip, llm=None, travel=None)
    assert _transport_items(items) == []
    # the Lyon activity is still scheduled, and nothing is closed or outside the trip
    assert any(i.option_id == "museum" for i in items)
    issues = check_itinerary(items, {o.id: o for o in trip.options}, trip.brief)
    assert [i for i in issues if i.kind in {"overlap", "closed", "outside_trip"}] == []


def test_competing_transport_keeps_fixed_time_and_day(tmp_path):
    trip = _trip(TripStore(tmp_path), [PARIS_MUSEUM, LYON_TRAIN_A, LYON_TRAIN_B, LYON_MUSEUM], ["louvre", "train_a", "train_b", "museum"])
    items = draft_itinerary(trip, llm=None, travel=None)
    transports = _transport_items(items)
    # only one of the two competing transports fits at 08:00 on the first Lyon day (16 June)
    assert len(transports) == 1
    assert transports[0].day == date(2027, 6, 16)
    assert transports[0].start.strftime("%H:%M") == "08:00"
    issues = check_itinerary(items, {o.id: o for o in trip.options}, trip.brief)
    assert [i for i in issues if i.kind in {"overlap", "closed", "outside_trip"}] == []
