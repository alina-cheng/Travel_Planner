"""Scripted LLM for offline tests, plus the tool_call message helper."""

from __future__ import annotations

import copy
import itertools
import json
import threading
from typing import Any, Callable

_ids = itertools.count(1)
_ids_lock = threading.Lock()


def tool_call(name: str, args: dict, id: str | None = None) -> dict:
    if id is None:
        with _ids_lock:
            id = f"call_{next(_ids)}"
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
        ],
    }


class FakeLLM:
    def __init__(self, script: list | Callable[[list[dict], list[dict] | None], Any]):
        self._script = script
        self._index = 0
        self._lock = threading.Lock()
        self.calls: list[tuple[list[dict], list[dict] | None]] = []

    def complete(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        with self._lock:
            self.calls.append((copy.deepcopy(messages), copy.deepcopy(tools)))
            if callable(self._script):
                reply = self._script(copy.deepcopy(messages), tools)
            else:
                if self._index >= len(self._script):
                    raise AssertionError("FakeLLM script exhausted")
                reply = self._script[self._index]
                self._index += 1
        if isinstance(reply, str):
            return {"role": "assistant", "content": reply}
        return copy.deepcopy(reply)
