"""The research pipeline: plan, research in parallel, validate, merge into the trip."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

from ..agent.hooks import SourceLedger
from ..models import Option, Trip
from ..scoring import score_options
from .planner import ResearchTask, plan_tasks
from .researcher import research
from .validator import validate

log = logging.getLogger(__name__)

MAX_WORKERS = 4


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
                options = research(task, brief, deps.llm, deps.toolbox, ledger)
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
        validated = validate(new_options, brief, deps.llm, deps.toolbox, ledger)

        researched = {(t.city, t.category) for t, _r in succeeded}
        kept = [o for o in trip.options if (o.city, o.category) not in researched]
        trip.options = score_options(kept + validated, brief)
        existing = {o.id for o in trip.options}
        trip.saved = [s for s in trip.saved if s in existing]
        deps.store.save(trip)
    except Exception as exc:
        publish({"type": "research_done", "error": f"{type(exc).__name__}: {exc}"})
        raise
    failed = len(results) - len(succeeded)
    publish({"type": "research_done", "options": len(trip.options), "failed": failed})
    return trip
