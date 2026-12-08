"""Workspace API: save/unsave options, compare, itinerary draft/edit/check, budget."""

from __future__ import annotations

import logging
from datetime import date

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..budget import budget_summary
from ..checker import check_itinerary
from ..itinerary import add_item, lodging_by_city, make_travel, plan_itinerary, remove_item, replan_day, swap_item
from ..models import CheckIssue, ItineraryItem, Option, Trip, Unscheduled
from ..travel import update_trip_with_travel

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/trips")

CLAIM_FIELDS = [
    ("price", "Price"),
    ("hours", "Hours"),
    ("age_restriction", "Age restriction"),
    ("accessibility", "Accessibility"),
    ("address", "Address"),
]


class SavedBody(BaseModel):
    option_id: str
    saved: bool


class HiddenBody(BaseModel):
    option_id: str
    hidden: bool = True


class ItemsBody(BaseModel):
    items: list[ItineraryItem] = Field(default_factory=list)


class DayBody(BaseModel):
    day: date


class SwapBody(BaseModel):
    item_id: str
    option_id: str


class AddBody(BaseModel):
    option_id: str
    day: date


def _deps(request: Request):
    return request.app.state.deps


def _get_trip(request: Request, trip_id: str) -> Trip:
    try:
        return _deps(request).store.get(trip_id)
    except (KeyError, ValueError):
        raise HTTPException(status_code=404, detail="trip not found") from None


def _options_map(trip: Trip) -> dict[str, Option]:
    return {o.id: o for o in trip.options}


def _check_known_options(items: list[ItineraryItem], options: dict[str, Option]) -> None:
    unknown = sorted({i.option_id for i in items if i.option_id not in options})
    if unknown:
        raise HTTPException(status_code=400, detail=f"unknown option ids: {', '.join(unknown)}")


def _issues_payload(issues: list[CheckIssue]) -> list[dict]:
    return [i.model_dump(mode="json") for i in issues]


def _items_payload(items: list[ItineraryItem]) -> list[dict]:
    return [i.model_dump(mode="json") for i in items]


@router.post("/{trip_id}/saved")
def post_saved(request: Request, trip_id: str, body: SavedBody) -> dict:
    deps = _deps(request)
    trip = _get_trip(request, trip_id)
    if body.option_id not in _options_map(trip):
        raise HTTPException(status_code=404, detail="option not found")
    option_id = body.option_id

    def mutate(t: Trip) -> None:
        if body.saved:
            if option_id not in t.saved and option_id in {o.id for o in t.options}:
                t.saved.append(option_id)
        else:
            t.saved = [s for s in t.saved if s != option_id]

    stored = update_trip_with_travel(deps.store, trip_id, mutate, deps.toolbox)
    return {"saved": list(stored.saved)}


@router.post("/{trip_id}/hidden")
def post_hidden(request: Request, trip_id: str, body: HiddenBody) -> dict:
    deps = _deps(request)
    trip = _get_trip(request, trip_id)
    if body.option_id not in _options_map(trip):
        raise HTTPException(status_code=404, detail="option not found")

    def mutate(t: Trip) -> None:
        if body.hidden:
            if body.option_id not in t.hidden:
                t.hidden.append(body.option_id)
        else:
            t.hidden = [h for h in t.hidden if h != body.option_id]

    stored = deps.store.update(trip_id, mutate)
    return {"hidden": list(stored.hidden)}


@router.get("/{trip_id}/compare")
def get_compare(request: Request, trip_id: str, ids: str = "") -> dict:
    trip = _get_trip(request, trip_id)
    wanted = [s.strip() for s in ids.split(",") if s.strip()]
    if len(wanted) < 2:
        raise HTTPException(status_code=400, detail="compare needs at least two option ids")
    hidden = [i for i in wanted if i in trip.hidden]
    if hidden:
        raise HTTPException(status_code=400, detail=f"hidden options cannot be compared: {', '.join(hidden)}")
    options = _options_map(trip)
    missing = [i for i in wanted if i not in options]
    if missing:
        raise HTTPException(status_code=404, detail=f"unknown option ids: {', '.join(missing)}")
    chosen = [options[i] for i in wanted]

    rows: list[dict] = []
    for field, label in CLAIM_FIELDS:
        values = {}
        for o in chosen:
            claim = getattr(o, field)
            values[o.id] = {"value": claim.value, "status": claim.status}
        rows.append({"field": field, "label": label, "values": values})

    plain = [
        ("est_duration_min", "Est. duration (min)", lambda o: o.est_duration_min),
        ("fit_score", "Fit score", lambda o: o.fit_score),
        ("sources", "Sources", lambda o: len(o.sources)),
    ]
    for field, label, get in plain:
        rows.append({
            "field": field,
            "label": label,
            "values": {o.id: {"value": get(o), "status": None} for o in chosen},
        })
    return {"options": wanted, "rows": rows}


def _unscheduled_payload(unscheduled: list[Unscheduled]) -> list[dict]:
    return [u.model_dump(mode="json") for u in unscheduled]


