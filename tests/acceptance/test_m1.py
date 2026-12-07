"""M1 acceptance: data models, trip store, agent loop, hooks, source ledger, app skeleton."""

import json
from datetime import date, datetime

import pytest

from backend.app.models import (
    Claim,
    Conflict,
    InterviewQuestion,
    ItineraryItem,
    Option,
    Stop,
    Traveler,
    Trip,
    TripBrief,
)
from backend.app.store import TripStore
from backend.app.agent.fake import FakeLLM, tool_call
from backend.app.agent.loop import Agent, AgentResult, Hooks, Tool, parse_json_reply
from backend.app.agent.hooks import CallCap, SourceLedger, enforce_sources, ledger_hook, normalize_url


# ----------------------------------------------------------------- models


def sample_option(**overrides):
    data = dict(
        id="tokyo-activities-1",
        city="Tokyo",
        category="activities",
        name="teamLab Planets",
        description="Immersive digital art museum",
        tags=["art", "kids"],
        price=Claim(value="3,800 JPY adult", status="confirmed", source_url="https://teamlab.art/e/planets/"),
        price_usd=26.0,
        price_unit="per person",
        hours=Claim(value="09:00-21:00", status="estimated"),
        open_hours={"mon": ["09:00-21:00"], "tue": ["09:00-21:00"]},
        lat=35.649,
        lng=139.789,
        est_duration_min=120,
        sources=["https://teamlab.art/e/planets/"],
    )
    data.update(overrides)
    return Option(**data)


def test_claim_defaults_to_unverified():
    assert Claim().status == "unverified"
    assert Claim(value="x").source_url is None
    with pytest.raises(Exception):
        Claim(value="x", status="definitely")


def test_option_rejects_unknown_category():
    with pytest.raises(Exception):
        sample_option(category="nightlife")


def test_trip_round_trips_through_json():
    brief = TripBrief(
        travelers=[Traveler(age=11, notes="peanut allergy"), Traveler(age=42)],
        origin="Seattle",
        stops=[Stop(city="Tokyo", country="Japan", nights=6)],
        start_date=date(2027, 3, 27),
        end_date=date(2027, 4, 2),
        interests=["pokemon", "food"],
        constraints=["back at hotel by 21:00"],
        conflicts=[Conflict(issue="Cherry blossom crowds", severity="info")],
    )
    assert brief.days == 7
    trip = Trip(
        id="abc123",
        created_at=datetime(2026, 12, 7, 12, 0, 0),
        brief=brief,
        questions=[InterviewQuestion(id="q1", question="Hotel style?", choices=["Western", "Ryokan"])],
        options=[sample_option()],
        saved=["tokyo-activities-1"],
        itinerary=[
            ItineraryItem(
                id="i1",
                option_id="tokyo-activities-1",
                day=date(2027, 3, 28),
                start=datetime(2027, 3, 28, 9, 30),
                end=datetime(2027, 3, 28, 11, 30),
            )
        ],
    )
    again = Trip.model_validate(json.loads(trip.model_dump_json()))
    assert again == trip
    assert again.options[0].price.status == "confirmed"
    assert again.brief.priorities.budget == 0.5


def test_brief_days_unknown_without_dates():
    assert TripBrief().days is None


# ------------------------------------------------------------------ store


def test_store_create_get_save_list(tmp_path):
    store = TripStore(tmp_path / "trips")
    trip = store.create(title="Tokyo family", form={"destinations": "Tokyo"})
    assert trip.id and trip.title == "Tokyo family"
    assert (tmp_path / "trips" / f"{trip.id}.json").is_file()

    loaded = store.get(trip.id)
    assert loaded.form == {"destinations": "Tokyo"}
    loaded.saved.append("x")
    store.save(loaded)
    assert store.get(trip.id).saved == ["x"]

    second = store.create(title="Paris")
    ids = [t.id for t in store.list()]
    assert set(ids) == {trip.id, second.id}


def test_store_missing_and_unsafe_ids(tmp_path):
    store = TripStore(tmp_path)
    with pytest.raises(KeyError):
        store.get("doesnotexist")
    for bad in ["../etc/passwd", "a/b", "", "x" * 100]:
        with pytest.raises((ValueError, KeyError)):
            store.get(bad)


