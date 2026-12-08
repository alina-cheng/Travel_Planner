"""M3 acceptance: interviewer + conflict detection, planner, parallel researchers, validator, trip API + events.

The LLM is a FakeLLM and HTTP is an httpx.MockTransport: no network, no keys.
"""

import hashlib
import json
import threading
import time
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.agent.fake import FakeLLM, tool_call
from backend.app.agent.hooks import SourceLedger
from backend.app.agents.conflicts import detect_conflicts
from backend.app.agents.interviewer import interview
from backend.app.agents.pipeline import run_research
from backend.app.agents.planner import plan_tasks
from backend.app.agents.researcher import research
from backend.app.agents.validator import validate
from backend.app.deps import Deps
from backend.app.events import EventBus
from backend.app.main import create_app
from backend.app.models import Answer, Claim, Option, Stop, Traveler, TripBrief
from backend.app.store import TripStore
from backend.app.tools import Cache, Toolbox

S1_STOPS = [
    Stop(city="Bali", country="Indonesia", nights=1),
    Stop(city="El Nido", country="Philippines", nights=2),
    Stop(city="Coron", country="Philippines", nights=2),
    Stop(city="Moalboal", country="Philippines", nights=1),
]


def s1_brief(**overrides):
    data = dict(
        travelers=[Traveler(age=18), Traveler(age=18)],
        origin="Vancouver",
        stops=S1_STOPS,
        start_date=date(2027, 1, 1),
        end_date=date(2027, 1, 7),
        interests=["adventure", "social", "local food", "markets", "nature"],
    )
    data.update(overrides)
    return TripBrief(**data)


# ------------------------------------------------------------- conflicts


def test_detects_multi_country_trip_naming_the_countries():
    conflicts = detect_conflicts(s1_brief())
    text = " ".join(c.issue + " " + c.suggestion for c in conflicts)
    assert "Indonesia" in text and "Philippines" in text and "Bali" in text
    assert all(c.severity in {"info", "warning", "blocker"} for c in conflicts)


def test_detects_too_many_stops_for_the_days():
    conflicts = detect_conflicts(s1_brief())
    assert any("4 stops" in c.issue and "7 days" in c.issue for c in conflicts)


def test_detects_bad_dates_and_long_trips():
    backwards = detect_conflicts(s1_brief(start_date=date(2027, 1, 7), end_date=date(2027, 1, 1)))
    assert any(c.severity == "blocker" for c in backwards)
    long = detect_conflicts(TripBrief(stops=[Stop(city="Lima", country="Peru")], start_date=date(2027, 5, 1), end_date=date(2027, 5, 20)))
    assert any("20 days" in c.issue for c in long)


def test_simple_trip_has_no_warnings():
    brief = TripBrief(
        travelers=[Traveler(age=42), Traveler(age=11)],
        stops=[Stop(city="Tokyo", country="Japan", nights=6)],
        start_date=date(2027, 3, 27),
        end_date=date(2027, 4, 2),
    )
    assert [c for c in detect_conflicts(brief) if c.severity != "info"] == []


def test_minors_travelling_alone_are_flagged():
    brief = TripBrief(travelers=[Traveler(age=16)], stops=[Stop(city="Paris", country="France")], start_date=date(2027, 6, 1), end_date=date(2027, 6, 3))
    assert detect_conflicts(brief)


# ------------------------------------------------------------- interviewer

S1_FORM = {
    "destinations": "Bali, El Nido, Coron, Moalboal",
    "start_date": "2027-01-01",
    "end_date": "2027-01-07",
    "travelers": "2, both 18",
    "budget": "budget",
    "interests": "adventurous, social, local food, markets, nature",
}


def interviewer_reply(questions=None):
    return json.dumps(
        {
            "brief": json.loads(s1_brief().model_dump_json()),
            "questions": questions
            if questions is not None
            else [
                {"id": "budget", "question": "What is your budget per person, excluding flights?", "why": "Needed to filter options", "choices": ["Under $800", "$800-1,200", "Over $1,200"], "allow_free_text": True},
                {"id": "diet", "question": "Any dietary needs?", "choices": [], "allow_free_text": True},
            ],
            "conflicts": [],
            "complete": False,
        }
    )


