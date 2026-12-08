"""Trip essentials: entry rules, weather, holidays, safety, customs, money and what to book ahead, per country.

Each fact is an advisory whose ``detail`` claim is checked by code (``verify_claim``) exactly like option facts:
a verbatim quote from an opened page, or it is shown as estimated/unverified.
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from pydantic import ValidationError

from ..agent.hooks import CallCap, SourceLedger, ledger_hook
from ..agent.loop import Agent, Hooks, Tool
from ..models import Advisory, Claim, Option, TripBrief
from .evidence import verify_claim
from .prompts import load_prompt
from .researcher import as_list

log = logging.getLogger(__name__)

MAX_WORKERS = 3
MAX_ADVISORIES = 14

SUBMIT_PARAMETERS = {
    "type": "object",
    "properties": {
        "advisories": {
            "type": "array",
            "description": "Advisories to add. Each needs country, topic, title, severity and a detail claim.",
            "items": {"type": "object"},
        }
    },
    "required": ["advisories"],
}


def countries_in(brief: TripBrief) -> list[str]:
    seen: list[str] = []
    for stop in brief.stops:
        country = (stop.country or "").strip()
        if country and country.lower() not in {c.lower() for c in seen}:
            seen.append(country)
    return seen


NUDGE = (
    "You have not submitted any advisories. Call submit_essentials now with what you found; "
    "mark facts that no page backs as estimated with a basis."
)


def _not_found(country: str, reason: str) -> Advisory:
    """A visible stand-in when research for a country returned nothing, so the gap is never silent."""
    log.warning("essentials for %s came back empty: %s", country, reason)
    return Advisory(
        country=country,
        topic="other",
        title=f"Essentials not found for {country}",
        severity="warning",
        detail=Claim(
            value=f"The research found no entry, safety or money rules for {country}. Check the government travel advice before you go.",
            status="unverified",
        ),
        gaps=[reason],
    )


def _coerce(raw: dict, country: str) -> dict:
    data = dict(raw)
    data.setdefault("country", country)
    detail = data.get("detail")
    if detail is None:
        data.pop("detail", None)
    elif not isinstance(detail, dict):
        data["detail"] = {"value": str(detail), "status": "unverified"}
    return data


def _place_for(country: str) -> Option:
    """A stand-in 'place' so a corroborating page must name the country."""
    return Option(id=f"essentials-{country}", city=country, category="activities", name=country)


def _research_country(country: str, brief: TripBrief, llm: Any, toolbox: Any, ledger: SourceLedger) -> list[Advisory]:
    collected: list[Advisory] = []
    lock = threading.Lock()

    def submit_essentials(advisories: list) -> dict:
        advisories = as_list(advisories)
        if not isinstance(advisories, list):
            return {"accepted": 0, "errors": ["advisories must be a list of objects"]}
        errors: list[str] = []
        accepted = 0
        for index, raw in enumerate(advisories):
            if not isinstance(raw, dict):
                errors.append(f"Advisory #{index + 1} is invalid: it must be an object")
                continue
            try:
                advisory = Advisory.model_validate(_coerce(raw, country))
            except ValidationError as exc:
                first = exc.errors()[0] if exc.errors() else {}
                errors.append(f"Advisory #{index + 1} is invalid: {'.'.join(str(p) for p in first.get('loc', ()))}: {first.get('msg')}")
                continue
            with lock:
                collected.append(advisory)
            accepted += 1
        result: dict = {"accepted": accepted, "total": len(collected)}
        if errors:
            result["errors"] = errors
            result["message"] = "Some advisories were invalid and were not added; fix and resubmit them."
        return result

    submit_tool = Tool(
        name="submit_essentials",
        description=(
            "Submit trip essentials for this country. Each advisory has country, topic (entry, health, weather, "
            "holidays, safety, customs, booking, money, transport, other), title, severity (info, warning, blocker) "
            "and detail: a claim with value, source_url and a verbatim quote from a page you opened."
        ),
        parameters=SUBMIT_PARAMETERS,
        fn=submit_essentials,
    )
    agent = Agent(
        name=f"essentials:{country}",
        system_prompt=load_prompt("essentials"),
        llm=llm,
        tools=[*toolbox.as_tools(), submit_tool],
        hooks=Hooks(pre=[CallCap({"web_search": 6, "fetch_page": 6})], post=[ledger_hook(ledger)]),
        max_tool_calls=12,
        uncapped=("submit_essentials",),
        finish_check=lambda: None if collected else NUDGE,
    )
    dates = ""
    if brief.start_date and brief.end_date:
        dates = f"Dates: {brief.start_date.isoformat()} to {brief.end_date.isoformat()}\n"
    user = (
        f"Task: research the essentials for {country}\n"
        f"Travelling from: {brief.origin or 'unknown'}\n"
        f"{dates}"
        f"Trip brief:\n{brief.model_dump_json()}"
    )
    result = agent.run(user)

    if not collected:
        return [_not_found(country, f"the agent submitted no advisories (stopped: {result.stopped})")]

    place = _place_for(country)
    checked: list[Advisory] = []
    for advisory in collected[:MAX_ADVISORIES]:
        detail, gaps = verify_claim("detail", advisory.detail, place, ledger)
        checked.append(advisory.model_copy(update={"detail": detail, "gaps": [*advisory.gaps, *gaps]}))
    return checked


def research_essentials(brief: TripBrief, llm: Any, toolbox: Any, ledger: SourceLedger) -> list[Advisory]:
    countries = countries_in(brief)
    if not countries:
        return []

    def one(country: str) -> list[Advisory]:
        try:
            return _research_country(country, brief, llm, toolbox, ledger)
        except Exception as exc:
            log.exception("essentials research failed for %s", country)
            return [_not_found(country, f"research failed: {type(exc).__name__}: {exc}")]

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        batches = list(pool.map(one, countries))
    return [a for batch in batches for a in batch]
