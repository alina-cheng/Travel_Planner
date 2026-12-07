"""The interviewer: one model call that turns a form and answers into a brief, questions and conflicts."""

from __future__ import annotations

import json
from datetime import date

from pydantic import BaseModel, Field, ValidationError

from ..agent.loop import parse_json_reply
from ..models import Answer, Conflict, InterviewQuestion, TripBrief
from .conflicts import detect_conflicts
from .prompts import load_prompt

MAX_QUESTIONS = 5


class InterviewResult(BaseModel):
    brief: TripBrief
    questions: list[InterviewQuestion] = Field(default_factory=list)
    conflicts: list[Conflict] = Field(default_factory=list)
    complete: bool = False


class _Reply(BaseModel):
    brief: TripBrief
    questions: list[InterviewQuestion] = Field(default_factory=list)
    conflicts: list[Conflict] = Field(default_factory=list)
    complete: bool = False


def _parse(text: str) -> _Reply:
    data = parse_json_reply(text)
    if not isinstance(data, dict):
        raise ValueError("the reply must be a JSON object with brief, questions, conflicts and complete")
    return _Reply.model_validate(data)


def interview(form: dict, answers: list[Answer], previous: TripBrief | None, llm) -> InterviewResult:
    system = f"{load_prompt('interviewer')}\n\nToday's date: {date.today().isoformat()}"
    payload = {
        "form": form or {},
        "answers": [a.model_dump() for a in answers or []],
        "previous_brief": json.loads(previous.model_dump_json()) if previous is not None else None,
    }
    messages: list[dict] = [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]

    reply: _Reply | None = None
    problem = ""
    for attempt in range(2):
        message = llm.complete(messages)
        content = message.get("content") or ""
        try:
            reply = _parse(content)
            break
        except (ValueError, ValidationError) as exc:
            problem = str(exc)
            if attempt == 0:
                messages.append({"role": "assistant", "content": content})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"Your reply could not be used: {problem[:800]}\n"
                            "Reply again with ONLY the JSON object described in the instructions."
                        ),
                    }
                )
    if reply is None:
        raise ValueError(f"the interviewer returned an unusable reply: {problem[:300]}")

    brief = reply.brief
    merged: list[Conflict] = []
    seen: set[str] = set()
    for conflict in [*reply.conflicts, *detect_conflicts(brief)]:
        if conflict.issue not in seen:
            seen.add(conflict.issue)
            merged.append(conflict)
    brief.conflicts = list(merged)

    questions = reply.questions[:MAX_QUESTIONS]
    return InterviewResult(brief=brief, questions=questions, conflicts=merged, complete=not questions)
