"""A researcher: one tool-using agent that researches one category for one stop."""

from __future__ import annotations

import json
import logging
import re
import threading
import uuid
from typing import Any, Callable

from pydantic import ValidationError

from ..agent.hooks import CallCap, SourceLedger, ledger_hook
from ..agent.loop import Agent, Hooks, Tool
from ..geo import haversine_km
from ..models import Option, TripBrief
from .evidence import normalize_text, short_name, verify_option
from .planner import ResearchTask
from .prompts import load_prompt, load_skill
from .viability import assess_viability
from .validator import warm_searches

log = logging.getLogger(__name__)

_CLAIM_FIELDS = ("price", "hours", "age_restriction", "accessibility", "address", "duration")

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


NUDGE = (
    "You have not submitted any options. Call submit_options now with what you found; "
    "mark facts that no page backs as estimated with a basis."
)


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


def as_list(value: Any) -> Any:
    """A JSON-encoded array (a string some models send instead of a list) becomes the list; anything else is unchanged."""
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return value
        if isinstance(parsed, list):
            return parsed
    return value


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
    extra: str = "",
    finalize: bool = True,
) -> list[Option]:
    collected: list[Option] = []
    used_ids: set[str] = set()
    lock = threading.Lock()

    def submit_options(options: list) -> dict:
        options = as_list(options)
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
        uncapped=("submit_options",),
        finish_check=lambda: None if collected else NUDGE,
    )

    dates = ""
    if task.start_date and task.end_date:
        dates = f"Dates in {task.city}: {task.start_date.isoformat()} to {task.end_date.isoformat()}\n"
    user = (
        f"Task: research {task.category} in {task.city}, {task.country}\n"
        f"{extra.strip() + chr(10) if extra.strip() else ''}"
        f"Notes: {task.notes}\n"
        f"{dates}"
        f"max_options: {task.max_options}\n"
        f"Trip brief:\n{brief.model_dump_json()}"
    )
    agent.run(user)

    options = collected[: task.max_options]
    if not finalize:
        return options
    return [locate(verify_option(option, ledger), brief, toolbox) for option in options]


# ------------------------------------------------------------------ locating

NOT_FOUND_GAP = "Location not found on the map"
MAX_DISTANCE_KM = 100.0
_UNIT_PREFIX = re.compile(
    r"^\s*(?:(?:\d+\s*(?:st|nd|rd|th)?\s*(?:floor|fl\.?)|floor\s*\d+|b?\d+\s*f\b|(?:unit|suite|room|ste\.?|apt\.?)\s*[\w-]+|#\s*[\w-]+)\s*[,;\-]?\s*)+",
    re.I,
)


def _query(*parts: str | None) -> str:
    return ", ".join(p.strip() for p in parts if p and p.strip())


def _geocode_ok(geo: Any) -> bool:
    return isinstance(geo, dict) and "error" not in geo and "lat" in geo and "lng" in geo


def locate(option: Option, brief: TripBrief, toolbox: Any) -> Option:
    """Fill in coordinates from real place names; reject results far from the stop."""
    if option.lat is not None and option.lng is not None:
        return option
    if NOT_FOUND_GAP in option.gaps:
        return option  # already tried
    stop = next((s for s in brief.stops if s.city.strip().lower() == option.city.strip().lower()), None)
    country = stop.country if stop else ""
    city = option.city

    queries = [_query(short_name(option.name), city, country)]
    address = (option.address.value or "").strip()
    if address:
        cleaned = _UNIT_PREFIX.sub("", address).strip(" ,;-")
        if cleaned:
            queries.append(_query(cleaned, country))
    queries.append(_query(option.name, city, country))

    centre: tuple[float, float] | None = None
    centre_tried = False

    def stop_centre() -> tuple[float, float] | None:
        nonlocal centre, centre_tried
        if not centre_tried:
            centre_tried = True
            if stop is not None and stop.lat is not None and stop.lng is not None:
                centre = (stop.lat, stop.lng)
            else:
                try:
                    geo = toolbox.geocode(_query(city, country))
                except Exception:
                    geo = {}
                if _geocode_ok(geo):
                    centre = (float(geo["lat"]), float(geo["lng"]))
        return centre

    tried: set[str] = set()
    for query in queries:
        if not query or query in tried:
            continue
        tried.add(query)
        try:
            geo = toolbox.geocode(query)
        except Exception:
            continue
        if not _geocode_ok(geo):
            continue
        lat, lng = float(geo["lat"]), float(geo["lng"])
        middle = stop_centre()
        if middle is not None and haversine_km(lat, lng, middle[0], middle[1]) > MAX_DISTANCE_KM:
            continue
        return option.model_copy(update={"lat": lat, "lng": lng})

    return option.model_copy(update={"gaps": [*option.gaps, NOT_FOUND_GAP]})


# ----------------------------------------------------------- research rounds


def _name_key(name: str) -> str:
    return normalize_text(short_name(name))


def research_until_viable(
    task: ResearchTask,
    brief: TripBrief,
    llm: Any,
    toolbox: Any,
    ledger: SourceLedger,
    min_viable: int = 3,
    max_batches: int = 3,
    on_event: Callable[[dict], None] | None = None,
    known: list[Option] | None = None,
) -> list[Option]:
    """Run research batches until ``min_viable`` viable options exist (not counting ``known``).

    Returns the new options (viable or flagged non-viable); ``known`` options are only used to avoid repeats.
    """
    earlier = list(known or [])
    seen = {_name_key(o.name) for o in earlier}
    kept: list[Option] = []

    for batch in range(max(1, max_batches)):
        extra = ""
        so_far = earlier + kept
        if so_far:
            extra = "Already found (do not repeat): " + "; ".join(o.name for o in so_far)
            problems = [f"- {o.name}: {'; '.join(o.viability)}" for o in so_far if o.viable is False and o.viability]
            if problems:
                extra += "\nNot viable for this trip (find options that avoid these problems):\n" + "\n".join(problems)
        try:
            found = research(task, brief, llm, toolbox, ledger, on_event=on_event, extra=extra, finalize=False)
        except Exception:
            if batch == 0:
                raise
            log.exception("research batch %d failed for %s %s", batch + 1, task.city, task.category)
            break

        new: list[Option] = []
        for option in found:
            key = _name_key(option.name)
            if key in seen:
                continue
            seen.add(key)
            option = locate(verify_option(option, ledger), brief, toolbox)
            viable, reasons = assess_viability(option, brief)
            new.append(option.model_copy(update={"viable": viable, "viability": reasons}))
        kept.extend(new)

        viable_count = sum(1 for o in kept if o.viable)
        if viable_count >= min_viable or not new:
            break
        if batch > 0 and not any(o.viable for o in new):
            break
        if batch + 1 < max_batches:
            warm_searches(new, toolbox)  # overlap the validator's cross-check searches with the next batch
    return kept
