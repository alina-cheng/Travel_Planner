"""Deterministic viability: does an option fit the brief? Unknown information is never a reason to reject."""

from __future__ import annotations

import re
from datetime import date, timedelta

from ..models import Option, TripBrief
from ..scoring import ACCESS_NEGATIVE, CATEGORY_SHARE, _needs_accessibility

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
BUDGET_FACTOR = 3

_AGE_PATTERNS = [
    re.compile(r"(?:minimum|min\.?|youngest)\s*age(?:\s*(?:of|is|:))?\s*(\d{1,2})", re.I),
    re.compile(r"(\d{1,2})\s*(?:years?|yrs?)?\s*(?:old\s*)?(?:and|or|&)\s*(?:over|up|older|above|upwards)", re.I),
    re.compile(r"(\d{1,2})\s*\+"),
    re.compile(r"(?:ages?|aged)\s*(\d{1,2})\s*(?:and|or|&)\s*(?:over|up|older|above)", re.I),
    re.compile(r"(?<!\d)over\s*(\d{1,2})(?!\d)", re.I),
    re.compile(r"(?:ages?|aged)\s*(\d{1,2})\s*(?:years?)?\s*(?:minimum|only|min)", re.I),
]
_NOT_A_MINIMUM = re.compile(r"\b(free|discount(?:ed)?|reduced|concessions?)\b", re.I)
_CLAUSE_SPLIT = re.compile(r"(?<!\bmin)[.;!\n]\s+|[;\n,]|\.$|\s+-\s+|\s+but\s+", re.I)


def minimum_age(text: str | None) -> int | None:
    """The minimum age stated in wording like '12 and over', '12+', 'minimum age 12', or None."""
    if not text:
        return None
    # Judge each clause on its own: discount/free wording only disqualifies the clause it appears in.
    for clause in _CLAUSE_SPLIT.split(text):
        if not clause.strip() or _NOT_A_MINIMUM.search(clause):
            continue
        best: tuple[int, int] | None = None
        for pattern in _AGE_PATTERNS:
            m = pattern.search(clause)
            if m and (best is None or m.start() < best[0]):
                best = (m.start(), int(m.group(1)))
        if best:
            return best[1]
    return None


def _stop_days(brief: TripBrief, city: str) -> list[date]:
    if brief.start_date is None or brief.end_date is None or brief.end_date < brief.start_date:
        return []
    count = (brief.end_date - brief.start_date).days + 1
    days = [brief.start_date + timedelta(days=i) for i in range(count)]
    stops = brief.stops
    if stops and all(s.nights is not None for s in stops):
        offset = 0
        for i, stop in enumerate(stops):
            span = max(0, stop.nights or 0)
            chunk = days[offset:] if i == len(stops) - 1 else days[offset:offset + span]
            offset += span
            if stop.city.strip().lower() == city.strip().lower() and chunk:
                return chunk
    return days


def _open_weekdays(option: Option) -> set[str]:
    return {k.strip().lower()[:3] for k, v in (option.open_hours or {}).items() if v}


def _closed_reason(option: Option, brief: TripBrief) -> str | None:
    if not option.open_hours:
        return None
    days = _stop_days(brief, option.city)
    if not days:
        return None
    open_days = _open_weekdays(option)
    if any(WEEKDAYS[d.weekday()] in open_days for d in days):
        return None
    names = ", ".join(sorted({d.strftime("%a") for d in days}, key=lambda n: WEEKDAYS.index(n.lower()[:3])))
    return f"Closed on every day of the trip ({names})"


def _budget_reason(option: Option, brief: TripBrief) -> str | None:
    price, amount = option.price_usd, brief.budget.amount
    days = brief.days
    if price is None or amount is None or not days:
        return None
    travellers = max(1, len(brief.travelers))
    per_person = amount if brief.budget.scope == "per_person" else amount / travellers
    allowance = per_person / days * CATEGORY_SHARE.get(option.category, 0.25)
    if price > BUDGET_FACTOR * allowance:
        return (
            f"Over budget: ${price:g} is more than {BUDGET_FACTOR}x the daily {option.category} allowance "
            f"(about ${allowance:.0f} per person)"
        )
    return None


def assess_viability(option: Option, brief: TripBrief) -> tuple[bool, list[str]]:
    reasons: list[str] = []

    ages = [t.age for t in brief.travelers if t.age is not None]
    needed = minimum_age(option.age_restriction.value)
    if needed is not None and ages and min(ages) < needed:
        reasons.append(f"Minimum age {needed}; youngest traveller is {min(ages)}")

    closed = _closed_reason(option, brief)
    if closed:
        reasons.append(closed)

    over = _budget_reason(option, brief)
    if over:
        reasons.append(over)

    value = (option.accessibility.value or "").lower()
    if _needs_accessibility(brief) and value and any(neg in value for neg in ACCESS_NEGATIVE):
        reasons.append(f"Accessibility: {option.accessibility.value}; the party needs step-free access")

    return not reasons, reasons