def test_interview_returns_brief_questions_and_merges_detected_conflicts():
    llm = FakeLLM(["```json\n" + interviewer_reply() + "\n```"])
    result = interview(S1_FORM, [], None, llm)
    assert [s.city for s in result.brief.stops] == ["Bali", "El Nido", "Coron", "Moalboal"]
    assert [q.id for q in result.questions] == ["budget", "diet"]
    assert result.questions[0].choices[1] == "$800-1,200"
    assert result.complete is False
    text = " ".join(c.issue for c in result.conflicts)
    assert "Indonesia" in text  # found by the deterministic checker even though the model said nothing
    assert result.brief.conflicts == result.conflicts
    sent = json.dumps(llm.calls[0][0])
    assert "Moalboal" in sent  # the form reached the model


def test_interview_retries_once_after_invalid_json():
    llm = FakeLLM(["Sure! Let me think about that.", interviewer_reply()])
    result = interview(S1_FORM, [Answer(question_id="budget", answer="$800-1,200")], None, llm)
    assert len(llm.calls) == 2 and result.questions
    assert "$800-1,200" in json.dumps(llm.calls[0][0])  # answers are sent


def test_interview_caps_questions_and_completes_when_none_left():
    many = [{"id": f"q{i}", "question": f"Question {i}?"} for i in range(9)]
    assert len(interview(S1_FORM, [], None, FakeLLM([interviewer_reply(many)])).questions) == 5
    done = interview(S1_FORM, [], None, FakeLLM([interviewer_reply([])]))
    assert done.complete is True and done.questions == []


# ------------------------------------------------------------------ planner


def test_plan_tasks_one_per_stop_and_category():
    tasks = plan_tasks(s1_brief())
    assert len(tasks) == 16
    assert {(t.city, t.category) for t in tasks} >= {("Coron", "transport"), ("Bali", "lodging")}
    assert all(t.max_options == 5 for t in tasks)
    only_food = plan_tasks(s1_brief(), categories=["food"])
    assert [t.city for t in only_food] == ["Bali", "El Nido", "Coron", "Moalboal"]
    coron_transport = next(t for t in tasks if t.city == "Coron" and t.category == "transport")
    assert "El Nido" in coron_transport.notes  # how to get here from the previous stop
    with pytest.raises(ValueError):
        plan_tasks(TripBrief())


# ----------------------------------------------------------- tools for tests

SEARCH_DELAY = [0.0]


def routes(request: httpx.Request) -> httpx.Response:
    host = request.url.host
    if host == "api.tavily.com":
        time.sleep(SEARCH_DELAY[0])
        query = json.loads(request.content)["query"]
        return httpx.Response(200, json={"results": [{"title": query, "url": f"https://src.example/{query}", "content": "snippet"}]})
    if host == "src.example":
        return httpx.Response(200, html=f"<html><title>{request.url.path}</title><body>Price 1,500 PHP per person. Open 08:00-17:00.</body></html>")
    if host == "nominatim.openstreetmap.org":
        return httpx.Response(200, json=[{"lat": "10.0", "lon": "123.0", "display_name": "Somewhere"}])
    if host == "broken.example":
        return httpx.Response(500, text="down")
    return httpx.Response(404)


def toolbox():
    client = httpx.Client(transport=httpx.MockTransport(routes), follow_redirects=True)
    return Toolbox(tavily_api_key="tvly-test", http=client, cache=Cache(None))


def option_dict(n, url, **extra):
    data = {
        "name": f"Option {n}",
        "description": "A good place",
        "price": {"value": "1,500 PHP", "status": "confirmed", "source_url": url, "quote": "Price 1,500 PHP per person."},
        "price_usd": 26,
        "sources": [url],
        "lat": 11.0 + n / 100,
        "lng": 120.0,
    }
    data.update(extra)
    return data


