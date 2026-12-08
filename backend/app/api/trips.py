"""Trip API: create/list/get, interview, brief, research and the event stream."""

from __future__ import annotations

import json
import logging
import threading
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from ..agent.hooks import SourceLedger
from ..agent.llm import LLMError
from ..agents.conflicts import detect_conflicts
from ..agents.essentials import research_essentials
from ..agents.interviewer import InterviewResult, interview
from ..agents.pipeline import run_more, run_research
from ..agents.planner import CATEGORIES
from ..models import Answer, Trip, TripBrief

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/trips")

STREAM_LIMIT_SECONDS = 300
STREAM_POLL_SECONDS = 15

_running: set[str] = set()
_running_lock = threading.Lock()


class CreateTrip(BaseModel):
    title: str = ""
    form: dict = Field(default_factory=dict)


class InterviewRequest(BaseModel):
    form: dict | None = None
    answers: list[Answer] = Field(default_factory=list)


def _deps(request: Request):
    return request.app.state.deps


def _get_trip(request: Request, trip_id: str) -> Trip:
    try:
        return _deps(request).store.get(trip_id)
    except (KeyError, ValueError):
        raise HTTPException(status_code=404, detail="trip not found") from None


@router.post("", status_code=201)
def create_trip(request: Request, body: CreateTrip | None = None) -> Trip:
    body = body or CreateTrip()
    return _deps(request).store.create(title=body.title, form=body.form)


@router.get("")
def list_trips(request: Request) -> list[dict]:
    return [
        {"id": t.id, "title": t.title, "created_at": t.created_at.isoformat()}
        for t in _deps(request).store.list()
    ]


@router.get("/{trip_id}")
def get_trip(request: Request, trip_id: str) -> Trip:
    return _get_trip(request, trip_id)


@router.post("/{trip_id}/interview")
def post_interview(request: Request, trip_id: str, body: InterviewRequest | None = None) -> InterviewResult:
    deps = _deps(request)
    trip = _get_trip(request, trip_id)
    body = body or InterviewRequest()
    if body.form is not None:
        trip.form = body.form
    trip.answers = [*trip.answers, *body.answers]
    previous = trip.brief if trip.brief != TripBrief() else None
    try:
        result = interview(trip.form, trip.answers, previous, deps.llm)
    except (ValueError, LLMError) as exc:
        raise HTTPException(status_code=502, detail=f"interview failed: {exc}") from exc
    trip.brief = result.brief
    trip.questions = result.questions
    deps.store.save(trip)
    return result


@router.put("/{trip_id}/brief")
def put_brief(request: Request, trip_id: str, brief: TripBrief) -> Trip:
    deps = _deps(request)
    trip = _get_trip(request, trip_id)
    brief.conflicts = detect_conflicts(brief)
    trip.brief = brief
    deps.store.save(trip)
    return trip


def _run_background(deps, trip: Trip, categories: list[str] | None) -> None:
    try:
        run_research(trip, deps, categories)
    except Exception:
        log.exception("background research failed for trip %s", trip.id)
    finally:
        with _running_lock:
            _running.discard(trip.id)


@router.post("/{trip_id}/research")
def post_research(request: Request, trip_id: str, category: str | None = None, wait: bool = False):
    deps = _deps(request)
    trip = _get_trip(request, trip_id)
    if not trip.brief.stops:
        raise HTTPException(status_code=409, detail="the brief has no stops to research yet")
    categories = None
    if category:
        categories = [c.strip() for c in category.split(",") if c.strip()]
        bad = [c for c in categories if c not in CATEGORIES]
        if bad:
            raise HTTPException(status_code=422, detail=f"unknown category: {', '.join(bad)}")
    with _running_lock:
        if trip_id in _running:
            raise HTTPException(status_code=409, detail="research is already running for this trip")
        _running.add(trip_id)
    try:
        trip = _get_trip(request, trip_id)  # reload now that this run owns the trip
    except HTTPException:
        with _running_lock:
            _running.discard(trip_id)
        raise
    if wait:
        try:
            return run_research(trip, deps, categories)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"research failed: {exc}") from exc
        finally:
            with _running_lock:
                _running.discard(trip_id)
    threading.Thread(target=_run_background, args=(deps, trip, categories), daemon=True).start()
    return JSONResponse({"status": "started"}, status_code=202)


def _guarded(key: str, work, wait: bool, label: str):
    """Run ``work()`` now (wait) or in a thread, allowing one run per key at a time."""
    with _running_lock:
        if key in _running:
            raise HTTPException(status_code=409, detail=f"{label} is already running for this trip")
        _running.add(key)

    def finish() -> None:
        with _running_lock:
            _running.discard(key)

    if wait:
        try:
            return work()
        except HTTPException:
            raise
        except Exception as exc:
            log.exception("%s failed", label)
            raise HTTPException(status_code=500, detail=f"{label} failed: {exc}") from exc
        finally:
            finish()

    def background() -> None:
        try:
            work()
        except Exception:
            log.exception("background %s failed for %s", label, key)
        finally:
            finish()

    threading.Thread(target=background, daemon=True).start()
    return JSONResponse({"status": "started"}, status_code=202)


@router.post("/{trip_id}/research/more")
def post_research_more(request: Request, trip_id: str, city: str, category: str, wait: bool = False):
    deps = _deps(request)
    trip = _get_trip(request, trip_id)
    if category not in CATEGORIES:
        raise HTTPException(status_code=422, detail=f"unknown category: {category}")
    if not any(s.city.strip().lower() == city.strip().lower() for s in trip.brief.stops):
        raise HTTPException(status_code=422, detail=f"{city} is not a stop of this trip")

    def work():
        # Reload under the guard so a run that just finished is not overwritten by a stale snapshot.
        return run_more(_get_trip(request, trip_id), deps, city, category)

    # Same key as ordinary research: one research run per trip at a time, so neither can erase the other's results.
    return _guarded(trip_id, work, wait, "research")


@router.post("/{trip_id}/essentials")
def post_essentials(request: Request, trip_id: str, wait: bool = False):
    deps = _deps(request)
    trip = _get_trip(request, trip_id)
    if not trip.brief.stops:
        raise HTTPException(status_code=409, detail="the brief has no stops yet")

    def work() -> dict:
        found = research_essentials(trip.brief, deps.llm, deps.toolbox, SourceLedger())

        def apply(fresh: Trip) -> None:
            fresh.essentials = found

        try:
            deps.store.update(trip_id, apply)
        except (KeyError, ValueError):
            raise HTTPException(status_code=404, detail="trip not found") from None
        return {"essentials": [a.model_dump(mode="json") for a in found]}

    return _guarded(f"{trip_id}:essentials", work, wait, "essentials")


@router.get("/{trip_id}/events")
def get_events(request: Request, trip_id: str, after: int = 0, once: bool = False) -> StreamingResponse:
    deps = _deps(request)
    _get_trip(request, trip_id)
    bus = deps.events

    def frame(event: dict) -> str:
        return f"data: {json.dumps(event)}\n\n"

    def generate():
        if once:
            for event in bus.history(trip_id, after):
                yield frame(event)
            return
        deadline = time.monotonic() + STREAM_LIMIT_SECONDS
        cursor = after
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            events = bus.wait(trip_id, cursor, min(STREAM_POLL_SECONDS, remaining))
            if not events:
                yield ": keep-alive\n\n"
                continue
            finished = False
            for event in events:
                yield frame(event)
                cursor = event["seq"]
                if event.get("type") == "research_done":
                    finished = True
            if finished:
                return

    return StreamingResponse(generate(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})
