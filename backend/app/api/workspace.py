"""Workspace API: save/unsave options, compare, itinerary draft/save/check."""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..checker import check_itinerary
from ..itinerary import draft_itinerary, make_travel
from ..models import CheckIssue, ItineraryItem, Option, Trip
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


@router.post("/{trip_id}/itinerary/draft")
def post_draft(request: Request, trip_id: str) -> dict:
    deps = _deps(request)
    trip = _get_trip(request, trip_id)
    travel = make_travel(deps.toolbox)
    items = draft_itinerary(trip, llm=deps.llm, travel=travel)
    issues = check_itinerary(items, _options_map(trip), trip.brief, travel)
    trip.itinerary = items
    trip.issues = issues
    deps.store.save(trip)
    return {"items": _items_payload(items), "issues": _issues_payload(issues)}


@router.put("/{trip_id}/itinerary")
def put_itinerary(request: Request, trip_id: str, body: ItemsBody) -> dict:
    deps = _deps(request)
    trip = _get_trip(request, trip_id)
    options = _options_map(trip)
    _check_known_options(body.items, options)
    travel = make_travel(deps.toolbox)
    issues = check_itinerary(body.items, options, trip.brief, travel)
    trip.itinerary = body.items
    trip.issues = issues
    deps.store.save(trip)
    return {"items": _items_payload(body.items), "issues": _issues_payload(issues)}


@router.post("/{trip_id}/itinerary/check")
def post_check(request: Request, trip_id: str, body: ItemsBody) -> dict:
    deps = _deps(request)
    trip = _get_trip(request, trip_id)
    options = _options_map(trip)
    _check_known_options(body.items, options)
    issues = check_itinerary(body.items, options, trip.brief, make_travel(deps.toolbox))
    return {"issues": _issues_payload(issues)}
