"""Research tools for the agents: web search, page fetch, geocoding and travel time.

Every public method returns a JSON-serialisable dict and never raises: failures come back as
``{"error": "..."}``. Successful results are cached by (method, arguments).
"""

from __future__ import annotations

import ipaddress
import json
import math
import threading
import time
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup

from ..agent.loop import Tool
from .cache import Cache

TAVILY_URL = "https://api.tavily.com/search"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
PHOTON_URL = "https://photon.komoot.io/api/"
FRANKFURTER_URL = "https://api.frankfurter.app/latest"
OSRM_URL = "https://router.project-osrm.org/route/v1/driving/{coords}"
DEFAULT_USER_AGENT = "TravelPlanner/0.1 (CSE 490 course project)"

SAFE_CONTENT_TYPES = ("text/html", "application/xhtml+xml", "text/plain")
DROP_TAGS = ("script", "style", "noscript", "nav", "footer", "header", "svg")
REDIRECT_CODES = (301, 302, 303, 307, 308)
MAX_REDIRECTS = 5
NOMINATIM_MIN_INTERVAL = 1.0  # seconds between Nominatim requests
SPEED_KMH = {"driving": 35.0, "walking": 4.5}
DETOUR_FACTOR = 1.3
EARTH_RADIUS_KM = 6371.0


def _clean(text: str) -> str:
    return " ".join(text.split())


