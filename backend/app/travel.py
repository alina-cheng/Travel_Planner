"""Travel time from the saved lodging to every other option in the same city (estimates, never facts)."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from .geo import haversine_km
from .models import Option, TravelInfo, Trip

log = logging.getLogger(__name__)

WALKING_MAX_KM = 1.2
MAX_WORKERS = 4


def _city_key(city: str) -> str:
    return city.strip().lower()


def _travel(lodging: Option, other: Option, toolbox: Any) -> TravelInfo | None:
    if None in (lodging.lat, lodging.lng, other.lat, other.lng):
        return None
    straight = haversine_km(lodging.lat, lodging.lng, other.lat, other.lng)
    mode = "walking" if straight <= WALKING_MAX_KM else "driving"
    try:
        out = toolbox.travel_time(lodging.lat, lodging.lng, other.lat, other.lng, mode)
    except Exception:
        log.exception("travel time lookup failed")
        return None
    if not isinstance(out, dict) or "error" in out or "minutes" not in out:
        return None
    return TravelInfo(
        from_option_id=lodging.id,
        from_name=lodging.name,
        minutes=max(1, int(out["minutes"])),
        km=float(out.get("km", round(straight, 1))),
        mode="walking" if out.get("mode") == "walking" else "driving",
        source="osrm" if out.get("source") == "osrm" else "haversine",
    )


class _Stale(Exception):
    """The stored trip changed (saved ids / options) while travel times were being computed."""


def _travel_basis(trip: Trip) -> tuple:
    """Everything the travel times depend on."""
    return (
        tuple(trip.saved),
        tuple((o.id, o.city, o.category, o.lat, o.lng) for o in trip.options),
    )


def update_trip_with_travel(store: Any, trip_id: str, mutate: Callable[[Trip], None], toolbox: Any, attempts: int = 5) -> Trip:
    """Apply ``mutate`` to the stored trip and persist it with ``travel_from_lodging`` matching the final saved ids.

    ``mutate`` must be idempotent. Travel is computed outside the store lock on a snapshot; the result is only
    written if the stored trip still has the same saved ids / options, otherwise it is recomputed (retry). After
    the last attempt it is computed under the lock so the persisted value can never be stale."""

    def compute(trip: Trip) -> None:
        try:
            update_travel_from_lodging(trip, toolbox)
        except Exception:
            log.exception("could not update travel times from the lodging")

    for _ in range(attempts):
        snap = store.get(trip_id)
        mutate(snap)
        basis = _travel_basis(snap)
        compute(snap)
        travel = {o.id: o.travel_from_lodging for o in snap.options}

        def apply(current: Trip) -> None:
            mutate(current)
            if _travel_basis(current) != basis:
                raise _Stale()
            for o in current.options:
                o.travel_from_lodging = travel.get(o.id)

        try:
            return store.update(trip_id, apply)
        except _Stale:
            continue

    def apply_locked(current: Trip) -> None:
        mutate(current)
        compute(current)

    return store.update(trip_id, apply_locked)


def update_travel_from_lodging(trip: Trip, toolbox: Any) -> Trip:
    """Set ``travel_from_lodging`` on every option from the first saved lodging in its city; clear it otherwise."""
    by_id = {o.id: o for o in trip.options}
    lodging_by_city: dict[str, Option] = {}
    for option_id in trip.saved:
        option = by_id.get(option_id)
        if option is not None and option.category == "lodging":
            lodging_by_city.setdefault(_city_key(option.city), option)

    jobs: list[tuple[Option, Option]] = []
    for option in trip.options:
        lodging = lodging_by_city.get(_city_key(option.city))
        if lodging is None or lodging.id == option.id:
            option.travel_from_lodging = None
        else:
            jobs.append((lodging, option))

    if jobs:
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            results = list(pool.map(lambda job: _travel(job[0], job[1], toolbox), jobs))
        for (_lodging, option), info in zip(jobs, results):
            option.travel_from_lodging = info
    return trip