def researcher_responder(n_options=6, extra_options=None):
    """A model that searches, opens one page, submits options, then answers."""

    def respond(messages, tools):
        if not tools:  # the validator: no tools; changes nothing
            return json.dumps({"fields": {}, "gaps": []})
        key = hashlib.sha1(messages[1]["content"].encode()).hexdigest()[:10]
        url = f"https://src.example/q-{key}"
        done = [m for m in messages if m.get("role") == "tool"]
        if len(done) == 0:
            return tool_call("web_search", {"query": f"q-{key}"})
        if len(done) == 1:
            return tool_call("fetch_page", {"url": url})
        if len(done) == 2:
            options = [option_dict(i, url) for i in range(n_options)] + (extra_options or [])
            return tool_call("submit_options", {"options": options})
        return "Submitted."

    return respond


def tool_names(tools):
    return {t["function"]["name"] for t in tools or []}


# --------------------------------------------------------------- researcher


def test_researcher_uses_tools_and_returns_validated_options():
    ledger = SourceLedger()
    invented = option_dict(9, "https://invented.example/fake", lat=None, lng=None)
    llm = FakeLLM(researcher_responder(n_options=4, extra_options=[invented]))
    task = plan_tasks(s1_brief(), categories=["activities"])[2]  # Coron
    options = research(task, s1_brief(), llm, toolbox(), ledger)
    assert len(options) == 5
    assert all(o.city == "Coron" and o.category == "activities" for o in options)
    assert len({o.id for o in options}) == 5
    real = options[0]
    # quoted from one opened, non-official page: "reported" (M4b rule); never "confirmed" without an official or second source
    assert real.price.status in {"confirmed", "reported"} and ledger.fetched(real.price.source_url)
    fake = next(o for o in options if o.name == "Option 9")
    assert fake.price.status == "unverified" and fake.sources == []  # never opened: downgraded, url dropped
    assert fake.lat == pytest.approx(10.0) and fake.lng == pytest.approx(123.0)  # filled in by geocode
    first_tools = tool_names(llm.calls[0][1])
    assert {"web_search", "fetch_page", "submit_options"} <= first_tools
    user_message = llm.calls[0][0][1]["content"]
    assert "Task: research activities in Coron, Philippines" in user_message


def test_researcher_keeps_at_most_max_options():
    llm = FakeLLM(researcher_responder(n_options=8))
    task = plan_tasks(s1_brief(), categories=["food"])[0]
    assert len(research(task, s1_brief(), llm, toolbox(), SourceLedger())) == 5


def test_submit_options_reports_invalid_options_to_the_model():
    calls = {"n": 0}

    def respond(messages, tools):
        tools_done = [m for m in messages if m.get("role") == "tool"]
        if not tools_done:
            return tool_call("submit_options", {"options": [{"description": "no name"}]})
        if len(tools_done) == 1:
            calls["error"] = tools_done[0]["content"]
            return tool_call("submit_options", {"options": [{"name": "Fixed"}]})
        return "ok"

    task = plan_tasks(s1_brief(), categories=["food"])[0]
    options = research(task, s1_brief(), FakeLLM(respond), toolbox(), SourceLedger())
    assert "error" in calls["error"].lower() or "invalid" in calls["error"].lower()
    assert [o.name for o in options] == ["Fixed"]


# ---------------------------------------------------------------- validator


def test_validator_fetches_sources_and_confirms_only_opened_pages():
    ledger = SourceLedger()
    option = Option(
        id="coron-activities-1",
        city="Coron",
        category="activities",
        name="Kayangan Lake tour",
        price=Claim(value="1,500 PHP", status="estimated", source_url="https://src.example/tour"),
        hours=Claim(value="08:00-17:00", status="estimated", source_url="https://broken.example/hours"),
        sources=["https://src.example/tour", "https://broken.example/hours"],
    )

    def respond(messages, tools):
        assert not tools
        assert "Price 1,500 PHP per person" in json.dumps(messages)  # the fetched page text is shown
        return json.dumps(
            {
                "fields": {
                    "price": {"value": "1,500 PHP per person", "status": "confirmed", "source_url": "https://src.example/tour", "quote": "Price 1,500 PHP per person."},
                    "hours": {"value": "08:00-17:00", "status": "confirmed", "source_url": "https://broken.example/hours", "quote": "Open 08:00-17:00."},
                },
                "gaps": ["Age limit not stated on the page"],
            }
        )

    out = validate([option], s1_brief(), FakeLLM(respond), toolbox(), ledger)
    assert len(out) == 1
    checked = out[0]
    assert checked.price.status in {"confirmed", "reported"} and checked.price.value == "1,500 PHP per person"
    assert checked.price.quote == "Price 1,500 PHP per person."
    assert checked.hours.status == "unverified"  # its page could not be opened
    assert "Age limit not stated on the page" in checked.gaps
    assert ledger.fetched("https://src.example/tour")


