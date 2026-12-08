"""The validator: open an option's sources, have the model check its claims against them, then let code decide.

The model proposes values with verbatim quotes; ``verify_option`` (deterministic) sets every status.
Budget per option: at most 3 fetch attempts in total (failed ones count) and 1 search: up to 2 claim/source
pages, then one field-specific search whose results fill the remaining attempts.
"""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from pydantic import ValidationError

from ..agent.hooks import SourceLedger
from ..agent.loop import parse_json_reply
from ..models import Claim, Option, TripBrief
from .evidence import registrable_domain, short_name, verify_option
from .prompts import load_prompt

CLAIM_FIELDS = ("price", "hours", "age_restriction", "accessibility", "address", "duration")
MAX_NEW_FETCHES = 2  # claim/source pages opened per option
MAX_FETCHES = 3  # every fetch attempt per option, including search results
MAX_SEARCHES = 1
MAX_PAGES_SHOWN = 4
PAGE_CHARS = 4000
MAX_WORKERS = 8


def _unconfirmed(option: Option) -> list[str]:
    """Names of claims that have a value but are not confirmed yet."""
    return [n for n in CLAIM_FIELDS if (getattr(option, n).value or "").strip() and getattr(option, n).status != "confirmed"]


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


def _fetch(url: str, toolbox: Any, ledger: SourceLedger) -> str | None:
    try:
        out = toolbox.fetch_page(url)
    except Exception:
        return None
    if not isinstance(out, dict) or out.get("error"):
        return None
    text = out.get("text") or ""
    ledger.record_fetch(url, text)
    final = out.get("final_url")
    if isinstance(final, str) and final:
        ledger.record_fetch(final, text)
    return text


def search_query(option: Option) -> str | None:
    """The one cross-check search the validator runs for this option (None when every claim is confirmed)."""
    unconfirmed = _unconfirmed(option)
    if not unconfirmed:
        return None
    return f"{short_name(option.name)} {unconfirmed[0].replace('_', ' ')} {option.city}".strip()


def warm_searches(options: list[Option], toolbox: Any) -> None:
    """Start the validator's cross-check searches in the background so they overlap the next research batch.

    Results land in the toolbox cache; the validator's own search is then served from it.
    """

    def run(query: str) -> None:
        try:
            toolbox.web_search(query)
        except Exception:
            pass

    for query in {q for q in (search_query(o) for o in options) if q}:
        threading.Thread(target=run, args=(query,), daemon=True).start()


def _gather_pages(option: Option, toolbox: Any, ledger: SourceLedger, checked: Option | None = None) -> dict[str, str]:
    """Open the pages the model will check against. Every fetch attempt, failed or not, counts toward
    MAX_FETCHES; pages already opened earlier are free. Claim URLs and sources come first (at most
    MAX_NEW_FETCHES attempts); then one field-specific search supplies independent pages."""
    pages: dict[str, str] = {}
    attempts = 0

    def show(url: str, text: str) -> None:
        if len(pages) < MAX_PAGES_SHOWN:
            pages[url] = text

    for url in _candidate_urls(option):
        if ledger.fetched(url):
            show(url, ledger.page_text(url) or "")
            continue
        if attempts >= MAX_NEW_FETCHES:
            continue
        attempts += 1
        text = _fetch(url, toolbox, ledger)
        if text is not None:
            show(url, text)

    if not _unconfirmed(checked or option) or attempts >= MAX_FETCHES:
        return pages

    # One search for the first claim that is still not confirmed, to find an independent page.
    query = search_query(checked or option)
    if query is None:
        return pages
    try:
        found = toolbox.web_search(query)
    except Exception:
        found = {}
    results = found.get("results") if isinstance(found, dict) else None
    urls: list[str] = []
    for item in results or []:
        url = item.get("url") if isinstance(item, dict) else None
        if not isinstance(url, str) or not url:
            continue
        ledger.record_seen(url, str(item.get("snippet") or ""))
        if url not in urls:
            urls.append(url)
    opened = {registrable_domain(u) for u in pages}
    # prefer a domain we have not read yet: agreement from the same site is not independent
    urls.sort(key=lambda u: registrable_domain(u) in opened)
    for url in urls:
        if attempts >= MAX_FETCHES:
            break
        if ledger.fetched(url):
            continue
        attempts += 1
        text = _fetch(url, toolbox, ledger)
        if text is not None:
            show(url, text)
            break
    return pages


def _str_list(value: Any) -> list[str] | None:
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return value
    return None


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
        value = raw.get("value", current.value)
        source = raw.get("source_url") or current.source_url
        if "quote" in raw:
            quote = raw.get("quote")
        else:
            quote = current.quote if (value == current.value and source == current.source_url) else None
        corroborated = _str_list(raw.get("corroborated_by")) if "corroborated_by" in raw else current.corroborated_by
        try:
            claim = Claim.model_validate(
                {
                    "value": value,
                    "status": raw.get("status", current.status),
                    "source_url": source,
                    "quote": quote,
                    "basis": raw.get("basis", current.basis),
                    "corroborated_by": corroborated if corroborated is not None else [],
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
    checked = verify_option(option, ledger)
    if not _unconfirmed(checked):
        return checked  # every stated fact is already confirmed by code
    pages = _gather_pages(option, toolbox, ledger, checked)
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
    return verify_option(merged, ledger)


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
            checked = verify_option(checked, ledger)
        if on_event:
            try:
                on_event({"type": "option_validated", "id": checked.id, "name": checked.name})
            except Exception:
                pass
        return checked

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        return list(pool.map(one, options))
