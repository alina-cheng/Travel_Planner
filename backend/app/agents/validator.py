"""The validator: open an option's sources, have the model check its claims against them, enforce sources."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from pydantic import ValidationError

from ..agent.hooks import SourceLedger, enforce_sources
from ..agent.loop import parse_json_reply
from ..models import Claim, Option, TripBrief
from .prompts import load_prompt

CLAIM_FIELDS = ("price", "hours", "age_restriction", "accessibility", "address")
MAX_NEW_FETCHES = 2
MAX_PAGES_SHOWN = 4
PAGE_CHARS = 4000
MAX_WORKERS = 4


def _candidate_urls(option: Option) -> list[str]:
    urls: list[str] = []
    for name in CLAIM_FIELDS:
        url = getattr(option, name).source_url
        if url:
            urls.append(url)
    urls.extend(option.sources)
    seen: set[str] = set()
    ordered = []
    for url in urls:
        if url not in seen:
            seen.add(url)
            ordered.append(url)
    return ordered


def _gather_pages(option: Option, toolbox: Any, ledger: SourceLedger) -> dict[str, str]:
    pages: dict[str, str] = {}
    fetched_now = 0
    for url in _candidate_urls(option):
        if ledger.fetched(url):
            if len(pages) < MAX_PAGES_SHOWN:
                pages[url] = ledger.page_text(url) or ""
            continue
        if fetched_now >= MAX_NEW_FETCHES:
            continue
        fetched_now += 1
        try:
            out = toolbox.fetch_page(url)
        except Exception:
            continue
        if not isinstance(out, dict) or out.get("error"):
            continue
        text = out.get("text") or ""
        ledger.record_fetch(url, text)
        final = out.get("final_url")
        if isinstance(final, str) and final:
            ledger.record_fetch(final, text)
        if len(pages) < MAX_PAGES_SHOWN:
            pages[url] = text
    return pages


def _merge(option: Option, data: Any) -> Option:
    if not isinstance(data, dict):
        raise ValueError("reply must be a JSON object")
    if "fields" not in data or "gaps" not in data:
        raise ValueError("reply must have both 'fields' and 'gaps'")
    fields = data["fields"]
    gaps = data["gaps"]
    if not isinstance(fields, dict) or not isinstance(gaps, list):
        raise ValueError("fields must be an object and gaps a list")
    merged = option.model_copy(deep=True)
    unchecked: list[str] = []
    for name, raw in fields.items():
        if name not in CLAIM_FIELDS:
            continue
        current: Claim = getattr(merged, name)
        if not isinstance(raw, dict):
            unchecked.append(name)
            continue
        try:
            claim = Claim.model_validate(
                {
                    "value": raw.get("value", current.value),
                    "status": raw.get("status", current.status),
                    "source_url": raw.get("source_url") or current.source_url,
                }
            )
        except ValidationError:
            unchecked.append(name)
            continue
        setattr(merged, name, claim)
    for name in unchecked:
        note = f"Could not be checked: the {name.replace('_', ' ')} claim came back malformed."
        if note not in merged.gaps:
            merged.gaps.append(note)
    for gap in gaps:
        text = str(gap).strip()
        if text and text not in merged.gaps:
            merged.gaps.append(text)
    return merged


def _validate_one(option: Option, brief: TripBrief, llm: Any, toolbox: Any, ledger: SourceLedger) -> Option:
    pages = _gather_pages(option, toolbox, ledger)
    payload = {
        "option": json.loads(option.model_dump_json()),
        "pages": [{"url": url, "text": text[:PAGE_CHARS]} for url, text in pages.items()],
        "travellers": [t.model_dump() for t in brief.travelers],
    }
    messages = [
        {"role": "system", "content": load_prompt("validator")},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]
    try:
        reply = llm.complete(messages)
        merged = _merge(option, parse_json_reply(reply.get("content") or ""))
    except Exception as exc:
        merged = option.model_copy(deep=True)
        merged.gaps.append(f"Could not be checked against its sources ({type(exc).__name__}).")
    return enforce_sources(merged, ledger)


def validate(
    options: list[Option],
    brief: TripBrief,
    llm: Any,
    toolbox: Any,
    ledger: SourceLedger,
    on_event: Callable[[dict], None] | None = None,
) -> list[Option]:
    if not options:
        return []

    def one(option: Option) -> Option:
        try:
            checked = _validate_one(option, brief, llm, toolbox, ledger)
        except Exception as exc:  # never lose an option because its check failed
            checked = option.model_copy(deep=True)
            checked.gaps.append(f"Could not be checked against its sources ({type(exc).__name__}).")
            checked = enforce_sources(checked, ledger)
        if on_event:
            try:
                on_event({"type": "option_validated", "id": checked.id, "name": checked.name})
            except Exception:
                pass
        return checked

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        return list(pool.map(one, options))
