from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .agent.llm import LLM
from .config import Settings
from .store import TripStore


@dataclass
class Deps:
    store: TripStore
    llm: LLM
    toolbox: Any = None
    events: Any = None
    settings: Settings | None = None
