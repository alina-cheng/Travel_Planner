"""Itinerary draft: from the trip's saved options, build scheduled items (LLM first, greedy fallback)."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import date, datetime, time, timedelta
from typing import Any

from .checker import WEEKDAYS, Travel, _hours_for, _parse_range, within_open_hours
from .models import ItineraryItem, Option, Trip, TripBrief
from .scoring import score_options

log = logging.getLogger(__name__)

DEFAULT_MINUTES = {"activities": 120, "food": 75, "transport": 180}
ACTIVITY_SLOTS = ["09:30", "14:00"]
FOOD_SLOTS = ["12:30", "19:00"]
TRANSPORT_START = "08:00"

SYSTEM_PROMPT = (
    "You schedule a travel itinerary. Use only the option ids given. Each option may be used at most once. "
    "Respect opening hours and the trip days. Reply with JSON only, no prose."
)


def _trip_days(brief: TripBrief) -> list[date]:
    if brief.start_date is None or brief.end_date is None or brief.end_date < brief.start_date:
        return []
    count = (brief.end_date - brief.start_date).days + 1
    return [brief.start_date + timedelta(days=i) for i in range(count)]


def _saved_options(trip: Trip) -> list[Option]:
    hidden = set(trip.hidden)
    by_id = {o.id: o for o in trip.options if o.category != "lodging" and o.id not in hidden}
    seen: set[str] = set()
    out: list[Option] = []
    for sid in trip.saved:
        if sid in by_id and sid not in seen:
            out.append(by_id[sid])
            seen.add(sid)
    return out


def _duration(option: Option) -> int:
    if option.est_duration_min and option.est_duration_min > 0:
        return int(option.est_duration_min)
    return DEFAULT_MINUTES.get(option.category, 60)


def _city_key(text: str) -> str:
    return text.strip().lower()


def make_travel(toolbox: Any) -> Travel | None:
    """Build a travel(a, b) -> minutes function from the toolbox's travel_time, or None without a toolbox."""
    if toolbox is None:
        return None

    def travel(a: Option, b: Option) -> int | None:
        if a.lat is None or a.lng is None or b.lat is None or b.lng is None:
            return None
        res = toolbox.travel_time(a.lat, a.lng, b.lat, b.lng)
        if not isinstance(res, dict):
            return None
        minutes = res.get("minutes")
        return int(minutes) if isinstance(minutes, (int, float)) else None

    return travel


def _attach_travel(items: list[ItineraryItem], by_id: dict[str, Option], travel: Travel | None) -> list[ItineraryItem]:
    out: list[ItineraryItem] = []
    prev: ItineraryItem | None = None
    for item in items:
        minutes = None
        if travel is not None and prev is not None and prev.day == item.day:
            a, b = by_id.get(prev.option_id), by_id.get(item.option_id)
            if a is not None and b is not None:
                minutes = travel(a, b)
        out.append(item.model_copy(update={"travel_from_prev_min": minutes}))
        prev = item
    return out


def _parse_json(text: Any) -> Any:
    if not isinstance(text, str):
        return None
    body = text.strip()
    if body.startswith("```"):
        body = body.strip("`").strip()
        if body.lower().startswith("json"):
            body = body[4:].strip()
    try:
        return json.loads(body)
    except ValueError:
        pass
    start, end = body.find("{"), body.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(body[start:end + 1])
        except ValueError:
            return None
    return None


def _llm_items(
    brief: TripBrief, saved: list[Option], days: list[date], llm: Any, travel: Travel | None = None
) -> list[ItineraryItem]:
    by_id = {o.id: o for o in saved}
    day_set = set(days)
    payload = {
        "trip_days": [d.isoformat() for d in days],
        "stops": [{"city": s.city, "country": s.country, "nights": s.nights} for s in brief.stops],
        "options": [
            {
                "id": o.id,
                "name": o.name,
                "city": o.city,
                "category": o.category,
                "open_hours": o.open_hours,
                "duration_min": _duration(o),
            }
            for o in saved
        ],
    }
    prompt = (
        json.dumps(payload)
        + "\n\nChoose which day each option goes on and in what order; code sets the clock times. "
        + 'Reply with JSON: {"days": {"YYYY-MM-DD": ["option_id", "option_id"]}}'
    )
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": prompt}]
    try:
        reply = llm.complete(messages)
    except Exception:
        log.exception("itinerary LLM call failed; using the greedy draft")
        return []
    content = reply.get("content") if isinstance(reply, dict) else None
    data = _parse_json(content)
    raw = data.get("days") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return []
    return _chain(raw, by_id, day_set, travel)


