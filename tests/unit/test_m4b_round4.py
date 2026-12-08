"""Round-4 regressions: essentials and research do not overwrite each other; advisory gaps survive storage."""

import threading

from fastapi.testclient import TestClient

from backend.app.agent.fake import FakeLLM
from backend.app.agents.pipeline import run_research
from backend.app.deps import Deps
from backend.app.events import EventBus
from backend.app.main import create_app
from backend.app.store import TripStore
from tests.acceptance.test_m4b import batch_responder, coron_brief, toolbox

MOFA = "https://www.mofa.go.jp/j_info/visit/visa/"


def _advisories():
    return [
        {"country": "Philippines", "topic": "entry", "title": "Entry", "severity": "info",
         "detail": {"value": "visa-free for up to 90 days", "status": "confirmed", "source_url": MOFA,
                    "quote": "Canadian citizens may stay visa-free for up to 90 days."}},
        {"country": "Philippines", "topic": "holidays", "title": "Invented closure", "severity": "warning",
         "detail": {"value": "Everything closes on January 4", "status": "confirmed", "source_url": MOFA,
                    "quote": "Everything in Coron closes on January 4."}},
    ]


def test_essentials_finished_during_research_are_not_overwritten(tmp_path):
    paused = threading.Event()
    release = threading.Event()
    inner = batch_responder([[("Place A", {}), ("Place B", {}), ("Place C", {})]], essentials=_advisories())
    state = {"blocked": False}

    def respond(messages, tools):
        names = {t["function"]["name"] for t in tools or []}
        if "submit_options" in names and not state["blocked"]:
            state["blocked"] = True
            paused.set()
            release.wait(10)
        return inner(messages, tools)

    deps = Deps(store=TripStore(tmp_path / "trips"), llm=FakeLLM(respond), toolbox=toolbox(), events=EventBus())
    trip = deps.store.create(title="t")
    trip.brief = coron_brief()
    deps.store.save(trip)
    client = TestClient(create_app(deps))

    snapshot = deps.store.get(trip.id)
    worker = threading.Thread(target=run_research, args=(snapshot, deps, ["activities"]), daemon=True)
    worker.start()
    try:
        assert paused.wait(10)
        response = client.post(f"/api/trips/{trip.id}/essentials?wait=true")
        assert response.status_code == 200
        body = response.json()["essentials"]
        invented = next(a for a in body if a["title"] == "Invented closure")
        assert invented["detail"]["status"] == "unverified"
        assert invented["gaps"] and any("quote" in g for g in invented["gaps"])  # the reason is returned
    finally:
        release.set()
    worker.join(30)
    assert not worker.is_alive()

    stored = deps.store.get(trip.id)
    assert len(stored.essentials) == 2 and stored.options  # both results survive
    kept = next(a for a in stored.essentials if a.title == "Invented closure")
    assert kept.gaps and any("quote" in g for g in kept.gaps)  # and so does the reason
