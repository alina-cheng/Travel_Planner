"""Deterministic trip-brief conflict detection (no model involved)."""

from __future__ import annotations

from ..models import Conflict, TripBrief

MAX_PLANNER_DAYS = 7
MIN_DAYS_PER_STOP = 2
MIN_USD_PER_PERSON_DAY = 30


def _group_by_country(brief: TripBrief) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for stop in brief.stops:
        country = (stop.country or "").strip()
        if country:
            groups.setdefault(country, []).append(stop.city)
    return groups


def _phrase(cities: list[str], country: str) -> str:
    verb = "is" if len(cities) == 1 else "are"
    return f"{', '.join(cities)} {verb} in {country}"


def detect_conflicts(brief: TripBrief) -> list[Conflict]:
    found: list[Conflict] = []
    days = brief.days

    if days is not None and days < 1:
        found.append(
            Conflict(
                issue=f"The end date ({brief.end_date}) is before the start date ({brief.start_date}).",
                severity="blocker",
                suggestion="Fix the dates so the trip ends on or after the day it starts.",
            )
        )
        days = None

    if days is not None and days > MAX_PLANNER_DAYS:
        found.append(
            Conflict(
                issue=f"Trip is {days} days; the planner supports up to {MAX_PLANNER_DAYS}.",
                severity="warning",
                suggestion=f"Plan the first {MAX_PLANNER_DAYS} days now, or split the trip into parts.",
            )
        )

    countries = _group_by_country(brief)
    if len(countries) > 1:
        detail = ", while ".join(_phrase(cities, country) for country, cities in countries.items())
        found.append(
            Conflict(
                issue=f"Stops are in more than one country: {detail}.",
                severity="warning",
                suggestion=(
                    "An international flight is needed between countries, which costs time and money; "
                    "consider dropping a stop."
                ),
            )
        )

    n_stops = len(brief.stops)
    if days is not None and n_stops > 1 and days < MIN_DAYS_PER_STOP * n_stops:
        found.append(
            Conflict(
                issue=f"{n_stops} stops in {days} days leaves less than {MIN_DAYS_PER_STOP} days per stop.",
                severity="warning",
                suggestion="Drop a stop or add days so each place gets at least two days.",
            )
        )

    if days is not None:
        nights = sum(s.nights or 0 for s in brief.stops)
        available = days - 1
        if nights > available:
            found.append(
                Conflict(
                    issue=f"The stops add up to {nights} nights, but the trip has only {available} nights.",
                    severity="warning",
                    suggestion="Reduce the nights at some stops or extend the dates.",
                )
            )

    ages = [t.age for t in brief.travelers if t.age is not None]
    if ages and len(ages) == len(brief.travelers) and all(a < 18 for a in ages):
        found.append(
            Conflict(
                issue="Every traveller is under 18; no adult is travelling.",
                severity="warning",
                suggestion="Add an accompanying adult: many hotels, tours and transport require one.",
            )
        )
    elif ages and all(a < 18 for a in ages):
        found.append(
            Conflict(
                issue="Every traveller with a known age is under 18.",
                severity="warning",
                suggestion="Confirm an adult is travelling and add their age.",
            )
        )

    budget = brief.budget
    if budget.amount is not None and (budget.currency or "").upper() == "USD" and days is not None and days >= 1:
        people = max(1, len(brief.travelers))
        per_person = budget.amount / people if budget.scope == "total" else budget.amount
        per_day = per_person / days
        if per_day < MIN_USD_PER_PERSON_DAY:
            found.append(
                Conflict(
                    issue=f"Budget works out to about USD {per_day:.0f} per person per day, which is very low.",
                    severity="warning",
                    suggestion="Raise the budget, shorten the trip, or pick cheaper destinations.",
                )
            )

    return found
