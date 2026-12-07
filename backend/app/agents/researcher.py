"""A researcher: one tool-using agent that researches one category for one stop."""

from __future__ import annotations

import re
import threading
import uuid
from typing import Any, Callable

from pydantic import ValidationError

from ..agent.hooks import CallCap, SourceLedger, enforce_sources, ledger_hook
from ..agent.loop import Agent, Hooks, Tool
from ..models import Option, TripBrief
from .planner import ResearchTask
from .prompts import load_prompt, load_skill

_CLAIM_FIELDS = ("price", "hours", "age_restriction", "accessibility", "address")

SUBMIT_PARAMETERS = {
    "type": "object",
    "properties": {
        "options": {
            "type": "array",
            "description": "Options to add. Each needs at least a name.",
            "items": {"type": "object"},
        }
    },
    "required": ["options"],
}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "x"


def _coerce(raw: dict) -> dict:
    """Be forgiving about claims given as bare values."""
    data = dict(raw)
    for name in _CLAIM_FIELDS:
        value = data.get(name)
        if value is None:
            data.pop(name, None)
        elif not isinstance(value, dict):
            data[name] = {"value": str(value), "status": "unverified"}
    return data


def _first_line(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors()[:4]:
        loc = ".".join(str(p) for p in err.get("loc", ())) or "option"
        parts.append(f"{loc}: {err.get('msg')}")
    return "; ".join(parts)


def research(
    task: ResearchTask,
    brief: TripBrief,
    llm: Any,
    toolbox: Any,
    ledger: SourceLedger,
    on_event: Callable[[dict], None] | None = None,
    max_tool_calls: int = 12,
) -> list[Option]:
    collected: list[Option] = []
    used_ids: set[str] = set()
    lock = threading.Lock()

    def submit_options(options: list) -> dict:
        if not isinstance(options, list):
            return {"accepted": 0, "errors": ["options must be a list of objects"]}
        errors: list[str] = []
        accepted = 0
        for index, raw in enumerate(options):
            label = raw.get("name") if isinstance(raw, dict) and raw.get("name") else f"#{index + 1}"
            if not isinstance(raw, dict):
                errors.append(f"Option {label} is invalid: it must be an object")
                continue
            with lock:
                while True:
                    option_id = f"{_slug(task.city)}-{task.category}-{len(used_ids) + 1}-{uuid.uuid4().hex[:4]}"
                    if option_id not in used_ids:
                        break
                data = _coerce(raw)
                data.update(id=option_id, city=task.city, category=task.category)
                try:
                    option = Option.model_validate(data)
                except ValidationError as exc:
                    errors.append(f"Option {label} is invalid: {_first_line(exc)}")
                    continue
                used_ids.add(option_id)
                collected.append(option)
                accepted += 1
        result: dict = {"accepted": accepted, "total": len(collected)}
        if errors:
            result["errors"] = errors
            result["message"] = "Some options were invalid and were not added; fix them and submit them again."
        return result

    submit_tool = Tool(
        name="submit_options",
        description=(
            "Submit researched options for this task. Each option is an object with at least a name; add price, "
            "hours, sources and the other fields from your instructions. Invalid options are reported back so you "
            "can fix and resubmit them. May be called several times; options are added each time."
        ),
        parameters=SUBMIT_PARAMETERS,
        fn=submit_options,
    )

    system = f"{load_prompt('researcher')}\n\n{load_skill(task.category)}"
    hooks = Hooks(
        pre=[CallCap({"web_search": 6, "fetch_page": 6})],
        post=[ledger_hook(ledger)],
    )
    agent = Agent(
        name=f"researcher:{task.city}:{task.category}",
        system_prompt=system,
        llm=llm,
        tools=[*toolbox.as_tools(), submit_tool],
        hooks=hooks,
        max_tool_calls=max_tool_calls,
        on_event=on_event,
    )

    dates = ""
    if task.start_date and task.end_date:
        dates = f"Dates in {task.city}: {task.start_date.isoformat()} to {task.end_date.isoformat()}\n"
    user = (
        f"Task: research {task.category} in {task.city}, {task.country}\n"
        f"Notes: {task.notes}\n"
        f"{dates}"
        f"max_options: {task.max_options}\n"
        f"Trip brief:\n{brief.model_dump_json()}"
    )
    agent.run(user)

    options = collected[: task.max_options]
    result: list[Option] = []
    for option in options:
        if option.lat is None or option.lng is None:
            try:
                geo = toolbox.geocode(f"{option.name}, {task.city}, {task.country}")
            except Exception:
                geo = {}
            if isinstance(geo, dict) and "error" not in geo and "lat" in geo and "lng" in geo:
                option = option.model_copy(update={"lat": geo["lat"], "lng": geo["lng"]})
        result.append(enforce_sources(option, ledger))
    return result