def _unsafe_reason(url: str) -> str | None:
    """Return why a URL must not be fetched, or None if it may be fetched."""
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        return f"invalid URL ({exc})"
    if parts.scheme.lower() not in ("http", "https"):
        return f"unsupported scheme {parts.scheme!r}"
    host = (parts.hostname or "").lower()
    if not host:
        return "URL has no host"
    if host == "localhost" or host.endswith(".localhost"):
        return "localhost is not allowed"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None  # a host name, not a literal IP address
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
        return f"address {host} is not a public address"
    return None


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = p2 - p1
    dlam = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlam / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def _describe(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


class Toolbox:
    def __init__(
        self,
        tavily_api_key: str | None,
        http: httpx.Client | None = None,
        cache: Cache | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Any] = time.sleep,
        user_agent: str = DEFAULT_USER_AGENT,
    ):
        self.tavily_api_key = tavily_api_key or None
        self.http = http if http is not None else httpx.Client(follow_redirects=True, timeout=20)
        self.cache = cache if cache is not None else Cache(None)
        self._clock = clock
        self._sleep = sleep
        self.user_agent = user_agent
        self._nominatim_lock = threading.Lock()
        self._last_nominatim: float | None = None

    # ------------------------------------------------------------ plumbing

    def _headers(self, accept: str | None = None) -> dict[str, str]:
        headers = {"User-Agent": self.user_agent}
        if accept:
            headers["Accept"] = accept
        return headers

    def _call(self, method: str, args: dict, compute: Callable[[], tuple[dict, bool]]) -> dict:
        """Serve from cache when possible; otherwise compute and cache successes only."""
        key = json.dumps({"method": method, "args": args}, sort_keys=True, default=str)
        try:
            hit = self.cache.get(key)
            if hit is not None:
                return hit
            out, store = compute()
        except Exception as exc:  # every network or parse failure becomes an error dict
            return {"error": _describe(exc)}
        if store and "error" not in out:
            try:
                self.cache.set(key, out)
            except Exception:
                pass
        return out

    def _await_nominatim_slot(self) -> None:
        """Wait until a Nominatim request may be sent, and record the dispatch time.

        Must be called with ``self._nominatim_lock`` held, and the lock must stay held until the
        request has been dispatched, so that no other thread can slip a request in between.
        """
        now = self._clock()
        if self._last_nominatim is not None:
            wait = NOMINATIM_MIN_INTERVAL - (now - self._last_nominatim)
            if wait > 0:
                self._sleep(wait)
                now = self._clock()
        self._last_nominatim = now

    # -------------------------------------------------------------- search

    def web_search(self, query: str, max_results: int = 5) -> dict:
        """Search the web (Tavily). Returns {"results": [{title, url, snippet}]}."""
        if not self.tavily_api_key:
            return {"error": "TAVILY_API_KEY is not set"}
        try:
            n = max(1, min(10, int(max_results)))
        except (TypeError, ValueError):
            return {"error": "max_results must be an integer"}
        return self._call("web_search", {"query": query, "max_results": n}, lambda: self._search(query, n))

    def _search(self, query: str, n: int) -> tuple[dict, bool]:
        resp = self.http.post(
            TAVILY_URL,
            json={"query": query, "max_results": n, "search_depth": "basic"},
            headers={"Authorization": f"Bearer {self.tavily_api_key}", "User-Agent": self.user_agent},
        )
        if resp.status_code >= 400:
            return {"error": f"HTTP {resp.status_code}", "status": resp.status_code}, False
        data = resp.json()
        results = []
        for item in data.get("results") or []:
            results.append(
                {
                    "title": str(item.get("title") or ""),
                    "url": str(item.get("url") or ""),
                    "snippet": str(item.get("content") or "")[:500],
                }
            )
        return {"results": results}, True

    # --------------------------------------------------------------- fetch

    def fetch_page(self, url: str, max_chars: int = 8000) -> dict:
        """Fetch a public web page and return its readable text."""
        try:
            limit = max(1, int(max_chars))
        except (TypeError, ValueError):
            return {"error": "max_chars must be an integer"}
        return self._call("fetch_page", {"url": url, "max_chars": limit}, lambda: self._fetch(url, limit))

    def _fetch(self, url: str, max_chars: int) -> tuple[dict, bool]:
        accept = "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5"
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            reason = _unsafe_reason(current)
            if reason is not None:
                return {"error": f"refused: {reason}"}, False
            # Redirects are followed by hand so that every hop is checked against the safety rules.
            resp = self.http.get(current, headers=self._headers(accept), follow_redirects=False)
            location = resp.headers.get("location")
            if resp.status_code in REDIRECT_CODES and location:
                current = str(httpx.URL(current).join(location))
                continue
            break
        else:
            return {"error": "too many redirects"}, False

        code = resp.status_code
        if code >= 400:
            return {"error": f"HTTP {code}", "status": code}, False
        ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype not in SAFE_CONTENT_TYPES:
            return {"error": f"unsupported content type {ctype or 'unknown'}"}, False

        if ctype == "text/plain":
            title = ""
            text = resp.text
        else:
            soup = BeautifulSoup(resp.text, "html.parser")
            title = _clean(soup.title.get_text()) if soup.title else ""
            for tag in soup(list(DROP_TAGS)):
                tag.decompose()
            text = soup.get_text(" ")
        out = {"url": url, "final_url": str(resp.url), "status": code, "title": title, "text": _clean(text)[:max_chars]}
        return out, True

    # ------------------------------------------------------------- geocode

    def geocode(self, query: str) -> dict:
        """Look up a place name (OpenStreetMap Nominatim, at most one request per second)."""
        return self._call("geocode", {"query": query}, lambda: self._geocode(query))

    def _geocode(self, query: str) -> tuple[dict, bool]:
        try:
            found = self._nominatim(query)
        except Exception:
            found = None
        if found is None:
            try:
                found = self._photon(query)
            except Exception:
                found = None
        if found is None:
            return {"error": "not found"}, False
        return found, True

    def _nominatim(self, query: str) -> dict | None:
        # The lock covers waiting, timestamping and the request itself, so requests never overlap
        # closer than one second apart even when several threads call geocode at once.
        with self._nominatim_lock:
            self._await_nominatim_slot()
            resp = self.http.get(
                NOMINATIM_URL,
                params={"q": query, "format": "jsonv2", "limit": 1},
                headers=self._headers("application/json"),
            )
        if resp.status_code >= 400:
            return None
        data = resp.json()
        if not data:
            return None
        hit = data[0]
        return {
            "lat": float(hit["lat"]),
            "lng": float(hit["lon"]),
            "display_name": str(hit.get("display_name") or ""),
            "source": "nominatim",
        }

    def _photon(self, query: str) -> dict | None:
        resp = self.http.get(
            PHOTON_URL,
            params={"q": query, "limit": 1},
            headers=self._headers("application/json"),
        )
        if resp.status_code >= 400:
            return None
        features = resp.json().get("features") or []
        if not features:
            return None
        feature = features[0]
        lng, lat = feature["geometry"]["coordinates"][:2]
        props = feature.get("properties") or {}
        label = ", ".join(str(props[k]) for k in ("name", "city", "country") if props.get(k))
        return {"lat": float(lat), "lng": float(lng), "display_name": label or query, "source": "photon"}

    # -------------------------------------------------------- travel time

    def travel_time(self, from_lat: float, from_lng: float, to_lat: float, to_lng: float, mode: str = "driving") -> dict:
        """Estimate travel between two points. Always marked as an estimate."""
        if mode not in SPEED_KMH:
            return {"error": f"unsupported mode {mode!r}; use 'driving' or 'walking'"}
        args = {"from_lat": from_lat, "from_lng": from_lng, "to_lat": to_lat, "to_lng": to_lng, "mode": mode}
        return self._call("travel_time", args, lambda: self._travel(from_lat, from_lng, to_lat, to_lng, mode))

    def _travel(self, from_lat: float, from_lng: float, to_lat: float, to_lng: float, mode: str) -> tuple[dict, bool]:
        if mode == "driving":
            routed = self._osrm(from_lat, from_lng, to_lat, to_lng)
            if routed is not None:
                return routed, True
            # OSRM failed: the haversine estimate is a successful answer and is cached like any other.
            return self._estimate(from_lat, from_lng, to_lat, to_lng, mode), True
        return self._estimate(from_lat, from_lng, to_lat, to_lng, mode), True

    def _osrm(self, from_lat: float, from_lng: float, to_lat: float, to_lng: float) -> dict | None:
        """Return the OSRM route, or None on any failure."""
        try:
            coords = f"{from_lng},{from_lat};{to_lng},{to_lat}"
            resp = self.http.get(
                OSRM_URL.format(coords=coords),
                params={"overview": "false"},
                headers=self._headers("application/json"),
            )
            if resp.status_code >= 400:
                return None
            data = resp.json()
            if data.get("code") != "Ok":
                return None
            route = data["routes"][0]
            return {
                "minutes": round(float(route["duration"]) / 60),
                "km": round(float(route["distance"]) / 1000, 1),
                "mode": "driving",
                "source": "osrm",
                "status": "estimated",
            }
        except Exception:
            return None

    @staticmethod
    def _estimate(from_lat: float, from_lng: float, to_lat: float, to_lng: float, mode: str) -> dict:
        km = _haversine_km(from_lat, from_lng, to_lat, to_lng) * DETOUR_FACTOR
        minutes = max(1, round(km / SPEED_KMH[mode] * 60))
        return {
            "minutes": int(minutes),
            "km": round(km, 1),
            "mode": mode,
            "source": "haversine",
            "status": "estimated",
        }

    # ------------------------------------------------------------ exchange

    def fx_rate(self, base: str, quote: str = "USD") -> dict:
        """Exchange rate base -> quote from the European Central Bank's reference rates (frankfurter.app).

        Returns {"rate", "date", "source"} or {"error"}; successful answers are cached."""
        base, quote = str(base or "").strip().upper(), str(quote or "").strip().upper()
        if not base or not quote:
            return {"error": "base and quote currencies are required"}
        if base == quote:
            return {"rate": 1.0, "date": None, "source": "same currency"}
        return self._call("fx_rate", {"base": base, "quote": quote}, lambda: self._fx(base, quote))

    def _fx(self, base: str, quote: str) -> tuple[dict, bool]:
        resp = self.http.get(
            FRANKFURTER_URL,
            params={"from": base, "to": quote},
            headers=self._headers("application/json"),
        )
        if resp.status_code >= 400:
            return {"error": f"HTTP {resp.status_code}", "status": resp.status_code}, False
        data = resp.json()
        rate = (data.get("rates") or {}).get(quote)
        if not isinstance(rate, (int, float)) or rate <= 0:
            return {"error": f"no {base} to {quote} rate"}, False
        return {"rate": float(rate), "date": data.get("date"), "source": "frankfurter.app (European Central Bank rates)"}, True

    # ---------------------------------------------------------- agent tools

    def as_tools(self, include: list[str] | None = None) -> list[Tool]:
        """Wrap the research tools for the agent loop, optionally keeping only ``include``, in that order."""
        specs = {
            "web_search": Tool(
                name="web_search",
                description=(
                    "Search the web for current information (prices, opening hours, rules, reviews). "
                    "Returns a list of results with title, url and a short snippet. Use specific queries "
                    "that include the place name and the year or 'official' when useful."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "The search query."},
                        "max_results": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 10,
                            "description": "How many results to return (1-10, default 5).",
                        },
                    },
                    "required": ["query"],
                },
                fn=self.web_search,
            ),
            "fetch_page": Tool(
                name="fetch_page",
                description=(
                    "Open a public web page (http or https) and return its readable text and title. "
                    "Use it on a promising search result to confirm a fact. Returns an error for pages that "
                    "cannot be read, such as PDFs or private addresses."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "The full http(s) URL to open."},
                        "max_chars": {
                            "type": "integer",
                            "minimum": 1,
                            "description": "Maximum characters of text to return (default 8000).",
                        },
                    },
                    "required": ["url"],
                },
                fn=self.fetch_page,
            ),
            "geocode": Tool(
                name="geocode",
                description=(
                    "Find the latitude and longitude of a place by name, e.g. 'Coron, Palawan, Philippines'. "
                    "Returns lat, lng and the matched display name, or an error if nothing matches."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "The place name, ideally with city and country."},
                    },
                    "required": ["query"],
                },
                fn=self.geocode,
            ),
            "travel_time": Tool(
                name="travel_time",
                description=(
                    "Estimate the travel time and distance between two coordinates (from geocode). "
                    "Driving uses a road router with a straight-line fallback; walking is a straight-line estimate. "
                    "Results are always estimates."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "from_lat": {"type": "number", "description": "Latitude of the start point."},
                        "from_lng": {"type": "number", "description": "Longitude of the start point."},
                        "to_lat": {"type": "number", "description": "Latitude of the destination."},
                        "to_lng": {"type": "number", "description": "Longitude of the destination."},
                        "mode": {
                            "type": "string",
                            "enum": ["driving", "walking"],
                            "description": "How the traveller moves (default driving).",
                        },
                    },
                    "required": ["from_lat", "from_lng", "to_lat", "to_lng"],
                },
                fn=self.travel_time,
            ),
        }
        names = list(specs) if include is None else list(include)
        unknown = [n for n in names if n not in specs]
        if unknown:
            raise ValueError(f"unknown tool(s): {', '.join(unknown)}")
        return [specs[n] for n in names]