# ------------------------------------------------------------- agent loop


def echo_tool(calls):
    def fn(text):
        calls.append(text)
        return {"echo": text}

    return Tool(
        name="echo",
        description="Echo text back",
        parameters={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
        fn=fn,
    )


def test_agent_runs_tool_then_answers():
    calls = []
    llm = FakeLLM([tool_call("echo", {"text": "hi"}), "final answer"])
    events = []
    agent = Agent(name="tester", system_prompt="You test.", llm=llm, tools=[echo_tool(calls)], on_event=events.append)
    result = agent.run("say hi")
    assert isinstance(result, AgentResult)
    assert result.text == "final answer"
    assert result.stopped == "done"
    assert calls == ["hi"]
    assert result.tool_calls[0]["name"] == "echo"
    # the tool's result was sent back to the model
    second_messages = llm.calls[1][0]
    tool_messages = [m for m in second_messages if m.get("role") == "tool"]
    assert tool_messages and "hi" in tool_messages[0]["content"]
    assert second_messages[0]["role"] == "system" and second_messages[0]["content"].startswith("You test.")
    kinds = [e["type"] for e in events]
    assert kinds[0] == "agent_start" and kinds[-1] == "agent_end" and "tool_call" in kinds


def test_pre_hook_refusal_blocks_tool_and_reaches_model():
    calls = []
    hooks = Hooks(pre=[lambda agent, tool, args: "refused: not today" if tool == "echo" else None])
    llm = FakeLLM([tool_call("echo", {"text": "hi"}), "ok"])
    result = Agent(name="t", system_prompt="s", llm=llm, tools=[echo_tool(calls)], hooks=hooks).run("go")
    assert calls == []
    tool_messages = [m for m in llm.calls[1][0] if m.get("role") == "tool"]
    assert "refused: not today" in tool_messages[0]["content"]
    assert result.tool_calls[0]["refused"] is True


def test_post_hook_sees_results():
    seen = []
    hooks = Hooks(post=[lambda agent, tool, args, result: seen.append((agent, tool, args, result))])
    llm = FakeLLM([tool_call("echo", {"text": "a"}), "done"])
    Agent(name="t", system_prompt="s", llm=llm, tools=[echo_tool([])], hooks=hooks).run("go")
    assert seen and seen[0][0] == "t" and seen[0][1] == "echo" and seen[0][2] == {"text": "a"}


def test_tool_call_cap_is_enforced_and_loop_ends():
    calls = []
    llm = FakeLLM(lambda messages, tools: tool_call("echo", {"text": str(len(messages))}))
    result = Agent(
        name="t", system_prompt="s", llm=llm, tools=[echo_tool(calls)], max_tool_calls=3, max_rounds=50
    ).run("loop forever")
    assert len(calls) == 3
    assert result.stopped == "tool_cap"
    assert len(llm.calls) < 10


def test_bad_arguments_and_unknown_tool_are_reported_not_raised():
    bad = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "echo", "arguments": "{not json"}},
            {"id": "c2", "type": "function", "function": {"name": "nope", "arguments": "{}"}},
        ],
    }
    llm = FakeLLM([bad, "fine"])
    result = Agent(name="t", system_prompt="s", llm=llm, tools=[echo_tool([])]).run("x")
    assert result.text == "fine"
    contents = [m["content"] for m in llm.calls[1][0] if m.get("role") == "tool"]
    assert len(contents) == 2
    assert all(c.lower().startswith("error") for c in contents)


def test_tool_exception_becomes_error_result():
    def boom(text):
        raise RuntimeError("kaboom")

    tool = Tool(name="echo", description="d", parameters={"type": "object", "properties": {"text": {"type": "string"}}}, fn=boom)
    llm = FakeLLM([tool_call("echo", {"text": "x"}), "recovered"])
    result = Agent(name="t", system_prompt="s", llm=llm, tools=[tool]).run("x")
    assert result.text == "recovered"
    content = [m["content"] for m in llm.calls[1][0] if m.get("role") == "tool"][0]
    assert "kaboom" in content


