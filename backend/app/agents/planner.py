"""The planner: split a trip brief into one research task per stop and category."""

from __future__ import annotations

from datetime import date, timedelta

from pydantic import BaseModel

from ..models import TripBrief

CATEGORIES = ("lodging", "activities", "food", "transport")


class ResearchTask(BaseModel):
    city: str
    country: str = ""
    category: str
    max_options: int = 5
    start_date: date | None = None
    end_date: date | None = None
    notes: str = ""


def _note(category: str, city: str, previous: str | None, origin: str) -> str:
    if category == "transport":
        if previous:
            return f"How to get here from {previous}; local transport in {city}."
        if origin:
            return f"How to get here from {origin}; local transport in {city}."
        return f"Local transport in {city}, including airport or station transfers."
    if category == "lodging":
        return f"Places to stay in {city} that fit the party and budget."
    if category == "activities":
        return f"Things to do in {city} that match the interests and abilities of the party."
    return f"Places to eat in {city} that fit the diet, interests and budget of the party."


def plan_tasks(brief: TripBrief, categories: list[str] | None = None) -> list[ResearchTask]:
    if not brief.stops:
        raise ValueError("the brief has no stops to research")
    wanted = list(CATEGORIES) if not categories else [c for c in CATEGORIES if c in set(categories)]
    unknown = [c for c in (categories or []) if c not in CATEGORIES]
    if unknown:
        raise ValueError(f"unknown categories: {', '.join(unknown)}")

    tasks: list[ResearchTask] = []
    cursor = brief.start_date
    previous: str | None = None
    for stop in brief.stops:
        start = end = None
        if cursor is not None and stop.nights is not None:
            start = cursor
            end = cursor + timedelta(days=stop.nights)
            cursor = end
        else:
            cursor = None
        for category in wanted:
            tasks.append(
                ResearchTask(
                    city=stop.city,
                    country=stop.country,
                    category=category,
                    start_date=start,
                    end_date=end,
                    notes=_note(category, stop.city, previous, brief.origin),
                )
            )
        previous = stop.city
    return tasks
