"""Regression tests for the agent loop's call budget and post hooks."""

from backend.app.agent.fake import FakeLLM, tool_call
from backend.app.agent.loop import Agent, Hooks, Tool

PARAMS = {"type": "object", "properties": {"text": {"type": "string"}}}


def echo(calls):
    def fn(text):
        calls.append(text)
        return {"echo": text}

    return Tool(name="echo", description="d", parameters=PARAMS, fn=fn)


def raw_call(name, arguments, id="c1"):
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [{"id": id, "type": "function", "function": {"name": name, "arguments": arguments}}],
    }


def test_malformed_arguments_do_not_use_budget():
    calls = []
    llm = FakeLLM([raw_call("echo", "{not json"), tool_call("echo", {"text": "ok"}), "done"])
    result = Agent(name="t", system_prompt="s", llm=llm, tools=[echo(calls)], max_tool_calls=1).run("x")
    assert calls == ["ok"]
    assert result.stopped == "done"
    assert result.tool_calls[1]["refused"] is False


def test_unknown_tool_does_not_use_budget():
    calls = []
    llm = FakeLLM([raw_call("nope", "{}"), tool_call("echo", {"text": "ok"}), "done"])
    result = Agent(name="t", system_prompt="s", llm=llm, tools=[echo(calls)], max_tool_calls=1).run("x")
    assert calls == ["ok"]
    assert result.stopped == "done"


def test_post_hook_runs_when_tool_raises():
    def boom(text):
        raise RuntimeError("kaboom")

    seen = []
    hooks = Hooks(post=[lambda agent, tool, args, result: seen.append((tool, result))])
    tool = Tool(name="echo", description="d", parameters=PARAMS, fn=boom)
    llm = FakeLLM([tool_call("echo", {"text": "x"}), "recovered"])
    Agent(name="t", system_prompt="s", llm=llm, tools=[tool], hooks=hooks).run("x")
    assert len(seen) == 1
    assert seen[0][0] == "echo" and "kaboom" in seen[0][1]
