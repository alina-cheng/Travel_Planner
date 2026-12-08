"""JSON-file trip store: one file per trip."""

from __future__ import annotations

import os
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path

from .models import Trip

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class TripStore:
    def __init__(self, root: Path | str):
        self.root = Path(root)
        self._lock = threading.RLock()

    def _path(self, trip_id: str) -> Path:
        if not isinstance(trip_id, str) or not _ID_RE.match(trip_id):
            raise ValueError(f"invalid trip id: {trip_id!r}")
        return self.root / f"{trip_id}.json"

    def create(self, title: str = "", form: dict | None = None) -> Trip:
        trip = Trip(id=uuid.uuid4().hex[:12], created_at=datetime.now(), title=title, form=dict(form or {}))
        self.save(trip)
        return trip

    def get(self, trip_id: str) -> Trip:
        path = self._path(trip_id)
        with self._lock:
            try:
                text = path.read_text(encoding="utf-8")
            except FileNotFoundError:
                raise KeyError(trip_id) from None
        return Trip.model_validate_json(text)

    def save(self, trip: Trip) -> None:
        path = self._path(trip.id)
        data = trip.model_dump_json(indent=2)
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f".{trip.id}.{uuid.uuid4().hex[:8]}.tmp")
            try:
                tmp.write_text(data, encoding="utf-8")
                os.replace(tmp, path)
            finally:
                if tmp.exists():
                    tmp.unlink()

    def update(self, trip_id: str, mutate) -> Trip:
        """Atomically read the stored trip, apply ``mutate(trip)`` and save it, so concurrent writers
        of different fields do not overwrite each other. Returns the saved trip."""
        with self._lock:
            trip = self.get(trip_id)
            mutate(trip)
            self.save(trip)
            return trip

    def list(self) -> list[Trip]:
        with self._lock:
            if not self.root.is_dir():
                return []
            trips = []
            for path in self.root.glob("*.json"):
                try:
                    trips.append(Trip.model_validate_json(path.read_text(encoding="utf-8")))
                except (ValueError, OSError):
                    continue
        trips.sort(key=lambda t: t.created_at, reverse=True)
        return trips
