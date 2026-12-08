"""Regression tests: validator malformed-output handling and zero-budget conflict."""

import json
from datetime import date

import httpx
import pytest

from backend.app.agent.fake import FakeLLM
from backend.app.agent.hooks import SourceLedger
from backend.app.agents.conflicts import detect_conflicts
from backend.app.agents.validator import validate
from backend.app.models import Budget, Claim, Option, Stop, Traveler, TripBrief
from backend.app.tools import Cache, Toolbox


def _toolbox():
    client = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, html="<html><body>Price 200 PHP</body></html>")),
        follow_redirects=True,
    )
    return Toolbox(tavily_api_key=None, http=client, cache=Cache(None))


def _option():
    return Option(
        id="x",
        city="Coron",
        category="food",
        name="Lolo Nonoy's",
        price=Claim(value="200 PHP", status="estimated", basis="typical local meal price", source_url="https://src.example/p"),
        sources=["https://src.example/p"],
    )


def _run(reply):
    return validate([_option()], TripBrief(), FakeLLM(lambda m, t: reply), _toolbox(), SourceLedger())[0]


@pytest.mark.parametrize(
    "reply",
    [
        "{}",
        json.dumps({"fields": {}}),
        json.dumps({"gaps": []}),
        json.dumps({"fields": [], "gaps": []}),
        json.dumps({"fields": {}, "gaps": "none"}),
    ],
)
def test_missing_or_wrong_keys_add_could_not_be_checked_gap(reply):
    out = _run(reply)
    assert any("could not be checked" in g.lower() for g in out.gaps)


def test_invalid_claim_status_is_recorded_as_a_gap():
    reply = json.dumps(
        {"fields": {"price": {"value": "300 PHP", "status": "definitely", "source_url": "https://src.example/p"}}, "gaps": []}
    )
    out = _run(reply)
    assert out.price.value == "200 PHP"
    assert any("could not be checked" in g.lower() and "price" in g.lower() for g in out.gaps)


def test_valid_empty_reply_adds_no_gap():
    assert _run(json.dumps({"fields": {}, "gaps": []})).gaps == []


@pytest.mark.parametrize("amount", [0, 0.0])
def test_zero_usd_budget_is_flagged(amount):
    brief = TripBrief(
        travelers=[Traveler(age=30)],
        stops=[Stop(city="Paris", country="France", nights=2)],
        start_date=date(2027, 6, 1),
        end_date=date(2027, 6, 3),
        budget=Budget(amount=amount, currency="USD"),
    )
    assert any("Budget" in c.issue for c in detect_conflicts(brief))
