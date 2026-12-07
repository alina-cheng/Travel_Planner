"""FastAPI application factory."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .agent.llm import LiteLLMClient
from .api.trips import router as trips_router
from .api.workspace import router as workspace_router
from .config import load_settings
from .deps import Deps
from .events import EventBus
from .store import TripStore
from .tools import Cache, Toolbox


def build_deps() -> Deps:
    settings = load_settings()
    return Deps(
        store=TripStore(settings.trips_dir),
        llm=LiteLLMClient(settings.litellm_base_url, settings.litellm_api_key, settings.model),
        toolbox=Toolbox(settings.tavily_api_key, cache=Cache(settings.cache_dir / "tools")),
        settings=settings,
    )


def create_app(deps: Deps | None = None) -> FastAPI:
    if deps is None:
        deps = build_deps()
    app = FastAPI(title="Travel planner")
    if deps.events is None:
        deps.events = EventBus()
    app.state.deps = deps
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True}

    app.include_router(trips_router)
    app.include_router(workspace_router)

    return app


app = create_app()
