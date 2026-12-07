"""A thread-safe JSON cache: a memory layer, optionally backed by one file per key on disk."""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any


class Cache:
    """Store JSON-serialisable values under string keys.

    ``folder=None`` keeps values in memory only. Otherwise each value is also written to
    ``<folder>/<sha256(key)>.json`` (the folder is created on demand) and read back from there
    by a fresh Cache pointing at the same folder.
    """

    def __init__(self, folder: Path | None):
        self.folder = Path(folder) if folder is not None else None
        self._mem: dict[str, str] = {}
        self._lock = threading.RLock()

    def _path(self, key: str) -> Path:
        assert self.folder is not None
        return self.folder / (hashlib.sha256(key.encode("utf-8")).hexdigest() + ".json")

    def get(self, key: str) -> Any | None:
        """Return the cached value, or None when the key is absent."""
        with self._lock:
            raw = self._mem.get(key)
            if raw is None and self.folder is not None:
                try:
                    candidate = self._path(key).read_text(encoding="utf-8")
                    json.loads(candidate)  # ignore corrupt files
                except (OSError, ValueError):
                    candidate = None
                if candidate is not None:
                    raw = candidate
                    self._mem[key] = raw
            if raw is None:
                return None
            return json.loads(raw)

    def set(self, key: str, value: Any) -> None:
        raw = json.dumps(value)  # raises TypeError for non-serialisable values
        with self._lock:
            self._mem[key] = raw
            if self.folder is not None:
                try:
                    self.folder.mkdir(parents=True, exist_ok=True)
                    path = self._path(key)
                    tmp = path.with_name(path.name + ".tmp")
                    tmp.write_text(raw, encoding="utf-8")
                    tmp.replace(path)
                except OSError:
                    pass  # the memory layer still holds the value