def test_validator_survives_bad_model_output():
    option = Option(id="x", city="Coron", category="food", name="Lolo Nonoy's", price=Claim(value="200 PHP", status="confirmed"))
    out = validate([option], s1_brief(), FakeLLM(lambda m, t: "not json"), toolbox(), SourceLedger())
    assert out[0].price.status == "unverified" and out[0].gaps


# ----------------------------------------------------------------- pipeline


def tokyo_brief():
    return TripBrief(
        travelers=[Traveler(age=42), Traveler(age=11)],
        stops=[Stop(city="Tokyo", country="Japan", nights=6)],
        start_date=date(2027, 3, 27),
        end_date=date(2027, 4, 2),
        interests=["pokemon", "food"],
    )


def make_deps(tmp_path, llm):
    return Deps(store=TripStore(tmp_path / "trips"), llm=llm, toolbox=toolbox(), events=EventBus())


def test_run_research_runs_researchers_in_parallel(tmp_path):
    SEARCH_DELAY[0] = 0.3
    try:
        deps = make_deps(tmp_path, FakeLLM(researcher_responder(n_options=2)))
        trip = deps.store.create(title="Tokyo")
        trip.brief = tokyo_brief()
        deps.store.save(trip)
        started = time.monotonic()
        result = run_research(trip, deps)
        elapsed = time.monotonic() - started
    finally:
        SEARCH_DELAY[0] = 0.0
    assert elapsed < 0.9, f"4 researchers with a 0.3 s search each took {elapsed:.2f} s: not parallel"
    assert {o.category for o in result.options} == {"lodging", "activities", "food", "transport"}
    assert len(result.options) == 8
    assert deps.store.get(trip.id).options == result.options  # saved
    kinds = [e["type"] for e in deps.events.history(trip.id)]
    assert kinds[0] == "research_started" and kinds[-1] == "research_done"
    assert kinds.count("task_done") == 4
    seqs = [e["seq"] for e in deps.events.history(trip.id)]
    assert seqs == sorted(seqs)


def test_rerun_one_category_keeps_the_others_and_saved_ids(tmp_path):
    deps = make_deps(tmp_path, FakeLLM(researcher_responder(n_options=2)))
    trip = deps.store.create(title="Tokyo")
    trip.brief = tokyo_brief()
    trip = run_research(trip, deps)
    lodging_ids = {o.id for o in trip.options if o.category == "lodging"}
    food_id = next(o.id for o in trip.options if o.category == "food")
    trip.saved = [next(iter(lodging_ids)), food_id]
    deps.store.save(trip)
    again = run_research(trip, deps, categories=["food"])
    assert {o.id for o in again.options if o.category == "lodging"} == lodging_ids
    assert len([o for o in again.options if o.category == "food"]) == 2
    assert next(iter(lodging_ids)) in again.saved


def test_one_failing_task_does_not_stop_the_others(tmp_path):
    good = researcher_responder(n_options=1)

    def respond(messages, tools):
        if tools and "Task: research lodging in" in messages[1]["content"] and not any(m.get("role") == "tool" for m in messages):
            raise RuntimeError("model exploded")
        return good(messages, tools)

    deps = make_deps(tmp_path, FakeLLM(respond))
    trip = deps.store.create(title="Tokyo")
    trip.brief = tokyo_brief()
    result = run_research(trip, deps)
    assert {o.category for o in result.options} == {"activities", "food", "transport"}
    assert "task_failed" in [e["type"] for e in deps.events.history(trip.id)]


