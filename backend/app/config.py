"""Settings loaded from the environment (and the project-root .env)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@dataclass
class Settings:
    litellm_base_url: str | None = None
    litellm_api_key: str | None = None
    model: str = "external/haiku-5-5"
    tavily_api_key: str | None = None
    trips_dir: Path = field(default_factory=lambda: Path("trips"))
    cache_dir: Path = field(default_factory=lambda: Path(".cache"))
    demo: bool = False


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    if env is None:
        load_dotenv(PROJECT_ROOT / ".env", override=False)
        env = os.environ

    def get(name: str) -> str | None:
        value = env.get(name)
        if value is None:
            return None
        value = value.strip()
        return value or None

    settings = Settings(
        litellm_base_url=get("LITELLM_BASE_URL"),
        litellm_api_key=get("LITELLM_API_KEY"),
        tavily_api_key=get("TAVILY_API_KEY"),
    )
    if get("MODEL"):
        settings.model = get("MODEL")  # type: ignore[assignment]
    if get("TRIPS_DIR"):
        settings.trips_dir = Path(get("TRIPS_DIR"))  # type: ignore[arg-type]
    if get("CACHE_DIR"):
        settings.cache_dir = Path(get("CACHE_DIR"))  # type: ignore[arg-type]
    settings.demo = (get("TRAVEL_DEMO") or "").lower() in {"1", "true", "yes"}
    return settings