def _chain(raw: dict, by_id: dict[str, Option], day_set: set[date], travel: Travel | None) -> list[ItineraryItem]:
    """Turn the agent's day -> ordered option ids into timed items: each starts after the previous plus travel."""
    items: list[ItineraryItem] = []
    used: set[str] = set()
    for day_text in sorted(raw):
        try:
            day = date.fromisoformat(str(day_text))
        except ValueError:
            continue
        ids = raw[day_text]
        if day not in day_set or not isinstance(ids, list):
            continue
        cursor = datetime.combine(day, time(9, 0))
        previous: Option | None = None
        for oid in ids:
            option = by_id.get(str(oid))
            if option is None or option.id in used:
                continue
            minutes = _duration(option)
            gap = travel(previous, option) if (travel is not None and previous is not None) else None
            start = cursor + timedelta(minutes=gap or 0)
            if option.open_hours is not None:
                slot = _next_open_start(option, start, minutes)
                if slot is None:
                    continue
                start = slot
            end = start + timedelta(minutes=minutes)
            if end.date() != day:
                continue
            used.add(option.id)
            items.append(ItineraryItem(id=uuid.uuid4().hex[:10], option_id=option.id, day=day, start=start, end=end))
            cursor, previous = end, option
    return sorted(items, key=lambda i: (i.start, i.end))


def _next_open_start(option: Option, start: datetime, minutes: int) -> datetime | None:
    """The earliest start at or after ``start`` that fits inside an opening range that day, else None."""
    base = datetime.combine(start.date(), time(0, 0))
    for text in _hours_for(option, WEEKDAYS[start.weekday()]):
        parsed = _parse_range(text)
        if parsed is None:
            continue
        opens, closes = parsed
        begin = max(start, base + timedelta(minutes=opens))
        if begin + timedelta(minutes=minutes) <= base + timedelta(minutes=closes):
            return begin
    return None


def _groups(brief: TripBrief, days: list[date]) -> list[tuple[str | None, list[date], bool]]:
    """Per stop: (city key, its days, whether transport is fixed at 08:00). Last: unmatched cities, all days."""
    groups: list[tuple[str | None, list[date], bool]] = []
    n = len(brief.stops)
    nights = [s.nights for s in brief.stops]
    if n and all(x is not None for x in nights):
        offset = 0
        for i, stop in enumerate(brief.stops):
            span = max(0, nights[i] or 0)
            chunk = days[offset:] if i == n - 1 else days[offset:offset + span]
            offset += span
            groups.append((_city_key(stop.city), chunk, i > 0))
    else:
        for i, stop in enumerate(brief.stops):
            chunk = days[i * len(days) // n:(i + 1) * len(days) // n] if n else []
            groups.append((_city_key(stop.city), chunk, i > 0))
    groups.append((None, list(days), False))
    return groups


def _greedy(trip: Trip, saved: list[Option], days: list[date], travel: Travel | None) -> list[ItineraryItem]:
    brief = trip.brief
    scored = {o.id: o for o in score_options(trip.options, brief)}

    def fit(option: Option) -> float:
        s = scored.get(option.id)
        return s.fit_score if s is not None and s.fit_score is not None else 0.0

    groups = _groups(brief, days)
    assigned: list[list[Option]] = [[] for _ in groups]
    for option in saved:
        key = _city_key(option.city)
        index = next((g for g, (k, _d, _f) in enumerate(groups) if k == key), len(groups) - 1)
        assigned[index].append(option)

    day_set = set(days)
    placed: list[tuple[Option, datetime, datetime]] = []

    def fits(option: Option, start: datetime, end: datetime) -> bool:
        if start.date() not in day_set or end.date() != start.date():
            return False
        if not within_open_hours(option, start, end):
            return False
        return not any(start < e and s < end for _o, s, e in placed)

    def try_slots(option: Option, day: date, slots: list[str], minutes: int) -> bool:
        for hhmm in slots:
            start = datetime.combine(day, time.fromisoformat(hhmm))
            end = start + timedelta(minutes=minutes)
            if fits(option, start, end):
                placed.append((option, start, end))
                return True
        return False

    for g, (_key, gdays, fixed_transport) in enumerate(groups):
        if not gdays:
            continue
        mine = assigned[g]
        acts = sorted((o for o in mine if o.category == "activities"), key=lambda o: -fit(o))
        foods = [o for o in mine if o.category == "food"]
        transports = [o for o in mine if o.category == "transport"]
        if fixed_transport:
            # Transport after the first stop is fixed at 08:00 on the stop's first day.
            # If that slot is closed or taken, the option is omitted (never moved to activity slots).
            for t in transports:
                try_slots(t, gdays[0], [TRANSPORT_START], _duration(t))
            pending = acts
        else:
            pending = acts + transports
        for day in gdays:
            pending = [o for o in pending if not try_slots(o, day, ACTIVITY_SLOTS, _duration(o))]
            foods = [o for o in foods if not try_slots(o, day, FOOD_SLOTS, _duration(o))]

    items = [
        ItineraryItem(id=uuid.uuid4().hex[:10], option_id=opt.id, day=start.date(), start=start, end=end)
        for opt, start, end in sorted(placed, key=lambda p: (p[1], p[2]))
    ]
    return _attach_travel(items, {o.id: o for o in saved}, travel)


def draft_itinerary(trip: Trip, llm: Any = None, travel: Travel | None = None) -> list[ItineraryItem]:
    """Draft a schedule from the saved options (lodging excluded). Uses the LLM when given, else greedy."""
    days = _trip_days(trip.brief)
    if not days:
        return []
    saved = _saved_options(trip)
    if not saved:
        return []
    if llm is not None:
        items = _llm_items(trip.brief, saved, days, llm, travel)
        if items:
            return _attach_travel(items, {o.id: o for o in saved}, travel)
    return _greedy(trip, saved, days, travel)


