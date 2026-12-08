"""Hooks: URL normalisation, the source ledger, source enforcement, call caps."""

from __future__ import annotations

import json
import threading
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ..models import Claim, Option


def normalize_url(url: str) -> str:
    url = (url or "").strip()
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    path = parts.path
    if path.endswith("/") and path != "/":
        path = path.rstrip("/") or "/"
    if not path:
        path = "/"
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not k.lower().startswith("utm_")])
    return urlunsplit((scheme, netloc, path, query, ""))


class SourceLedger:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pages: dict[str, str] = {}
        self._seen: dict[str, str] = {}

    def record_fetch(self, url: str, text: str) -> None:
        key = normalize_url(url)
        with self._lock:
            self._pages[key] = text or ""

    def record_seen(self, url: str, snippet: str = "") -> None:
        key = normalize_url(url)
        with self._lock:
            if key not in self._seen or snippet:
                self._seen[key] = snippet or self._seen.get(key, "")

    def fetched(self, url: str) -> bool:
        with self._lock:
            return normalize_url(url) in self._pages

    def seen(self, url: str) -> bool:
        key = normalize_url(url)
        with self._lock:
            return key in self._pages or key in self._seen

    def page_text(self, url: str) -> str | None:
        with self._lock:
            return self._pages.get(normalize_url(url))

    def fetched_urls(self) -> list[str]:
        with self._lock:
            return sorted(self._pages)

    def urls(self) -> list[str]:
        with self._lock:
            return sorted(set(self._pages) | set(self._seen))


def _as_dict(result: Any) -> dict | None:
    if isinstance(result, dict):
        return result
    if isinstance(result, str):
        try:
            value = json.loads(result)
        except ValueError:
            return None
        return value if isinstance(value, dict) else None
    return None


def ledger_hook(ledger: SourceLedger):
    def hook(agent: str, tool: str, args: dict, result: Any) -> None:
        data = _as_dict(result)
        if data is None:
            return
        if tool == "fetch_page":
            if data.get("error"):
                return
            text = data.get("text") or ""
            urls = [args.get("url"), data.get("final_url")]
            for url in urls:
                if isinstance(url, str) and url:
                    ledger.record_fetch(url, text)
        elif tool == "web_search":
            for item in data.get("results") or []:
                if isinstance(item, dict) and isinstance(item.get("url"), str) and item["url"]:
                    ledger.record_seen(item["url"], item.get("snippet") or "")

    return hook


_CLAIM_FIELDS = ("price", "hours", "age_restriction", "accessibility", "address", "duration")


def enforce_sources(option: Option, ledger: SourceLedger) -> Option:
    fixed = option.model_copy(deep=True)
    gaps = list(fixed.gaps)

    kept = []
    for url in fixed.sources:
        if ledger.seen(url):
            kept.append(url)
        else:
            gaps.append(f"dropped source never seen in research: {url}")
    fixed.sources = kept

    for name in _CLAIM_FIELDS:
        claim: Claim = getattr(fixed, name)
        if claim.source_url and not ledger.seen(claim.source_url):
            gaps.append(f"{name}: source {claim.source_url} was never seen in research")
            claim = claim.model_copy(update={"source_url": None})
        if claim.status == "confirmed" and (not claim.source_url or not ledger.fetched(claim.source_url)):
            reason = "no source" if not claim.source_url else f"source {claim.source_url} was never opened"
            gaps.append(f"{name}: claimed confirmed but {reason}; downgraded to unverified")
            claim = claim.model_copy(update={"status": "unverified"})
        setattr(fixed, name, claim)

    fixed.gaps = gaps
    return fixed


class CallCap:
    def __init__(self, limits: dict[str, int], default: int | None = None):
        self.limits = dict(limits)
        self.default = default
        self._counts: dict[tuple[str, str], int] = {}
        self._lock = threading.Lock()

    def __call__(self, agent: str, tool: str, args: dict) -> str | None:
        limit = self.limits.get(tool, self.default)
        if limit is None:
            return None
        with self._lock:
            key = (agent, tool)
            count = self._counts.get(key, 0)
            if count >= limit:
                return f"refused: {tool} call limit ({limit}) reached; use what you have"
            self._counts[key] = count + 1
        return None
