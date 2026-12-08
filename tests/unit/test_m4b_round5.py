"""Round-5 regressions: persisted travel times always match the saved ids stored by the final commit."""

import threading

from fastapi.testclient import TestClient

from backend.app.agent.fake import FakeLLM
from backend.app.agents.pipeline import run_research
from backend.app.deps import Deps
from backend.app.events import EventBus
from backend.app.main import create_app
from backend.app.models import Option
from backend.app.store import TripStore
from tests.acceptance.test_m4b import batch_responder, coron_brief, toolbox


def _setup(tmp_path, saved):
    paused = threading.Event()
    release = threading.Event()
    inner = batch_responder([[("Place A", {}), ("Place B", {}), ("Place C", {})]])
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
    trip.options = [
        Option(id="lodge-1", city="Coron", category="lodging", name="Hotel One", lat=11.99, lng=120.2),
        Option(id="lodge-2", city="Coron", category="lodging", name="Hotel Two", lat=12.02, lng=120.22),
    ]
    trip.saved = list(saved)
    deps.store.save(trip)
    return deps, trip, paused, release


def _run_with_change(deps, trip, paused, release, change):
    client = TestClient(create_app(deps))
    snapshot = deps.store.get(trip.id)
    worker = threading.Thread(target=run_research, args=(snapshot, deps, ["activities"]), daemon=True)
    worker.start()
    try:
        assert paused.wait(10)
        change(client)
    finally:
        release.set()
    worker.join(30)
    assert not worker.is_alive()
    return deps.store.get(trip.id)


def test_saving_a_lodging_during_research_keeps_travel_times(tmp_path):
    deps, trip, paused, release = _setup(tmp_path, saved=[])

    def change(client):
        r = client.post(f"/api/trips/{trip.id}/saved", json={"option_id": "lodge-1", "saved": True})
        assert r.status_code == 200

    stored = _run_with_change(deps, trip, paused, release, change)
    assert stored.saved == ["lodge-1"]
    activities = [o for o in stored.options if o.category == "activities"]
    assert activities
    assert all(o.travel_from_lodging and o.travel_from_lodging.from_option_id == "lodge-1" for o in activities)
    other = next(o for o in stored.options if o.id == "lodge-2")
    assert other.travel_from_lodging and other.travel_from_lodging.from_option_id == "lodge-1"
    assert next(o for o in stored.options if o.id == "lodge-1").travel_from_lodging is None


def test_unsaving_a_lodging_during_research_clears_travel_times(tmp_path):
    deps, trip, paused, release = _setup(tmp_path, saved=["lodge-1"])

    def change(client):
        r = client.post(f"/api/trips/{trip.id}/saved", json={"option_id": "lodge-1", "saved": False})
        assert r.status_code == 200

    stored = _run_with_change(deps, trip, paused, release, change)
    assert stored.saved == []
    assert stored.options
    assert all(o.travel_from_lodging is None for o in stored.options)
