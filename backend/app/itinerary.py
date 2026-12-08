"""Itinerary: the agent orders each day, code chains every time.

There are no fixed time slots. For each option the start is the previous end plus travel time, moved later
to the opening time or the next researched departure; the length is the researched duration. Whatever is
assumed is labelled (``timing`` and ``timing_notes``) and whatever does not fit is returned as unscheduled
with its reason.
"""

from __future__ import annotations

import json
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from .checker import WEEKDAYS, Travel, _haversine_minutes, _hours_for, _parse_range, check_itinerary, within_open_hours
from .geo import haversine_km
from .models import CheckIssue, ItineraryItem, Option, Trip, TripBrief, Unscheduled
from .scoring import score_options

log = logging.getLogger(__name__)

DEFAULT_MINUTES = {"activities": 120, "food": 75, "transport": 120}
DEFAULT_DAY_START = "09:00"
DEFAULT_DAY_END = "21:00"
LUNCH_FROM = "11:30"
DINNER_FROM = "18:00"
WALKING_MAX_KM = 1.2
TRAVEL_TABLE_WORKERS = 4
MAX_MEALS_PER_DAY = 2

SYSTEM_PROMPT = (
    "You plan the days of a travel itinerary. Use only the option ids given, each at most once. Choose which day "
    "each option goes on and in what order; you never choose clock times, code chains them from opening hours, "
    "departures, durations and travel times. Keep each day realistic for the party (ages, mobility, pace, the "
    "day window and the transit limit), put each option in the city where the traveller is that day, never on a "
    "day it is closed, and keep places close together on the same day. Reply with JSON only, no prose."
)


@dataclass
class DraftResult:
    items: list[ItineraryItem] = field(default_factory=list)
    unscheduled: list[Unscheduled] = field(default_factory=list)
    issues: list[CheckIssue] = field(default_factory=list)


# ------------------------------------------------------------------ small helpers


def _hhmm(text: str | None) -> int | None:
    """Minutes after midnight for "HH:MM", or None."""
    try:
        h, m = (text or "").strip().split(":")
        hour, minute = int(h), int(m)
    except ValueError:
        return None
    return hour * 60 + minute if 0 <= hour < 24 and 0 <= minute < 60 else None


def _at(day: date, minutes: int) -> datetime:
    return datetime.combine(day, time(0, 0)) + timedelta(minutes=minutes)


def _hm(dt: datetime) -> str:
    return dt.strftime("%H:%M")


def _city_key(text: str) -> str:
    return (text or "").strip().lower()


def _travel_minutes(travel: Travel | None, a: Option | None, b: Option | None) -> int:
    """Minutes from a to b: the given function, else straight-line; 0 when either place is unknown."""
    if a is None or b is None or a.id == b.id:
        return 0
    minutes = None
    if travel is not None:
        try:
            minutes = travel(a, b)
        except Exception:
            log.exception("travel time lookup failed")
    if minutes is None:
        minutes = _haversine_minutes(a, b)
    return max(0, int(minutes)) if minutes is not None else 0


def default_travel(a: Option, b: Option) -> int | None:
    """Straight-line distance x 1.3 at 30 km/h; None when a place has no coordinates."""
    return _haversine_minutes(a, b)


def make_travel(toolbox: Any) -> Travel | None:
    """A travel(a, b) -> minutes function from the toolbox (walking up to 1.2 km, else OSRM driving), or None."""
    if toolbox is None:
        return None

    def travel(a: Option, b: Option) -> int | None:
        if a.lat is None or a.lng is None or b.lat is None or b.lng is None:
            return None
        mode = "walking" if haversine_km(a.lat, a.lng, b.lat, b.lng) <= WALKING_MAX_KM else "driving"
        res = toolbox.travel_time(a.lat, a.lng, b.lat, b.lng, mode)
        if not isinstance(res, dict):
            return None
        minutes = res.get("minutes")
        return int(minutes) if isinstance(minutes, (int, float)) else None

    return travel


def trip_days(brief: TripBrief) -> list[date]:
    if brief.start_date is None or brief.end_date is None or brief.end_date < brief.start_date:
        return []
    count = (brief.end_date - brief.start_date).days + 1
    return [brief.start_date + timedelta(days=i) for i in range(count)]


