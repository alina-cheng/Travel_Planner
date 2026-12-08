"""M4c step 0: carry-over fixes from the live check after M4b (offline: FakeLLM and mock HTTP only).

0a reworded quotes are repaired from the page, 0c empty results are never silent.
"""

import json
from datetime import date

import httpx

from backend.app.agent.fake import FakeLLM, tool_call
from backend.app.agent.hooks import SourceLedger
from backend.app.agent.loop import Agent, Tool
from backend.app.agents.essentials import research_essentials
from backend.app.agents.evidence import MAX_QUOTE_CHARS, verify_claim
from backend.app.agents.planner import ResearchTask
from backend.app.agents.researcher import research
from backend.app.models import Claim, Option, Stop, Traveler, TripBrief
from backend.app.tools import Cache, Toolbox

PAGE_URL = "https://visittokyoguide.com/ghibli-museum"
PAGE = (
    "Ghibli Museum Mitaka: Hours, What to See, Getting There Ghibli Museum, Mitaka $6.26 (\u00a51,000) for ages 19 "
    "and over, down to $0.63 (\u00a5100) at ages 4 to 6, read on the museum's own tickets page; how that ticket "
    "is actually bought is a separate problem. Timed, name-printed entry is sold only in advance."
)
GHIBLI = Option(id="g", city="Tokyo", category="activities", name="Ghibli Museum")


def ledger_with(url=PAGE_URL, text=PAGE):
    ledger = SourceLedger()
    ledger.record_fetch(url, text)
    return ledger


def claim(value, quote, url=PAGE_URL):
    return Claim(value=value, status="reported", source_url=url, quote=quote)


# ------------------------------------------------------------- 0a reworded quotes


def test_reworded_quote_is_replaced_by_the_page_passage():
    reworded = claim("Adult \u00a51,000 (about $6.26)", "Adult $6.26 (\u00a51,000), ages 19 and over")
    checked, gaps = verify_claim("price", reworded, GHIBLI, ledger_with())
    assert gaps == []
    assert checked.status == "reported"  # one unofficial page: the rules are unchanged
    assert checked.quote != reworded.quote
    assert " ".join(checked.quote.split()) in " ".join(PAGE.split())
    assert "$6.26" in checked.quote and "1,000" in checked.quote


def test_exact_quotes_are_untouched():
    exact = claim("$6.26", "$6.26 (\u00a51,000) for ages 19 and over")
    checked, gaps = verify_claim("price", exact, GHIBLI, ledger_with())
    assert gaps == [] and checked.status == "reported" and checked.quote == exact.quote


def test_a_quote_about_words_that_are_not_on_the_page_stays_unverified():
    wrong = claim("Adult \u00a51,000 (about $6.26)", "Children travel free with a rainbow pass on weekends")
    checked, gaps = verify_claim("price", wrong, GHIBLI, ledger_with())
    assert checked.status == "unverified" and gaps and "not found" in gaps[0]


def test_a_value_number_missing_from_the_page_stays_unverified():
    wrong = claim("Adult \u00a52,500", "Adult \u00a52,500, ages 19 and over")
    checked, gaps = verify_claim("price", wrong, GHIBLI, ledger_with())
    assert checked.status == "unverified" and gaps


def test_a_page_that_was_never_opened_stays_unverified():
    checked, gaps = verify_claim("price", claim("$6.26", "$6.26 for ages 19 and over", "https://other.example/x"), GHIBLI, ledger_with())
    assert checked.status == "unverified" and "never opened" in gaps[0]


def test_a_repaired_quote_is_capped_at_300_characters():
    filler = " ".join(f"word{i}x" for i in range(120))  # a long sentence with no full stop
    page = f"{filler} adult ticket costs 4,321 yen for ages 19 and over {filler}."
    checked, gaps = verify_claim(
        "price",
        claim("4,321 yen", "Adult ticket 4,321 yen, ages 19 and over", "https://shop.example/t"),
        GHIBLI,
        ledger_with("https://shop.example/t", page),
    )
    assert gaps == [] and checked.status == "reported"
    assert len(checked.quote) <= MAX_QUOTE_CHARS and "4,321" in checked.quote
    assert " ".join(checked.quote.split()) in " ".join(page.split())


def test_the_shortest_passage_with_the_value_is_chosen():
    page = "Tickets are 900 yen for adults. Parking is 900 yen too. Adult entry is 1,200 yen for ages 19 and over."
    checked, _ = verify_claim("price", claim("1,200 yen", "Adults pay 1,200 yen, ages 19 and over"), GHIBLI, ledger_with(PAGE_URL, page))
    assert checked.status == "reported"
    assert checked.quote == "Adult entry is 1,200 yen for ages 19 and over."


# ------------------------------------------------------------ 0c nothing silent


