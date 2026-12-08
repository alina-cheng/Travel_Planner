"""Deterministic schedule checker (no LLM): overlaps, opening hours, travel gaps, overload, day window,
daily transit, age and access."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from datetime import datetime
from typing import Callable

from .agents.viability import minimum_age
from .geo import haversine_km
from .models import CheckIssue, ItineraryItem, Option, TripBrief
from .scoring import ACCESS_NEGATIVE, _needs_accessibility

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
MAX_DAY_MINUTES = 600
MAX_DAY_ITEMS = 6
ASSUMED_SPEED_KMH = 30.0
DETOUR_FACTOR = 1.3
RANGE_RE = re.compile(r"(\d{1,2}):(\d{2})\s*[-\u2013]\s*(\d{1,2}):(\d{2})")

Travel = Callable[[Option, Option], int | None]


def _minutes_of_day(dt: datetime) -> int:
    return dt.hour * 60 + dt.minute


def _parse_range(text: str) -> tuple[int, int] | None:
    m = RANGE_RE.search(text)
    if not m:
        return None
    h1, m1, h2, m2 = (int(x) for x in m.groups())
    return h1 * 60 + m1, h2 * 60 + m2


def _hours_for(option: Option, weekday: str) -> list[str]:
    hours = {k.strip().lower(): v for k, v in (option.open_hours or {}).items()}
    return hours.get(weekday, [])


def within_open_hours(option: Option, start: datetime, end: datetime) -> bool:
    """True when the option has no opening hours, or [start, end] lies inside one range of that weekday."""
    if option.open_hours is None:
        return True
    if end.date() != start.date():
        return False
    s, e = _minutes_of_day(start), _minutes_of_day(end)
    for text in _hours_for(option, WEEKDAYS[start.weekday()]):
        parsed = _parse_range(text)
        if parsed and parsed[0] <= s and e <= parsed[1]:
            return True
    return False


def _haversine_minutes(a: Option, b: Option) -> int | None:
    if a.lat is None or a.lng is None or b.lat is None or b.lng is None:
        return None
    km = haversine_km(a.lat, a.lng, b.lat, b.lng) * DETOUR_FACTOR
    return math.ceil(km / ASSUMED_SPEED_KMH * 60)


def _item_issues(item: ItineraryItem, options: dict[str, Option], brief: TripBrief) -> list[CheckIssue]:
    issues: list[CheckIssue] = []
    option = options.get(item.option_id)
    name = option.name if option else item.option_id

    reasons = []
    if brief.start_date and brief.end_date and not (brief.start_date <= item.day <= brief.end_date):
        reasons.append(f"{item.day.isoformat()} is outside the trip dates {brief.start_date.isoformat()} to {brief.end_date.isoformat()}")
    if item.start.date() != item.day:
        reasons.append(f"it starts on {item.start.date().isoformat()}, not on {item.day.isoformat()}")
    if reasons:
        issues.append(CheckIssue(item_id=item.id, kind="outside_trip", message=f"{name} is outside the trip: " + "; ".join(reasons)))

    if option is not None and option.open_hours is not None and not within_open_hours(option, item.start, item.end):
        weekday = WEEKDAYS[item.start.weekday()]
        ranges = _hours_for(option, weekday)
        shown = ", ".join(ranges) if ranges else "closed all day"
        issues.append(CheckIssue(
            item_id=item.id,
            kind="closed",
            message=f"{name} is closed at {item.start.strftime('%H:%M')}-{item.end.strftime('%H:%M')} on {weekday.title()} (open: {shown})",
        ))
    return issues


def _clock(text: str | None) -> int | None:
    try:
        h, m = (text or "").strip().split(":")
        return int(h) * 60 + int(m)
    except ValueError:
        return None


def _day_window_issues(item: ItineraryItem, options: dict[str, Option], brief: TripBrief) -> list[CheckIssue]:
    name = options[item.option_id].name if item.option_id in options else item.option_id
    issues: list[CheckIssue] = []
    day_start, day_end = _clock(brief.day_start), _clock(brief.day_end)
    if day_start is not None and _minutes_of_day(item.start) < day_start:
        issues.append(CheckIssue(
            item_id=item.id, kind="day_window",
            message=f"{name} starts at {item.start.strftime('%H:%M')}, before your day starts at {brief.day_start}",
        ))
    ends_late = item.end.date() != item.day or (day_end is not None and _minutes_of_day(item.end) > day_end)
    if day_end is not None and ends_late:
        issues.append(CheckIssue(
            item_id=item.id, kind="day_window",
            message=f"{name} ends at {item.end.strftime('%H:%M')}, after your day ends at {brief.day_end}",
        ))
    return issues


def _age_issues(item: ItineraryItem, options: dict[str, Option], brief: TripBrief) -> list[CheckIssue]:
    option = options.get(item.option_id)
    ages = [t.age for t in brief.travelers if t.age is not None]
    if option is None or not ages:
        return []
    needed = minimum_age(option.age_restriction.value)
    if needed is None or min(ages) >= needed:
        return []
    return [CheckIssue(
        item_id=item.id, kind="age",
        message=f"{option.name} has a minimum age of {needed}; the youngest traveller is {min(ages)}",
    )]


def _access_issues(item: ItineraryItem, options: dict[str, Option], brief: TripBrief) -> list[CheckIssue]:
    option = options.get(item.option_id)
    if option is None or not _needs_accessibility(brief):
        return []
    value = (option.accessibility.value or "").lower()
    if not value or not any(neg in value for neg in ACCESS_NEGATIVE):
        return []
    return [CheckIssue(
        item_id=item.id, kind="access",
        message=f"{option.name} is not step-free ({option.accessibility.value}) and the party needs step-free access",
    )]


def _needed_minutes(a: Option, b: Option, travel: Travel | None) -> int | None:
    needed = travel(a, b) if travel is not None else None
    return needed if needed is not None else _haversine_minutes(a, b)


def _transit_issues(
    day,
    day_items: list[ItineraryItem],
    options: dict[str, Option],
    brief: TripBrief,
    travel: Travel | None,
    lodging: dict[str, Option] | None,
) -> list[CheckIssue]:
    limit = brief.max_transit_min_per_day
    if limit is None or not day_items:
        return []
    total = 0
    places = [options.get(i.option_id) for i in day_items]
    for a, b in zip(places, places[1:]):
        if a is not None and b is not None:
            total += _needed_minutes(a, b, travel) or 0
    if lodging:
        homes = {k.strip().lower(): v for k, v in lodging.items()}
        first, last = places[0], places[-1]
        for place, leg in ((first, "from"), (last, "to")):
            home = homes.get(place.city.strip().lower()) if place is not None else None
            if place is not None and home is not None:
                total += (_needed_minutes(home, place, travel) if leg == "from" else _needed_minutes(place, home, travel)) or 0
    if total <= limit:
        return []
    return [CheckIssue(
        item_id=None, kind="transit_limit",
        message=f"{day.isoformat()} has about {total} min of travel, over your limit of {limit} min a day",
    )]


def _overlap_issues(day_items: list[ItineraryItem], options: dict[str, Option]) -> list[CheckIssue]:
    issues: list[CheckIssue] = []
    for i, a in enumerate(day_items):
        for b in day_items[i + 1:]:
            if a.start < b.end and b.start < a.end:
                na = options[a.option_id].name if a.option_id in options else a.option_id
                nb = options[b.option_id].name if b.option_id in options else b.option_id
                issues.append(CheckIssue(item_id=b.id, kind="overlap", message=f"{nb} overlaps {na} on {b.day.isoformat()}"))
    return issues


def _travel_issues(day_items: list[ItineraryItem], options: dict[str, Option], travel: Travel | None) -> list[CheckIssue]:
    issues: list[CheckIssue] = []
    for prev, cur in zip(day_items, day_items[1:]):
        if cur.start < prev.end:
            continue  # overlapping pairs are reported as overlaps
        a, b = options.get(prev.option_id), options.get(cur.option_id)
        if a is None or b is None:
            continue
        needed = travel(a, b) if travel is not None else None
        if needed is None:
            needed = _haversine_minutes(a, b)
        if needed is None:
            continue
        gap = int((cur.start - prev.end).total_seconds() // 60)
        if needed > gap:
            issues.append(CheckIssue(
                item_id=cur.id,
                kind="travel",
                message=f"Not enough travel time from {a.name} to {b.name}: needs about {needed} min, gap is {gap} min",
            ))
    return issues


def _overload_issues(day, day_items: list[ItineraryItem]) -> list[CheckIssue]:
    total = sum(int((i.end - i.start).total_seconds() // 60) for i in day_items)
    count = len(day_items)
    if total <= MAX_DAY_MINUTES and count <= MAX_DAY_ITEMS:
        return []
    return [CheckIssue(
        item_id=None,
        kind="overload",
        message=f"{day.isoformat()} is overloaded: {count} items, {total // 60}h{total % 60:02d} scheduled (limits: {MAX_DAY_ITEMS} items, {MAX_DAY_MINUTES // 60} hours)",
    )]


def check_itinerary(
    items: list[ItineraryItem],
    options: dict[str, Option],
    brief: TripBrief,
    travel: Travel | None = None,
    lodging: dict[str, Option] | None = None,
) -> list[CheckIssue]:
    """All rule breaks in the schedule. ``lodging`` ({city: Option}) adds the legs from and back to the lodging
    to the daily transit total."""
    issues: list[CheckIssue] = []
    by_day: dict = defaultdict(list)
    for item in items:
        issues.extend(_item_issues(item, options, brief))
        issues.extend(_day_window_issues(item, options, brief))
        issues.extend(_age_issues(item, options, brief))
        issues.extend(_access_issues(item, options, brief))
        by_day[item.day].append(item)
    for day in sorted(by_day):
        day_items = sorted(by_day[day], key=lambda i: (i.start, i.end))
        issues.extend(_overlap_issues(day_items, options))
        issues.extend(_travel_issues(day_items, options, travel))
        issues.extend(_overload_issues(day, day_items))
        issues.extend(_transit_issues(day, day_items, options, brief, travel, lodging))
    return issues