def _get_item(trip: Trip, item_id: str) -> ItineraryItem:
    item = next((i for i in trip.itinerary if i.id == item_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail="itinerary item not found")
    return item


def _get_option(trip: Trip, option_id: str) -> Option:
    option = _options_map(trip).get(option_id)
    if option is None:
        raise HTTPException(status_code=404, detail="option not found")
    return option


def _get_saved_option(trip: Trip, option_id: str) -> Option:
    """An option the traveller saved (and has not hidden): the only kind that can be scheduled."""
    option = _get_option(trip, option_id)
    if option_id not in trip.saved or option_id in trip.hidden:
        raise HTTPException(status_code=409, detail="the option is not saved; save it before scheduling it")
    return option


def _commit(deps, trip: Trip, items: list[ItineraryItem], unscheduled: list[Unscheduled], travel) -> dict:
    """Check and save the schedule and answer with items, issues, unscheduled and the budget."""
    items = sorted(items, key=lambda i: (i.start, i.end))
    budget = budget_summary(trip.model_copy(update={"itinerary": items}), deps.toolbox)
    issues = check_itinerary(items, _options_map(trip), trip.brief, travel, lodging=lodging_by_city(trip))
    if budget["status"] == "over":
        issues.append(CheckIssue(
            kind="over_budget",
            message=f"The saved options cost about ${budget['total_usd']:,.0f}, over your budget of about ${budget['budget_usd']:,.0f}",
        ))

    def apply(fresh: Trip) -> None:
        fresh.itinerary = items
        fresh.unscheduled = unscheduled
        fresh.issues = issues

    deps.store.update(trip.id, apply)
    return {
        "items": _items_payload(items),
        "issues": _issues_payload(issues),
        "unscheduled": _unscheduled_payload(unscheduled),
        "budget": budget,
    }


@router.post("/{trip_id}/itinerary/draft")
def post_draft(request: Request, trip_id: str) -> dict:
    deps = _deps(request)
    trip = _get_trip(request, trip_id)
    travel = make_travel(deps.toolbox)
    result = plan_itinerary(trip, llm=deps.llm, travel=travel)
    return _commit(deps, trip, result.items, result.unscheduled, travel)


@router.put("/{trip_id}/itinerary")
def put_itinerary(request: Request, trip_id: str, body: ItemsBody) -> dict:
    deps = _deps(request)
    trip = _get_trip(request, trip_id)
    options = _options_map(trip)
    _check_known_options(body.items, options)
    stored = {i.id: i for i in trip.itinerary}
    items: list[ItineraryItem] = []
    for item in body.items:
        old = stored.get(item.id)
        if old is None or old.start != item.start or old.end != item.end:
            # what the user moved or resized stays where they put it
            item = item.model_copy(update={"locked": True, "timing": "user", "note": "Set by you", "timing_notes": ["Set by you"]})
        items.append(item)
    kept = {i.option_id for i in items}
    dropped = [
        Unscheduled(option_id=oid, reason="Removed by you")
        for oid in dict.fromkeys(i.option_id for i in trip.itinerary)
        if oid not in kept
    ]
    unscheduled = [u for u in trip.unscheduled if u.option_id not in kept and u.option_id not in {d.option_id for d in dropped}]
    return _commit(deps, trip, items, [*unscheduled, *dropped], make_travel(deps.toolbox))


@router.post("/{trip_id}/itinerary/replan")
def post_replan(request: Request, trip_id: str, body: DayBody) -> dict:
    deps = _deps(request)
    trip = _get_trip(request, trip_id)
    travel = make_travel(deps.toolbox)
    items, unscheduled = replan_day(trip, body.day, travel)
    return _commit(deps, trip, items, unscheduled, travel)


@router.post("/{trip_id}/itinerary/swap")
def post_swap(request: Request, trip_id: str, body: SwapBody) -> dict:
    deps = _deps(request)
    trip = _get_trip(request, trip_id)
    _get_item(trip, body.item_id)
    _get_saved_option(trip, body.option_id)
    travel = make_travel(deps.toolbox)
    items, unscheduled = swap_item(trip, body.item_id, body.option_id, travel)
    return _commit(deps, trip, items, unscheduled, travel)


@router.delete("/{trip_id}/itinerary/items/{item_id}")
def delete_item(request: Request, trip_id: str, item_id: str) -> dict:
    deps = _deps(request)
    trip = _get_trip(request, trip_id)
    _get_item(trip, item_id)
    items, unscheduled = remove_item(trip, item_id)
    return _commit(deps, trip, items, unscheduled, make_travel(deps.toolbox))


@router.post("/{trip_id}/itinerary/add")
def post_add(request: Request, trip_id: str, body: AddBody) -> dict:
    deps = _deps(request)
    trip = _get_trip(request, trip_id)
    _get_saved_option(trip, body.option_id)
    travel = make_travel(deps.toolbox)
    items, unscheduled = add_item(trip, body.option_id, body.day, travel)
    return _commit(deps, trip, items, unscheduled, travel)


@router.post("/{trip_id}/itinerary/check")
def post_check(request: Request, trip_id: str, body: ItemsBody) -> dict:
    deps = _deps(request)
    trip = _get_trip(request, trip_id)
    options = _options_map(trip)
    _check_known_options(body.items, options)
    issues = check_itinerary(body.items, options, trip.brief, make_travel(deps.toolbox), lodging=lodging_by_city(trip))
    return {"issues": _issues_payload(issues)}


@router.get("/{trip_id}/budget")
def get_budget(request: Request, trip_id: str) -> dict:
    deps = _deps(request)
    return budget_summary(_get_trip(request, trip_id), deps.toolbox)