def test_parse_json_reply_handles_fences_and_prose():
    assert parse_json_reply('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_reply('Here you go:\n[1, 2, 3]\nThanks') == [1, 2, 3]
    with pytest.raises(ValueError):
        parse_json_reply("no json here")


# ------------------------------------------------------- hooks and ledger


def test_normalize_url():
    assert normalize_url("HTTPS://Example.COM/Path/?utm_source=x&a=1#frag") == "https://example.com/Path?a=1"
    assert normalize_url("https://example.com/") == "https://example.com/"


def test_ledger_hook_records_fetches_and_search_results():
    ledger = SourceLedger()
    hook = ledger_hook(ledger)
    hook("r", "web_search", {"query": "q"}, {"results": [{"title": "t", "url": "https://a.com/x", "snippet": "s"}]})
    hook("r", "fetch_page", {"url": "https://b.com/page"}, {"url": "https://b.com/page", "final_url": "https://b.com/page", "status": 200, "title": "B", "text": "hello"})
    hook("r", "fetch_page", {"url": "https://c.com/broken"}, {"error": "HTTP 404"})
    assert ledger.seen("https://a.com/x") and not ledger.fetched("https://a.com/x")
    assert ledger.fetched("https://b.com/page/") and ledger.page_text("https://b.com/page") == "hello"
    assert not ledger.fetched("https://c.com/broken")
    # results given as JSON text are understood too
    hook("r", "fetch_page", {"url": "https://d.com"}, json.dumps({"url": "https://d.com", "final_url": "https://d.com", "status": 200, "title": "", "text": "d"}))
    assert ledger.fetched("https://d.com")


def test_enforce_sources_downgrades_unopened_claims_and_drops_invented_urls():
    ledger = SourceLedger()
    ledger.record_fetch("https://real.example/prices", "Adult ticket 3,800 JPY")
    ledger.record_seen("https://seen.example/hours", "open 9-21")
    option = sample_option(
        price=Claim(value="3,800 JPY", status="confirmed", source_url="https://real.example/prices"),
        hours=Claim(value="09:00-21:00", status="confirmed", source_url="https://seen.example/hours"),
        address=Claim(value="Toyosu", status="confirmed", source_url="https://invented.example/addr"),
        age_restriction=Claim(value="none", status="confirmed"),
        sources=["https://real.example/prices", "https://invented.example/addr"],
    )
    fixed = enforce_sources(option, ledger)
    assert fixed is not option
    assert fixed.price.status == "confirmed"
    assert fixed.hours.status == "unverified"  # only seen in a search snippet, never opened
    assert fixed.address.status == "unverified" and fixed.address.source_url is None
    assert fixed.age_restriction.status == "unverified"  # confirmed with no source at all
    assert fixed.sources == ["https://real.example/prices"]
    assert any("invented.example" in gap for gap in fixed.gaps)
    assert option.hours.status == "confirmed"  # the original is not changed


def test_call_cap_limits_per_agent_and_tool():
    cap = CallCap({"web_search": 2})
    assert cap("a", "web_search", {}) is None
    assert cap("a", "web_search", {}) is None
    assert cap("a", "web_search", {}).startswith("refused")
    assert cap("b", "web_search", {}) is None  # another agent has its own count
    assert cap("a", "fetch_page", {}) is None  # no limit set for this tool


# -------------------------------------------------------------------- app


def test_health_endpoint(tmp_path):
    from fastapi.testclient import TestClient

    from backend.app.deps import Deps
    from backend.app.main import create_app

    app = create_app(Deps(store=TripStore(tmp_path), llm=FakeLLM([])))
    client = TestClient(app)
    assert client.get("/api/health").json() == {"ok": True}


def test_config_reads_environment(monkeypatch, tmp_path):
    from backend.app.config import load_settings

    settings = load_settings({"LITELLM_BASE_URL": "http://gw", "LITELLM_API_KEY": "k", "TAVILY_API_KEY": "t"})
    assert settings.litellm_base_url == "http://gw"
    assert settings.model == "external/haiku-5-5"
    assert settings.tavily_api_key == "t"
