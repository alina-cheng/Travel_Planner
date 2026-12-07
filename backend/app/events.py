"""In-process, thread-safe event bus with per-trip sequence numbers."""

from __future__ import annotations

import threading
import time
from datetime import datetime


class EventBus:
    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._events: dict[str, list[dict]] = {}

    def publish(self, trip_id: str, event: dict) -> dict:
        with self._cond:
            events = self._events.setdefault(trip_id, [])
            stored = dict(event)
            stored["seq"] = len(events) + 1
            stored["time"] = datetime.now().isoformat()
            events.append(stored)
            self._cond.notify_all()
            return dict(stored)

    def history(self, trip_id: str, after: int = 0) -> list[dict]:
        with self._cond:
            return [dict(e) for e in self._events.get(trip_id, []) if e["seq"] > after]

    def wait(self, trip_id: str, after: int, timeout: float) -> list[dict]:
        deadline = time.monotonic() + max(0.0, timeout)
        with self._cond:
            while True:
                events = self._events.get(trip_id, [])
                if len(events) > after:
                    return [dict(e) for e in events if e["seq"] > after]
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return []
                self._cond.wait(remaining)
