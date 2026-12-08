"""The research pipeline: plan, research in parallel, validate, merge into the trip."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

from ..agent.hooks import SourceLedger
from ..models import Option, Trip
from ..scoring import score_options
from ..travel import update_trip_with_travel, update_travel_from_lodging
from .planner import ResearchTask, plan_tasks
from .researcher import research_until_viable
from .validator import validate
from .viability import assess_viability

log = logging.getLogger(__name__)

MAX_WORKERS = 4


def _assess(option: Option, brief) -> Option:
    """Viability uses the validated values, so it is recomputed after validation."""
    viable, reasons = assess_viability(option, brief)
    return option.model_copy(update={"viable": viable, "viability": reasons})


def _safe_travel(trip: Trip, deps) -> None:
    try:
        update_travel_from_lodging(trip, deps.toolbox)
    except Exception:
        log.exception("could not update travel times from the lodging")


def _commit(deps, trip: Trip, options: list[Option]) -> None:
    """Store the new options without clobbering fields owned by concurrent operations (e.g. essentials, saved).

    The stored trip is re-read and updated atomically, and lodging travel times are computed against the
    saved ids that are actually stored (retrying if they change meanwhile); ``trip`` is refreshed to match."""

    def mutate(fresh: Trip) -> None:
        fresh.options = [o.model_copy(deep=True) for o in options]
        existing = {o.id for o in fresh.options}
        fresh.saved = [s for s in fresh.saved if s in existing]
        fresh.hidden = [h for h in fresh.hidden if h in existing]

    try:
        stored = update_trip_with_travel(deps.store, trip.id, mutate, deps.toolbox)
    except KeyError:
        mutate(trip)
        _safe_travel(trip, deps)
        deps.store.save(trip)
        return
    trip.options = stored.options
    trip.saved = stored.saved
    trip.hidden = stored.hidden
    trip.essentials = stored.essentials


def run_more(trip: Trip, deps, city: str, category: str, min_viable: int = 3) -> Trip:
    """One more round for (city, category): at least ``min_viable`` new viable options; existing ones are kept."""
    tasks = [t for t in plan_tasks(trip.brief, [category]) if t.city.strip().lower() == city.strip().lower()]
    if not tasks:
        raise ValueError(f"nothing to research for {city} / {category}")
    task = tasks[0]
    brief = trip.brief
    ledger = SourceLedger()
    existing = [o for o in trip.options if o.city.lower() == task.city.lower() and o.category == task.category]
    new = research_until_viable(task, brief, deps.llm, deps.toolbox, ledger, min_viable=min_viable, known=existing)
    validated = [_assess(o, brief) for o in validate(new, brief, deps.llm, deps.toolbox, ledger)]
    trip.options = score_options(trip.options + validated, brief)
    _commit(deps, trip, trip.options)
    return trip


def run_research(trip: Trip, deps, categories: list[str] | None = None) -> Trip:
    events = deps.events

    def publish(event: dict) -> None:
        if events is not None:
            events.publish(trip.id, event)

    tasks = plan_tasks(trip.brief, categories)
    publish({"type": "research_started", "tasks": len(tasks)})
    try:
        ledger = SourceLedger()
        brief = trip.brief

        def run_task(task: ResearchTask) -> list[Option] | None:
            info = {"city": task.city, "category": task.category}
            publish({"type": "task_started", **info})
            try:
                options = research_until_viable(task, brief, deps.llm, deps.toolbox, ledger)
            except Exception as exc:
                log.exception("research task failed: %s %s", task.city, task.category)
                publish({"type": "task_failed", **info, "error": f"{type(exc).__name__}: {exc}"})
                return None
            publish({"type": "task_done", **info, "count": len(options)})
            return options

        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            results = list(pool.map(run_task, tasks))

        succeeded = [(t, r) for t, r in zip(tasks, results) if r is not None]
        new_options = [o for _task, r in succeeded for o in r]
        validated = [_assess(o, brief) for o in validate(new_options, brief, deps.llm, deps.toolbox, ledger)]

        researched = {(t.city, t.category) for t, _r in succeeded}
        kept = [o for o in trip.options if (o.city, o.category) not in researched]
        trip.options = score_options(kept + validated, brief)
        _commit(deps, trip, trip.options)
    except Exception as exc:
        publish({"type": "research_done", "error": f"{type(exc).__name__}: {exc}"})
        raise
    failed = len(results) - len(succeeded)
    publish({"type": "research_done", "options": len(trip.options), "failed": failed})
    return trip