def saved_options(trip: Trip) -> list[Option]:
    """Saved, not hidden, non-lodging options in the order they were saved."""
    hidden = set(trip.hidden)
    by_id = {o.id: o for o in trip.options if o.category != "lodging" and o.id not in hidden}
    seen: set[str] = set()
    out: list[Option] = []
    for sid in trip.saved:
        if sid in by_id and sid not in seen:
            out.append(by_id[sid])
            seen.add(sid)
    return out


def lodging_by_city(trip: Trip) -> dict[str, Option]:
    """The first saved lodging in each city, keyed by lower-cased city."""
    by_id = {o.id: o for o in trip.options}
    out: dict[str, Option] = {}
    for sid in trip.saved:
        option = by_id.get(sid)
        if option is not None and option.category == "lodging" and sid not in trip.hidden:
            out.setdefault(_city_key(option.city), option)
    return out


def _groups(brief: TripBrief, days: list[date]) -> list[tuple[str | None, list[date]]]:
    """Per stop: (city key, its days). Last: cities that match no stop, with every day. The last stop runs to the end."""
    groups: list[tuple[str | None, list[date]]] = []
    n = len(brief.stops)
    nights = [s.nights for s in brief.stops]
    if n and all(x is not None for x in nights):
        offset = 0
        for i, stop in enumerate(brief.stops):
            span = max(0, nights[i] or 0)
            chunk = days[offset:] if i == n - 1 else days[offset:offset + span]
            offset += span
            groups.append((_city_key(stop.city), chunk))
    else:
        for i, stop in enumerate(brief.stops):
            chunk = days[i * len(days) // n:(i + 1) * len(days) // n] if n else []
            groups.append((_city_key(stop.city), chunk))
    groups.append((None, list(days)))
    return groups


def lodging_for_day(trip: Trip, day: date) -> Option | None:
    """The saved lodging of the stop the traveller is at on ``day``."""
    lodging = lodging_by_city(trip)
    for key, chunk in _groups(trip.brief, trip_days(trip.brief))[:-1]:
        if day in chunk:
            return lodging.get(key or "")
    return None


# ------------------------------------------------------------------ the chainer


def _duration(option: Option) -> tuple[int, bool]:
    """(minutes, is_placeholder)."""
    if option.est_duration_min and option.est_duration_min > 0:
        return int(option.est_duration_min), False
    return DEFAULT_MINUTES.get(option.category, 60), True


def _next_open_start(option: Option, start: datetime, minutes: int) -> datetime | None:
    """The earliest start at or after ``start`` that fits inside an opening range that day, else None."""
    base = datetime.combine(start.date(), time(0, 0))
    ranges = [r for r in (_parse_range(t) for t in _hours_for(option, WEEKDAYS[start.weekday()])) if r is not None]
    for opens, closes in sorted(ranges):
        begin = max(start, base + timedelta(minutes=opens))
        if begin + timedelta(minutes=minutes) <= base + timedelta(minutes=closes):
            return begin
    return None


def _closed_reason(option: Option, start: datetime) -> str:
    weekday = WEEKDAYS[start.weekday()]
    ranges = _hours_for(option, weekday)
    if not ranges:
        return f"Closed on {start.strftime('%A')}s"
    return f"Closed at that time (open {', '.join(ranges)} on {start.strftime('%A')}s)"


def _backed(claim) -> bool:
    return claim.status in ("confirmed", "reported")


class _DayChain:
    """Chains one day's options, in the given order, around locked items."""

    def __init__(self, day, brief, travel, lodging, locked, known, cursor, prev, force):
        self.day = day
        self.brief = brief
        self.travel = travel
        self.lodging = lodging
        self.force = force
        self.known: dict[str, Option] = dict(known or {})
        if lodging is not None:
            self.known.setdefault(lodging.id, lodging)
        self.locked = sorted(locked, key=lambda i: (i.start, i.end))
        start_min, end_min = _hhmm(brief.day_start), _hhmm(brief.day_end)
        self.start_given, self.end_given = start_min is not None, end_min is not None
        self.day_start = _at(day, start_min if start_min is not None else _hhmm(DEFAULT_DAY_START))
        self.day_end = _at(day, end_min if end_min is not None else _hhmm(DEFAULT_DAY_END))
        self.day_end_text = _hm(self.day_end)
        self.partial = cursor is not None  # a chain that continues a day does not know the day's first or last item
        self.cursor = cursor if cursor is not None else self.day_start
        self.prev = prev if cursor is not None else lodging
        self.placed: list[ItineraryItem] = []
        self.unscheduled: list[Unscheduled] = []

    # -- travel to and from locked items (their option may be unknown: then the previous leg stands in)

    def _locked_option(self, item: ItineraryItem) -> Option | None:
        return self.known.get(item.option_id)

    def _gap_after(self, locked: ItineraryItem, option: Option) -> int:
        known = self._locked_option(locked)
        if known is not None:
            return _travel_minutes(self.travel, known, option)
        return _travel_minutes(self.travel, self.prev, option)

    def _gap_before(self, option: Option, locked: ItineraryItem) -> int:
        known = self._locked_option(locked)
        return _travel_minutes(self.travel, option, known) if known is not None else 0

    def _clash(self, option: Option, start: datetime, end: datetime) -> ItineraryItem | None:
        for item in self.locked:
            before_ok = end + timedelta(minutes=self._gap_before(option, item)) <= item.start
            after_ok = start >= item.end + timedelta(minutes=self._gap_after(item, option))
            if not before_ok and not after_ok:
                return item
        return None

    def _meals_before(self, moment: datetime) -> int:
        """Meals already in the day before ``moment``: placed ones, and locked ones that start earlier."""
        count = sum(1 for i in self.placed if self.known[i.option_id].category == "food")
        for item in self.locked:
            known = self._locked_option(item)
            if known is not None and known.category == "food" and item.start < moment:
                count += 1
        return count

    # -- one option

    def _start_for(self, option: Option, earliest: datetime, minutes: int) -> tuple[datetime | None, str | None]:
        start = earliest
        if option.category == "food" and not option.open_hours:
            floor = LUNCH_FROM if self._meals_before(start) == 0 else DINNER_FROM
            start = max(start, _at(self.day, _hhmm(floor)))
        if option.open_hours is not None:
            opened = _next_open_start(option, start, minutes)
            if opened is None:
                return None, _closed_reason(option, start)
            start = opened
        if option.category == "transport" and option.departures:
            times = sorted(t for t in (_hhmm(d) for d in option.departures) if t is not None)
            nxt = next((t for t in times if _at(self.day, t) >= start), None)
            if nxt is None:
                return None, f"No departure after {_hm(start)}"
            start = _at(self.day, nxt)
            if option.open_hours is not None and not within_open_hours(option, start, start + timedelta(minutes=minutes)):
                return None, _closed_reason(option, start)
        return start, None

    def place(self, option: Option) -> None:
        self.known[option.id] = option
        minutes, placeholder = _duration(option)
        length = timedelta(minutes=minutes)
        earliest = self.cursor + timedelta(minutes=_travel_minutes(self.travel, self.prev, option))
        jumped: ItineraryItem | None = None
        start: datetime | None = None
        reason: str | None = None
        clash: ItineraryItem | None = None
        for _ in range(len(self.locked) + 2):
            start, reason = self._start_for(option, earliest, minutes)
            if start is None:
                break
            clash = self._clash(option, start, start + length)
            if clash is None:
                break
            jumped = clash
            earliest = max(earliest, clash.end + timedelta(minutes=self._gap_after(clash, option)))
        if start is not None and clash is not None:
            start, reason = None, f"Overlaps {self._name(clash)}; no later gap fits"
        if start is not None:
            back = timedelta(minutes=_travel_minutes(self.travel, option, self.lodging))
            if start + length + back > self.day_end or (start + length).date() != self.day:
                reason = (
                    f"Overlaps {self._name(jumped)}; no later gap fits"
                    if jumped is not None
                    else f"Does not fit before {self.day_end_text}"
                )
                start = None
        if start is None:
            if not self.force:
                self.unscheduled.append(Unscheduled(option_id=option.id, reason=reason or "Does not fit"))
                return
            start = earliest  # forced: put it at the end of the day anyway; the checker reports what breaks
        self._add(option, start, start + length, minutes, placeholder)

    def _name(self, locked: ItineraryItem | None) -> str:
        known = self._locked_option(locked) if locked is not None else None
        return known.name if known is not None else "a locked item"

    def _add(self, option: Option, start: datetime, end: datetime, minutes: int, placeholder: bool) -> None:
        notes: list[str] = []
        if placeholder:
            notes.append(f"Duration not found in research; assumed {minutes} minutes")
        if option.category == "transport" and not option.departures:
            placeholder = True
            notes.append("Departure time not found; check the timetable")
        meal_rule = option.category == "food" and not option.open_hours
        if meal_rule:
            notes.append("Meal time follows typical lunch/dinner hours")
        timing = "placeholder"
        if not placeholder:
            hours_ok = not (option.hours.value or "").strip() or _backed(option.hours)
            if _backed(option.duration) and hours_ok and not meal_rule:
                timing = "researched"
            else:
                timing = "estimated"
                if not _backed(option.duration):
                    basis = (option.duration.basis or "").strip()
                    notes.append(f"Duration: {basis}" if basis else "Duration is not backed by a source")
                if not hours_ok:
                    notes.append("Opening hours are not confirmed by a source")
        self.placed.append(ItineraryItem(
            id=uuid.uuid4().hex[:10], option_id=option.id, day=self.day, start=start, end=end,
            timing=timing, timing_notes=notes,
        ))
        self.cursor, self.prev = end, option

    # -- result

    def finish(self) -> tuple[list[ItineraryItem], list[Unscheduled]]:
        ordered = sorted(self.placed, key=lambda i: (i.start, i.end))
        if ordered and not self.partial:
            first, last = ordered[0], ordered[-1]
            if not self.start_given:
                self._mark(first, f"Day start time not given; assumed {DEFAULT_DAY_START} \u2014 set it in the brief")
            if not self.end_given:
                self._mark(last, f"Day end time not given; assumed {DEFAULT_DAY_END} \u2014 set it in the brief")
        everything = sorted([*self.placed, *self.locked], key=lambda i: (i.start, i.end))
        out: list[ItineraryItem] = []
        for index, item in enumerate(everything):
            option = self.known.get(item.option_id)
            before = self.lodging if index == 0 else self.known.get(everything[index - 1].option_id)
            if option is not None and (index == 0 or before is not None):
                minutes: int | None = _travel_minutes(self.travel, before, option)
            else:
                minutes = item.travel_from_prev_min if item.travel_from_prev_min is not None else 0
            out.append(item.model_copy(update={"travel_from_prev_min": minutes}))
        return out, self.unscheduled

    def _mark(self, item: ItineraryItem, note: str) -> None:
        item.timing = "placeholder"
        item.timing_notes = [*item.timing_notes, note]


def chain_day(
    day: date,
    options: list[Option],
    brief: TripBrief,
    travel: Travel | None,
    lodging: Option | None = None,
    locked: Any = (),
    *,
    known: dict[str, Option] | None = None,
    start_after: tuple[datetime, Option | None] | None = None,
    force: bool = False,
) -> tuple[list[ItineraryItem], list[Unscheduled]]:
    """Chain one day's options, in the given order, into timed items; return (items, unscheduled).

    ``locked`` items keep their times and the others are placed around them. ``known`` maps option ids so
    locked items' travel can be computed; ``start_after`` = (time, place) starts the chain there instead of
    at the day start; ``force`` places every option even when it breaks a rule (the checker then reports it).
    """
    cursor, prev = start_after if start_after is not None else (None, None)
    chain = _DayChain(day, brief, travel, lodging, list(locked), known, cursor, prev, force)
    for option in options:
        chain.place(option)
    return chain.finish()


# ------------------------------------------------------------------ planning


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


def _parse_plan(content: Any, by_id: dict[str, Option], day_set: set[date]) -> dict[date, list[str]] | None:
    """The agent's {day: [option ids]}, with unknown ids/days and repeats dropped; None when unusable."""
    data = _parse_json(content)
    raw = data.get("days") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return None
    plan: dict[date, list[str]] = {}
    used: set[str] = set()
    for day_text in sorted(raw, key=str):
        try:
            day = date.fromisoformat(str(day_text))
        except ValueError:
            continue
        ids = raw[day_text]
        if day not in day_set or not isinstance(ids, list):
            continue
        for oid in ids:
            oid = str(oid)
            if oid in by_id and oid not in used:
                used.add(oid)
                plan.setdefault(day, []).append(oid)
    return plan or None


def _all_options(trip: Trip) -> dict[str, Option]:
    return {o.id: o for o in trip.options}


def _finish(trip: Trip, saved: list[Option], items: list[ItineraryItem], unscheduled: list[Unscheduled], travel: Travel | None) -> DraftResult:
    """Explain every saved option that is neither placed nor already unscheduled, then run the checker."""
    items = sorted(items, key=lambda i: (i.start, i.end))
    seen = {i.option_id for i in items} | {u.option_id for u in unscheduled}
    extra = [Unscheduled(option_id=o.id, reason="Not placed by the planner") for o in saved if o.id not in seen]
    issues = check_itinerary(items, _all_options(trip), trip.brief, travel, lodging=lodging_by_city(trip))
    return DraftResult(items=items, unscheduled=[*unscheduled, *extra], issues=issues)


def _build_from_plan(trip: Trip, saved: list[Option], plan: dict[date, list[str]], travel: Travel | None) -> DraftResult:
    by_id = {o.id: o for o in saved}
    known = _all_options(trip)
    items: list[ItineraryItem] = []
    unscheduled: list[Unscheduled] = []
    for day in sorted(plan):
        chained, left = chain_day(
            day, [by_id[i] for i in plan[day]], trip.brief, travel, lodging_for_day(trip, day), known=known
        )
        items.extend(chained)
        unscheduled.extend(left)
    return _finish(trip, saved, items, unscheduled, travel)


def _travel_table(options: list[Option], lodging: list[Option], travel: Travel | None) -> dict[str, dict[str, int]]:
    """Minutes between every pair of places in the same city (both directions use one lookup)."""
    places = [*lodging, *options]
    pairs = [
        (a, b)
        for i, a in enumerate(places)
        for b in places[i + 1:]
        if _city_key(a.city) == _city_key(b.city)
    ]
    with ThreadPoolExecutor(max_workers=TRAVEL_TABLE_WORKERS) as pool:
        minutes = list(pool.map(lambda p: _travel_minutes(travel, p[0], p[1]), pairs))
    table: dict[str, dict[str, int]] = {}
    for (a, b), m in zip(pairs, minutes):
        table.setdefault(a.id, {})[b.id] = m
        table.setdefault(b.id, {})[a.id] = m
    return table


def _prompt_payload(trip: Trip, saved: list[Option], days: list[date], travel: Travel | None) -> dict:
    brief = trip.brief
    scored = {o.id: o for o in score_options(trip.options, brief)}
    lodging = lodging_by_city(trip)
    stop_days = [
        {"city": s.city, "days": [d.isoformat() for d in chunk], "nights": s.nights}
        for s, (_k, chunk) in zip(brief.stops, _groups(brief, days))
    ]
    options = []
    for o in saved:
        minutes, placeholder = _duration(o)
        options.append({
            "id": o.id,
            "name": o.name,
            "category": o.category,
            "city": o.city,
            "duration_minutes": None if placeholder else minutes,
            "duration_status": o.duration.status if not placeholder else "unknown",
            "open_hours": o.open_hours,
            "hours": o.hours.value,
            "departures": o.departures,
            "transport_notes": o.transport_notes,
            "fit_score": getattr(scored.get(o.id), "fit_score", None),
            "viable": o.viable,
            "viability": o.viability,
        })
    return {
        "brief": brief.model_dump(mode="json", exclude={"conflicts", "open_questions"}),
        "trip_days": [d.isoformat() for d in days],
        "stops": stop_days,
        "lodging": [{"id": l.id, "name": l.name, "city": l.city, "lat": l.lat, "lng": l.lng} for l in lodging.values()],
        "options": options,
        "travel_minutes": _travel_table(saved, list(lodging.values()), travel),
    }


def _problems(result: DraftResult, names: dict[str, str]) -> list[str]:
    lines = [i.message for i in result.issues]
    lines += [f"{names.get(u.option_id, u.option_id)}: {u.reason}" for u in result.unscheduled]
    return lines


def _agent_plan(trip: Trip, saved: list[Option], days: list[date], llm: Any, travel: Travel | None) -> DraftResult | None:
    by_id = {o.id: o for o in saved}
    day_set = set(days)
    payload = _prompt_payload(trip, saved, days, travel)
    prompt = (
        json.dumps(payload, ensure_ascii=False)
        + "\n\nChoose which day each option goes on and in what order; code sets the clock times. "
        + 'Reply with JSON: {"days": {"YYYY-MM-DD": ["option_id", "option_id"]}}'
    )
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": prompt}]
    try:
        reply = llm.complete(messages)
    except Exception:
        log.exception("itinerary agent call failed; using the fallback plan")
        return None
    content = reply.get("content") if isinstance(reply, dict) else None
    plan = _parse_plan(content, by_id, day_set)
    if plan is None:
        return None
    result = _build_from_plan(trip, saved, plan, travel)
    problems = _problems(result, {o.id: o.name for o in saved})
    if not problems:
        return result

    messages = [
        *messages,
        {"role": "assistant", "content": content},
        {
            "role": "user",
            "content": "Fix these:\n- " + "\n- ".join(problems)
            + '\nReply again with the full JSON plan: {"days": {"YYYY-MM-DD": ["option_id"]}}',
        },
    ]
    try:
        again = llm.complete(messages)
        repaired_plan = _parse_plan(again.get("content") if isinstance(again, dict) else None, by_id, day_set)
    except Exception:
        log.exception("itinerary repair call failed; keeping the first plan")
        return result
    if repaired_plan is None:
        return result
    repaired = _build_from_plan(trip, saved, repaired_plan, travel)
    if len(repaired.issues) + len(repaired.unscheduled) < len(result.issues) + len(result.unscheduled):
        return repaired
    return result


def _open_on(option: Option, day: date) -> bool:
    return option.open_hours is None or bool(_hours_for(option, WEEKDAYS[day.weekday()]))


def _nearest_order(options: list[Option], start: Option | None, travel: Travel | None, fit) -> list[Option]:
    remaining = list(options)
    order: list[Option] = []
    here = start
    while remaining:
        if here is None:
            nxt = max(remaining, key=fit)
        else:
            nxt = min(remaining, key=lambda o: (_travel_minutes(travel, here, o), -fit(o)))
        remaining.remove(nxt)
        order.append(nxt)
        here = nxt
    return order


def _fallback_plan(trip: Trip, saved: list[Option], days: list[date], travel: Travel | None) -> DraftResult:
    """No model: spread the activities over each stop's days by fit, nearest place first, meals around midday and evening."""
    brief = trip.brief
    scored = {o.id: o for o in score_options(trip.options, brief)}
    known = _all_options(trip)

    def fit(option: Option) -> float:
        s = scored.get(option.id)
        return s.fit_score if s is not None and s.fit_score is not None else 0.0

    groups = _groups(brief, days)
    assigned: list[list[Option]] = [[] for _ in groups]
    for option in saved:
        key = _city_key(option.city)
        assigned[next((g for g, (k, _d) in enumerate(groups) if k == key), len(groups) - 1)].append(option)

    items: list[ItineraryItem] = []
    unscheduled: list[Unscheduled] = []

    for g, (key, gdays) in enumerate(groups):
        mine = assigned[g]
        if not mine:
            continue
        if not gdays:
            unscheduled.extend(Unscheduled(option_id=o.id, reason="Not placed by the planner") for o in mine)
            continue
        lodging = lodging_by_city(trip).get(key or "")
        transports = [o for o in mine if o.category == "transport"]
        acts = sorted((o for o in mine if o.category == "activities"), key=lambda o: -fit(o))
        foods = [o for o in mine if o.category == "food"]

        per_day: dict[date, dict[str, list[Option]]] = {d: {"transport": [], "acts": [], "foods": []} for d in gdays}
        per_day[gdays[0]]["transport"].extend(transports)
        for bucket, group, cap in (("acts", acts, None), ("foods", foods, MAX_MEALS_PER_DAY)):
            for option in group:
                candidates = [
                    d for d in gdays
                    if _open_on(option, d) and (cap is None or len(per_day[d][bucket]) < cap)
                ]
                if not candidates:
                    reason = "Closed on every day of this stop" if not any(_open_on(option, d) for d in gdays) else "No room on any day of this stop"
                    unscheduled.append(Unscheduled(option_id=option.id, reason=reason))
                    continue
                best = min(candidates, key=lambda d: (len(per_day[d][bucket]), d))
                per_day[best][bucket].append(option)

        def run_day(day: date, plan: dict[str, list[Option]]):
            active = _nearest_order(plan["acts"], plan["transport"][-1] if plan["transport"] else lodging, travel, fit)
            base = [*plan["transport"], *active]
            lunch, dinner = (plan["foods"] + [None, None])[:2]
            order = list(base)
            if lunch is not None:
                pre, _ = chain_day(day, base, brief, travel, lodging, known=known)
                noon = _hhmm(LUNCH_FROM)
                after = next((i.option_id for i in pre if i.end >= _at(day, noon)), None)
                index = next((n + 1 for n, o in enumerate(order) if o.id == after), len(order))
                order.insert(index, lunch)
            if dinner is not None:
                order.append(dinner)
            return order, chain_day(day, order, brief, travel, lodging, known=known)

        orders: dict[date, list[Option]] = {}
        results: dict[date, tuple[list[ItineraryItem], list[Unscheduled]]] = {}
        for day in gdays:
            orders[day], results[day] = run_day(day, per_day[day])

        # Whatever did not fit on its day gets one more try on the other days of the stop, emptiest first.
        for day in gdays:
            for miss in list(results[day][1]):
                if miss.reason.startswith("Closed"):
                    continue
                option = known[miss.option_id]
                for other in sorted((d for d in gdays if d != day and _open_on(option, d)), key=lambda d: (len(results[d][0]), d)):
                    trial_items, trial_left = chain_day(other, [*orders[other], option], brief, travel, lodging, known=known)
                    if all(u.option_id != option.id for u in trial_left) and len(trial_left) <= len(results[other][1]):
                        orders[other] = [*orders[other], option]
                        results[other] = (trial_items, trial_left)
                        results[day] = (results[day][0], [u for u in results[day][1] if u.option_id != option.id])
                        break

        for day in gdays:
            items.extend(results[day][0])
            unscheduled.extend(results[day][1])

    return _finish(trip, saved, items, unscheduled, travel)


def plan_itinerary(trip: Trip, llm: Any = None, travel: Travel | None = None) -> DraftResult:
    """Plan the saved options (lodging excluded) into days: the agent orders them, code chains every time.

    The agent sees the brief, the research and the travel times, and gets one round to repair what the checker
    finds. Without a usable agent reply, a deterministic plan is used."""
    travel = travel or default_travel
    days = trip_days(trip.brief)
    saved = saved_options(trip)
    if not saved:
        return DraftResult()
    if not days:
        return DraftResult(unscheduled=[Unscheduled(option_id=o.id, reason="Trip dates are not set") for o in saved])
    if llm is not None:
        result = _agent_plan(trip, saved, days, llm, travel)
        if result is not None:
            return result
    return _fallback_plan(trip, saved, days, travel)


def draft_itinerary(trip: Trip, llm: Any = None, travel: Travel | None = None) -> list[ItineraryItem]:
    """The items of ``plan_itinerary`` (kept for callers that only need the schedule)."""
    return plan_itinerary(trip, llm=llm, travel=travel).items


# ------------------------------------------------------------------ editing


def _day_items(items: list[ItineraryItem], day: date) -> list[ItineraryItem]:
    return sorted((i for i in items if i.day == day), key=lambda i: (i.start, i.end))


def _keep_ids(new_items: list[ItineraryItem], old_items: list[ItineraryItem], fixed_ids: set[str]) -> list[ItineraryItem]:
    """Give re-chained items the ids of the items they replace (same option, in order), so the UI keeps its selection."""
    queues: dict[str, list[str]] = {}
    for old in old_items:
        queues.setdefault(old.option_id, []).append(old.id)
    out: list[ItineraryItem] = []
    for item in new_items:
        if item.id not in fixed_ids and queues.get(item.option_id):
            item = item.model_copy(update={"id": queues[item.option_id].pop(0)})
        out.append(item)
    return out


def _with_unscheduled(current: list[Unscheduled], add: list[Unscheduled], placed_ids: set[str]) -> list[Unscheduled]:
    """``current`` without options that are now placed or re-explained, plus ``add``."""
    again = {u.option_id for u in add}
    kept = [u for u in current if u.option_id not in placed_ids and u.option_id not in again]
    return [*kept, *add]


def replan_day(trip: Trip, day: date, travel: Travel | None = None) -> tuple[list[ItineraryItem], list[Unscheduled]]:
    """Re-chain the day's unlocked items (their order kept) around its locked ones."""
    travel = travel or default_travel
    known = _all_options(trip)
    here = _day_items(trip.itinerary, day)
    locked = [i for i in here if i.locked]
    free = [i for i in here if not i.locked and i.option_id in known]
    chained, left = chain_day(
        day, [known[i.option_id] for i in free], trip.brief, travel, lodging_for_day(trip, day), locked, known=known
    )
    chained = _keep_ids(chained, free, {i.id for i in locked})
    items = [*(i for i in trip.itinerary if i.day != day), *chained]
    placed = {i.option_id for i in chained}
    return sorted(items, key=lambda i: (i.start, i.end)), _with_unscheduled(trip.unscheduled, left, placed)


def swap_item(trip: Trip, item_id: str, option_id: str, travel: Travel | None = None) -> tuple[list[ItineraryItem], list[Unscheduled]]:
    """Put another option in an item's place (same id and position), then re-chain the unlocked items after it.

    The swapped item is never dropped: a rule it breaks is for the checker to report."""
    travel = travel or default_travel
    known = _all_options(trip)
    old = next(i for i in trip.itinerary if i.id == item_id)
    new = known[option_id]
    day = old.day
    lodging = lodging_for_day(trip, day)
    here = _day_items(trip.itinerary, day)
    position = next(n for n, i in enumerate(here) if i.id == old.id)
    before, after = here[:position], here[position + 1:]

    if old.locked:
        minutes, _placeholder = _duration(new)
        swapped = old.model_copy(update={"option_id": new.id, "end": old.start + timedelta(minutes=minutes)})
    else:
        prev_item = before[-1] if before else None
        start_after = (prev_item.end, known.get(prev_item.option_id)) if prev_item is not None else None
        placed, _left = chain_day(day, [new], trip.brief, travel, lodging, known=known, start_after=start_after, force=True)
        swapped = placed[0].model_copy(update={"id": old.id})
        if start_after is None:  # first of the day: chained from the day start, so it is the day's first item
            swapped = swapped.model_copy(update={"travel_from_prev_min": _travel_minutes(travel, lodging, new)})

    later_free = [i for i in after if not i.locked and i.option_id in known]
    later_locked = [i for i in after if i.locked]
    chained, left = chain_day(
        day,
        [known[i.option_id] for i in later_free],
        trip.brief,
        travel,
        lodging,
        [*before, swapped, *later_locked],
        known=known,
        start_after=(swapped.end, new),
    )
    fixed = {i.id for i in [*before, swapped, *later_locked]}
    chained = _keep_ids(chained, later_free, fixed)
    items = [*(i for i in trip.itinerary if i.day != day), *chained]

    extra: list[Unscheduled] = list(left)
    if not any(i.option_id == old.option_id for i in items):
        extra.append(Unscheduled(option_id=old.option_id, reason=f"Swapped out for {new.name}"))
    return sorted(items, key=lambda i: (i.start, i.end)), _with_unscheduled(trip.unscheduled, extra, {i.option_id for i in chained})


def remove_item(trip: Trip, item_id: str) -> tuple[list[ItineraryItem], list[Unscheduled]]:
    gone = next(i for i in trip.itinerary if i.id == item_id)
    items = [i for i in trip.itinerary if i.id != item_id]
    reason = Unscheduled(option_id=gone.option_id, reason="Removed by you")
    return items, _with_unscheduled(trip.unscheduled, [reason], set())


def add_item(trip: Trip, option_id: str, day: date, travel: Travel | None = None) -> tuple[list[ItineraryItem], list[Unscheduled]]:
    """Chain an option after the day's last item. It is never dropped: a rule it breaks is for the checker to report."""
    travel = travel or default_travel
    known = _all_options(trip)
    option = known[option_id]
    here = _day_items(trip.itinerary, day)
    last = max(here, key=lambda i: (i.end, i.start)) if here else None
    start_after = (last.end, known.get(last.option_id)) if last is not None else None
    placed, _left = chain_day(
        day, [option], trip.brief, travel, lodging_for_day(trip, day), here, known=known, start_after=start_after, force=True
    )
    new_ids = {i.id for i in placed} - {i.id for i in here}
    added = [i for i in placed if i.id in new_ids]
    items = [*(i for i in trip.itinerary if i.day != day), *(i for i in placed if i.id not in new_ids), *added]
    others = [u for u in trip.unscheduled if u.option_id != option_id]
    return sorted(items, key=lambda i: (i.start, i.end)), others