# ---------------------------------------------------------------------- API


def test_trip_api_interview_research_and_events(tmp_path):
    def respond(messages, tools):
        if tools:
            return researcher_responder(n_options=1)(messages, tools)
        if "Option 0" in json.dumps(messages):  # the validator checking a researched option
            return json.dumps({"fields": {}, "gaps": []})
        return json.dumps(
            {
                "brief": json.loads(tokyo_brief().model_dump_json()),
                "questions": [{"id": "allergy", "question": "How severe is the allergy?", "choices": ["Severe", "Mild"]}],
                "conflicts": [],
                "complete": False,
            }
        )

    deps = make_deps(tmp_path, FakeLLM(respond))
    client = TestClient(create_app(deps))

    created = client.post("/api/trips", json={"title": "Tokyo family", "form": {"destinations": "Tokyo"}})
    assert created.status_code == 201
    trip_id = created.json()["id"]
    assert client.get(f"/api/trips/{trip_id}").json()["title"] == "Tokyo family"
    assert any(t["id"] == trip_id for t in client.get("/api/trips").json())
    assert client.get("/api/trips/nope").status_code == 404

    # research before there is a brief with stops is refused
    assert client.post(f"/api/trips/{trip_id}/research?wait=true").status_code == 409

    answer = client.post(f"/api/trips/{trip_id}/interview", json={"form": {"destinations": "Tokyo"}, "answers": []})
    assert answer.status_code == 200
    body = answer.json()
    assert body["questions"][0]["id"] == "allergy" and body["brief"]["stops"][0]["city"] == "Tokyo"
    stored = client.get(f"/api/trips/{trip_id}").json()
    assert stored["brief"]["stops"][0]["city"] == "Tokyo" and stored["questions"][0]["id"] == "allergy"

    second = client.post(f"/api/trips/{trip_id}/interview", json={"answers": [{"question_id": "allergy", "answer": "Severe"}]})
    assert second.status_code == 200
    assert client.get(f"/api/trips/{trip_id}").json()["answers"][-1]["answer"] == "Severe"

    edited = json.loads(tokyo_brief().model_dump_json())
    edited["interests"] = ["anime"]
    put = client.put(f"/api/trips/{trip_id}/brief", json=edited)
    assert put.status_code == 200 and put.json()["brief"]["interests"] == ["anime"]

    done = client.post(f"/api/trips/{trip_id}/research?wait=true")
    assert done.status_code == 200
    assert len(done.json()["options"]) == 4

    food_only = client.post(f"/api/trips/{trip_id}/research?wait=true&category=food")
    assert food_only.status_code == 200 and len(food_only.json()["options"]) == 4

    with client.stream("GET", f"/api/trips/{trip_id}/events?once=true") as stream:
        assert stream.headers["content-type"].startswith("text/event-stream")
        text = "".join(stream.iter_text())
    events = [json.loads(line[len("data: "):]) for line in text.splitlines() if line.startswith("data: ")]
    assert events and events[0]["type"] == "research_started" and events[-1]["type"] == "research_done"
    after = events[-1]["seq"]
    with client.stream("GET", f"/api/trips/{trip_id}/events?once=true&after={after}") as stream:
        assert "data: " not in "".join(stream.iter_text())


def test_background_research_returns_202(tmp_path):
    deps = make_deps(tmp_path, FakeLLM(researcher_responder(n_options=1)))
    client = TestClient(create_app(deps))
    trip_id = client.post("/api/trips", json={"title": "t"}).json()["id"]
    trip = deps.store.get(trip_id)
    trip.brief = tokyo_brief()
    deps.store.save(trip)
    response = client.post(f"/api/trips/{trip_id}/research")
    assert response.status_code == 202
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if any(e["type"] == "research_done" for e in deps.events.history(trip_id)):
            break
        time.sleep(0.05)
    assert len(deps.store.get(trip_id).options) == 4
