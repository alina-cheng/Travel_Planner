"""A small tool-calling agent loop with pre/post hooks."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable

log = logging.getLogger(__name__)

CAP_MESSAGE = "refused: tool call limit reached; give your final answer now"


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    fn: Callable[..., Any]

    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": self.parameters},
        }


@dataclass
class Hooks:
    pre: list[Callable[[str, str, dict], str | None]] = field(default_factory=list)
    post: list[Callable[[str, str, dict, Any], Any]] = field(default_factory=list)


@dataclass
class AgentResult:
    text: str
    messages: list[dict]
    tool_calls: list[dict]
    stopped: str


def _to_content(result: Any) -> str:
    if isinstance(result, str):
        return result
    return json.dumps(result, default=str)


class Agent:
    def __init__(
        self,
        name: str,
        system_prompt: str,
        llm: Any,
        tools: Any = (),
        hooks: Hooks | None = None,
        max_tool_calls: int = 20,
        max_rounds: int = 30,
        on_event: Callable[[dict], None] | None = None,
        uncapped: tuple[str, ...] = (),
        finish_check: Callable[[], str | None] | None = None,
    ):
        self.name = name
        self.system_prompt = system_prompt
        self.llm = llm
        self.tools = {t.name: t for t in tools}
        self.hooks = hooks or Hooks()
        self.max_tool_calls = max_tool_calls
        self.max_rounds = max_rounds
        self.on_event = on_event
        self.uncapped = frozenset(uncapped)  # tools that are never counted or refused by max_tool_calls
        self.finish_check = finish_check  # returns a nudge message when the agent stops without finishing its job

    def _emit(self, **event: Any) -> None:
        if self.on_event:
            self.on_event({"agent": self.name, **event})

    def _execute(self, name: str, raw_args: Any) -> tuple[str, dict, Any, bool, bool]:
        """Return (content, args, raw_result, refused, ok)."""
        args: Any
        if isinstance(raw_args, dict):
            args = raw_args
        else:
            try:
                args = json.loads(raw_args) if raw_args not in (None, "") else {}
            except (ValueError, TypeError) as exc:
                return f"Error: arguments are not valid JSON ({exc})", {}, None, False, False
            if not isinstance(args, dict):
                return "Error: arguments must be a JSON object", {}, None, False, False
        return "", args, None, False, True

    def run(self, user: str) -> AgentResult:
        messages: list[dict] = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": user},
        ]
        records: list[dict] = []
        schemas = [t.schema() for t in self.tools.values()] or None
        executed = 0
        cap_hit = False
        nudged = False
        stopped = "max_rounds"
        text = ""
        self._emit(type="agent_start", input=user)

        for _round in range(self.max_rounds):
            reply = self.llm.complete(messages, schemas)
            messages.append(reply)
            calls = reply.get("tool_calls") or []
            if not calls:
                text = reply.get("content") or ""
                if self.finish_check is not None and not nudged:
                    try:
                        nudge = self.finish_check()
                    except Exception:
                        log.exception("finish check failed")
                        nudge = None
                    if nudge:
                        nudged = True  # at most one nudge per run
                        messages.append({"role": "user", "content": nudge})
                        continue
                stopped = "done"
                break
            if cap_hit:
                text = reply.get("content") or ""
                stopped = "tool_cap"
                break

            for call in calls:
                fn_info = call.get("function") or {}
                name = fn_info.get("name", "")
                content, args, result, refused, ok = self._execute(name, fn_info.get("arguments"))
                self._emit(type="tool_call", name=name, args=args)

                if ok:
                    refusal = None
                    for pre in self.hooks.pre:
                        try:
                            refusal = pre(self.name, name, args)
                        except Exception as exc:  # a broken hook must not kill the run
                            log.exception("pre hook failed")
                            refusal = f"refused: pre hook error: {exc}"
                        if refusal is not None:
                            break
                    if refusal is not None:
                        content, result, refused, ok = refusal, refusal, True, False
                    elif self.tools.get(name) is None:
                        content = f"Error: unknown tool {name!r}"
                        result, ok = content, False
                    elif name not in self.uncapped and executed >= self.max_tool_calls:
                        content, result, refused, ok = CAP_MESSAGE, CAP_MESSAGE, True, False
                        cap_hit = True
                    else:
                        if name not in self.uncapped:
                            executed += 1  # only registered tools whose fn is invoked count
                        try:
                            result = self.tools[name].fn(**args)
                            content = _to_content(result)
                        except Exception as exc:
                            content = f"Error: {type(exc).__name__}: {exc}"
                            result = content
                        for post in self.hooks.post:
                            try:
                                post(self.name, name, args, result)
                            except Exception:
                                log.exception("post hook failed")
                else:
                    result = content

                records.append({"name": name, "args": args, "result": result, "refused": refused})
                messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": content})
                self._emit(type="tool_result", name=name, result=content, refused=refused)

        self._emit(type="agent_end", text=text, stopped=stopped)
        return AgentResult(text=text, messages=messages, tool_calls=records, stopped=stopped)


_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*\n?(.*?)```", re.DOTALL)


def parse_json_reply(text: str) -> Any:
    if not isinstance(text, str):
        raise ValueError("reply is not text")
    for match in _FENCE_RE.finditer(text):
        try:
            return json.loads(match.group(1).strip())
        except ValueError:
            continue
    try:
        return json.loads(text.strip())
    except ValueError:
        pass
    decoder = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch in "{[":
            try:
                value, _end = decoder.raw_decode(text[i:])
                return value
            except ValueError:
                continue
    raise ValueError("no JSON found in reply")