def test_submit_is_accepted_after_the_whole_search_and_fetch_budget_is_used():
    submitted = []
    tools = [
        Tool("look", "look", {"type": "object", "properties": {}}, lambda: "ok"),
        Tool("submit", "submit", {"type": "object", "properties": {}}, lambda: submitted.append(1) or "done"),
    ]
    script = [tool_call("look", {}) for _ in range(3)] + [tool_call("submit", {}), "finished"]
    result = Agent("a", "sys", FakeLLM(script), tools, max_tool_calls=3, uncapped=("submit",)).run("go")
    assert submitted == [1] and result.stopped == "done"
    assert not any(r["refused"] for r in result.tool_calls)

    capped = [tool_call("look", {}) for _ in range(3)] + [tool_call("look", {}), "finished"]
    refused = Agent("a", "sys", FakeLLM(capped), tools, max_tool_calls=3, uncapped=("submit",)).run("go")
    assert refused.tool_calls[3]["refused"]  # other tools are still capped


def test_an_agent_that_answers_in_text_is_nudged_once_then_submits():
    got = []
    tools = [Tool("submit", "submit", {"type": "object", "properties": {}}, lambda: got.append(1) or "ok")]
    llm = FakeLLM(["I found nothing to submit.", tool_call("submit", {}), "done"])
    nudge = lambda: None if got else "Submit now."
    result = Agent("a", "sys", llm, tools, finish_check=nudge).run("go")
    assert got == [1] and len(llm.calls) == 3
    assert any(m.get("role") == "user" and m.get("content") == "Submit now." for m in result.messages)


def test_an_agent_that_never_submits_costs_exactly_one_extra_call():
    llm = FakeLLM(["nothing", "still nothing"])
    result = Agent("a", "sys", llm, [], finish_check=lambda: "Submit now.").run("go")
    assert len(llm.calls) == 2 and result.text == "still nothing" and result.stopped == "done"


def brief_for(*countries):
    return TripBrief(
        travelers=[Traveler(age=30)],
        stops=[Stop(city=f"City{i}", country=c, nights=2) for i, c in enumerate(countries)],
        start_date=date(2027, 3, 1),
        end_date=date(2027, 3, 3),
    )


def box(pages=None):
    pages = pages or {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(200, json={"results": [{"title": "t", "url": u, "content": "s"} for u in pages]})
        url = str(request.url)
        if url in pages:
            return httpx.Response(200, text=pages[url], headers={"content-type": "text/html"})
        return httpx.Response(404, text="gone")

    return Toolbox(tavily_api_key="k", http=httpx.Client(transport=httpx.MockTransport(handler)), cache=Cache(None))


def test_essentials_submitted_as_a_json_string_after_the_full_budget():
    url = "https://www.mofa.go.jp/visa"
    page = "Tourists from the United States may stay for up to 90 days without a visa."
    advisories = [
        {
            "country": "Japan", "topic": "entry", "title": "Visa", "severity": "info",
            "detail": {"value": "up to 90 days without a visa", "status": "reported", "source_url": url,
                       "quote": "may stay for up to 90 days without a visa"},
        }
    ]
    script = (
        [tool_call("web_search", {"query": f"q{i}"}) for i in range(6)]
        + [tool_call("fetch_page", {"url": url}) for _ in range(6)]
        + [tool_call("submit_essentials", {"advisories": json.dumps(advisories)}), "done"]
    )
    out = research_essentials(brief_for("Japan"), FakeLLM(script), box({url: page}), SourceLedger())
    assert [a.title for a in out] == ["Visa"]
    assert out[0].detail.status == "confirmed"  # a government page


def test_a_country_with_nothing_found_shows_a_visible_warning_with_the_reason():
    out = research_essentials(brief_for("Japan"), FakeLLM(["no luck", "still no luck"]), box(), SourceLedger())
    assert len(out) == 1
    assert out[0].country == "Japan" and out[0].severity == "warning" and out[0].topic == "other"
    assert out[0].title == "Essentials not found for Japan"
    assert out[0].detail.status == "unverified"
    assert "submitted no advisories" in out[0].gaps[0] and "done" in out[0].gaps[0]


def test_a_crashing_country_also_shows_a_warning_with_the_exception():
    def explode(messages, tools):
        raise RuntimeError("gateway down")

    out = research_essentials(brief_for("Japan", "Peru"), FakeLLM(explode), box(), SourceLedger())
    assert [a.country for a in out] == ["Japan", "Peru"]
    assert all("RuntimeError: gateway down" in a.gaps[0] for a in out)


def test_researcher_options_as_a_json_string_and_a_nudge_when_nothing_was_submitted():
    task = ResearchTask(city="Tokyo", country="Japan", category="activities", max_options=3)
    options = json.dumps([{"name": "Ghibli Museum"}])
    llm = FakeLLM(["I could not find anything.", tool_call("submit_options", {"options": options}), "done"])
    found = research(task, brief_for("Japan"), llm, box(), SourceLedger(), finalize=False)
    assert [o.name for o in found] == ["Ghibli Museum"] and len(llm.calls) == 3
