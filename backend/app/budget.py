"""Trip budget: what the saved options cost against what the traveller can spend. Always an estimate."""

from __future__ import annotations

import logging
from typing import Any

from .models import Trip

log = logging.getLogger(__name__)


def _nights(trip: Trip, city: str) -> int | None:
    brief = trip.brief
    stop = next((s for s in brief.stops if s.city.strip().lower() == city.strip().lower()), None)
    if stop is not None and stop.nights is not None:
        return max(0, stop.nights)
    if len(brief.stops) == 1 and brief.days:
        return max(0, brief.days - 1)
    return None


def _budget_usd(trip: Trip, toolbox: Any) -> tuple[float | None, str | None]:
    """(budget in USD for the whole party, where the exchange rate came from)."""
    budget = trip.brief.budget
    if budget.amount is None:
        return None, None
    travellers = max(1, len(trip.brief.travelers))
    total = budget.amount * (travellers if budget.scope == "per_person" else 1)
    currency = (budget.currency or "USD").strip().upper()
    if currency == "USD":
        return total, None
    if toolbox is None:
        return None, f"no exchange rate for {currency}"
    try:
        fx = toolbox.fx_rate(currency, "USD")
    except Exception:
        log.exception("exchange rate lookup failed")
        fx = {}
    rate = fx.get("rate") if isinstance(fx, dict) else None
    if not isinstance(rate, (int, float)):
        return None, f"no exchange rate for {currency}"
    when = fx.get("date")
    source = fx.get("source") or "exchange rate"
    return total * float(rate), f"{source}, {currency} to USD at {rate:g}" + (f" on {when}" if when else "")


def budget_summary(trip: Trip, toolbox: Any = None) -> dict:
    """Costs of the saved, not hidden options in USD, the budget in USD and whether the trip is within it.

    Lodging is price x nights at its stop x travellers; other options are price x travellers (food: x the number
    of times it is scheduled, at least once). Options without a price are listed in ``unknown``; with any of those the status is never ``within``."""
    travellers = max(1, len(trip.brief.travelers))
    hidden = set(trip.hidden)
    by_id = {o.id: o for o in trip.options}
    scheduled: dict[str, int] = {}
    for item in trip.itinerary:
        scheduled[item.option_id] = scheduled.get(item.option_id, 0) + 1

    lines: list[dict] = []
    unknown: list[str] = []
    seen: set[str] = set()
    for option_id in trip.saved:
        option = by_id.get(option_id)
        if option is None or option_id in hidden or option_id in seen:
            continue
        seen.add(option_id)
        if option.price_usd is None:
            unknown.append(option_id)
            continue
        if option.category == "lodging":
            nights = _nights(trip, option.city)
            if nights is None:
                unknown.append(option_id)
                continue
            quantity = nights * travellers
            basis = f"{option.price_usd:g} x {nights} nights x {travellers} travellers"
        elif option.category == "food":
            times = max(1, scheduled.get(option_id, 0))
            quantity = times * travellers
            basis = f"{option.price_usd:g} x {travellers} travellers x {times} meal" + ("s" if times != 1 else "")
        else:
            quantity = travellers
            basis = f"{option.price_usd:g} x {travellers} travellers"
        lines.append({
            "option_id": option_id,
            "name": option.name,
            "category": option.category,
            "amount_usd": round(option.price_usd * quantity, 2),
            "basis": basis,
        })

    total = round(sum(line["amount_usd"] for line in lines), 2)
    budget_usd, fx_source = _budget_usd(trip, toolbox)
    if budget_usd is None:
        status = "unknown"
    elif total > budget_usd:
        status = "over"  # the known costs alone are already too much, whatever the unpriced options add
    elif unknown:
        status = "unknown"  # an incomplete total cannot show the trip is within budget
    else:
        status = "within"
    return {
        "lines": lines,
        "total_usd": total,
        "budget_usd": None if budget_usd is None else round(budget_usd, 2),
        "status": status,
        "status_label": "estimated",
        "unknown": unknown,
        "fx_source": fx_source,
        "excludes": trip.brief.budget.excludes,
    }
