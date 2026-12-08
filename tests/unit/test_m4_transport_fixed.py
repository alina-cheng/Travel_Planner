"""Transport to a later stop goes on the stop's first day, chained like everything else (M4c: no fixed 08:00 slot).

Updated for M4c: M4 fixed it at 08:00 or dropped it; now it starts at the day start (or its opening time or
researched departure) and is never silently omitted."""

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


LYON_TRAIN_LATE = _opt(
    "train_late", city="Lyon", category="transport", name="Train late",
    open_hours={"wed": ["10:00-18:00"]},
)
LYON_TRAIN_A = _opt("train_a", city="Lyon", category="transport", name="Train A")
LYON_TRAIN_B = _opt("train_b", city="Lyon", category="transport", name="Train B")
LYON_MUSEUM = _opt("museum", city="Lyon", category="activities", name="Museum")
PARIS_MUSEUM = _opt("louvre", city="Paris", category="activities", name="Louvre")


def _transport_items(items):
    return [i for i in items if i.option_id.startswith("train_")]


def test_transport_that_opens_late_starts_at_its_opening_time(tmp_path):
    trip = _trip(TripStore(tmp_path), [PARIS_MUSEUM, LYON_TRAIN_LATE, LYON_MUSEUM], ["louvre", "train_late", "museum"])
    items = draft_itinerary(trip, llm=None, travel=None)
    transports = _transport_items(items)
    assert [(i.day, i.start.strftime("%H:%M")) for i in transports] == [(date(2027, 6, 16), "10:00")]  # opens at 10:00 on Wednesday
    assert any(i.option_id == "museum" for i in items)  # the Lyon activity is still scheduled
    issues = check_itinerary(items, {o.id: o for o in trip.options}, trip.brief)
    assert [i for i in issues if i.kind in {"overlap", "closed", "outside_trip"}] == []


def test_competing_transport_is_chained_back_to_back_on_the_first_day(tmp_path):
    trip = _trip(TripStore(tmp_path), [PARIS_MUSEUM, LYON_TRAIN_A, LYON_TRAIN_B, LYON_MUSEUM], ["louvre", "train_a", "train_b", "museum"])
    items = draft_itinerary(trip, llm=None, travel=None)
    transports = sorted(_transport_items(items), key=lambda i: i.start)
    assert [t.option_id for t in transports] == ["train_a", "train_b"]
    assert all(t.day == date(2027, 6, 16) for t in transports)
    assert transports[0].start.strftime("%H:%M") == "09:00"  # the day start, a labelled placeholder: no day window given
    assert transports[0].timing == "placeholder" and transports[0].end <= transports[1].start
    issues = check_itinerary(items, {o.id: o for o in trip.options}, trip.brief)
    assert [i for i in issues if i.kind in {"overlap", "closed", "outside_trip"}] == []
