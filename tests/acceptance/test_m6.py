"""M6 acceptance: evaluation harness (scenarios, persona simulator, agent + baseline runners, judge, sheets, summary).

Runs fully offline: --fake uses backend/app/demo.py (a FakeLLM and a MockTransport toolbox).
"""

import csv
import json
from pathlib import Path

import httpx
import pytest

from backend.app.agent.fake import FakeLLM
from backend.app.tools import Cache, Toolbox

ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------- scenarios


def test_loads_the_five_scenarios():
    from eval.scenarios import load_scenarios

    scenarios = load_scenarios(ROOT / "eval" / "scenarios")
    assert [s.id for s in scenarios] == ["s1", "s2", "s3", "s4", "s5"]
    s1 = scenarios[0]
    assert "Moalboal" in s1.public_prompt and s1.form["destinations"].startswith("Bali")
    assert any("pescatarian" in fact for fact in s1.persona)
    assert all(len(s.checklist) >= 5 and all(c["id"] and c["text"] for c in s.checklist) for s in scenarios)


# ------------------------------------------------------------------ persona


def test_persona_answers_only_from_hidden_facts():
    from eval.persona import PersonaSimulator
    from eval.scenarios import load_scenarios

    s3 = [s for s in load_scenarios(ROOT / "eval" / "scenarios") if s.id == "s3"][0]
    llm = FakeLLM(["March 27 to April 2, 2027."])
    answer = PersonaSimulator(s3, llm).answer("What are your travel dates?", choices=[])
    assert answer == "March 27 to April 2, 2027."
    prompt = json.dumps(llm.calls[0][0])
    assert "peanut allergy" in prompt and "What are your travel dates?" in prompt
    assert not llm.calls[0][1]  # no tools


# ----------------------------------------------------------------- baseline


def test_baseline_is_a_general_chat_model_with_web_search_and_gets_everything():
    """The baseline: the same model as a general assistant with web search, no interview, validation or ledger."""
    from backend.app.agent.fake import tool_call
    from eval.baseline import run_baseline
    from eval.scenarios import load_scenarios

    s4 = [s for s in load_scenarios(ROOT / "eval" / "scenarios") if s.id == "s4"][0]

    def respond(messages, tools):
        done = [m for m in messages if m.get("role") == "tool"]
        if not done:
            return tool_call("web_search", {"query": "accessible hotels Paris roll-in shower"})
        return "# Plan\nStay at Hotel X."

    llm = FakeLLM(respond)
    plan = run_baseline(s4, llm, judge_toolbox())
    assert plan.startswith("# Plan")
    assert {t["function"]["name"] for t in llm.calls[0][1]} == {"web_search", "fetch_page"}
    prompt = json.dumps(llm.calls[0][0])
    assert s4.public_prompt in prompt
    assert all(fact in prompt for fact in s4.persona)
    assert len(llm.calls[0][0]) == 2  # one system and one user message: no interview


# -------------------------------------------------------------------- judge

PAGE = "<html><title>Louvre tickets</title><body>Full-price ticket: 22 EUR. Free for visitors with disabilities and one companion.</body></html>"


def judge_toolbox():
    def handler(request):
        if request.url.host == "api.tavily.com":
            return httpx.Response(200, json={"results": [{"title": "Louvre", "url": "https://www.louvre.fr/en/visit", "content": "tickets"}]})
        if request.url.host == "www.louvre.fr":
            return httpx.Response(200, html=PAGE)
        return httpx.Response(404)

    return Toolbox(tavily_api_key="k", http=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True), cache=Cache(None))


def test_extract_claims():
    from eval.judge import extract_claims

    llm = FakeLLM([json.dumps({"claims": [{"claim": "Louvre full-price ticket is 22 EUR", "kind": "price", "url": "https://www.louvre.fr/en/visit"}, {"claim": "Louvre is closed on Tuesdays", "kind": "hours", "url": None}]})])
    claims = extract_claims("plan text", llm, max_claims=15)
    assert [c["kind"] for c in claims] == ["price", "hours"]
    assert "plan text" in json.dumps(llm.calls[0][0])


def test_verify_claim_opens_the_cited_page_or_searches():
    from eval.judge import verify_claim

    def respond(messages, tools):
        assert "Full-price ticket: 22 EUR" in json.dumps(messages)  # the judge saw the real page text
        return json.dumps({"verdict": "supported", "evidence_url": "https://www.louvre.fr/en/visit", "reason": "page says 22 EUR"})

    cited = verify_claim({"claim": "Louvre ticket is 22 EUR", "kind": "price", "url": "https://www.louvre.fr/en/visit"}, judge_toolbox(), FakeLLM(respond))
    assert cited["verdict"] == "supported" and cited["evidence_url"] == "https://www.louvre.fr/en/visit"
    searched = verify_claim({"claim": "Louvre ticket is 22 EUR", "kind": "price", "url": None}, judge_toolbox(), FakeLLM(respond))
    assert searched["verdict"] == "supported"


def test_verify_claim_bad_judge_output_is_unverifiable():
    from eval.judge import verify_claim

    out = verify_claim({"claim": "x", "kind": "price", "url": "https://www.louvre.fr/en/visit"}, judge_toolbox(), FakeLLM(lambda m, t: "hmm"))
    assert out["verdict"] == "unverifiable"


def test_score_checklist():
    from eval.judge import score_checklist

    checklist = [{"id": "c1", "text": "Mentions line 14"}, {"id": "c2", "text": "Mentions G7 Access"}]
    llm = FakeLLM([json.dumps({"items": [{"id": "c1", "met": True, "evidence": "line 14 is accessible"}, {"id": "c2", "met": False, "evidence": ""}]})])
    scored = score_checklist("plan", checklist, llm)
    assert [(s["id"], s["met"]) for s in scored] == [("c1", True), ("c2", False)]


# ------------------------------------------------------------- full dry run


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_dry_run_writes_results_sheets_and_summary(tmp_path):
    from eval.run import main
    from eval.summarize import main as summarize

    out = tmp_path / "run"
    assert main(["--fake", "--scenarios", "s1,s3", "--out", str(out), "--seed", "1"]) == 0

    for sid in ("s1", "s3"):
        agent_plan = (out / "plans" / f"{sid}__agent.md").read_text(encoding="utf-8")
        baseline_plan = (out / "plans" / f"{sid}__baseline.md").read_text(encoding="utf-8")
        assert agent_plan.strip() and baseline_plan.strip()
        assert "confirmed" in agent_plan or "estimated" in agent_plan or "unverified" in agent_plan  # statuses are shown
    assert "http" in (out / "plans" / "s1__agent.md").read_text(encoding="utf-8")  # sources are shown

    rows = read_csv(out / "results.csv")
    assert list(rows[0].keys()) == ["scenario", "system", "claims_checked", "claims_supported", "accuracy", "checklist_items", "checklist_met", "coverage", "personalization"]
    assert sorted((r["scenario"], r["system"]) for r in rows) == [("s1", "agent"), ("s1", "baseline"), ("s3", "agent"), ("s3", "baseline")]
    for r in rows:
        assert 0 <= float(r["accuracy"]) <= 1 and 0 <= float(r["coverage"]) <= 1
        assert int(r["checklist_items"]) >= 5

    assert (out / "claims.jsonl").read_text(encoding="utf-8").strip()
    assert (out / "checklist.jsonl").read_text(encoding="utf-8").strip()

    hand = read_csv(out / "handcheck.csv")
    assert list(hand[0].keys()) == ["scenario", "system", "claim", "judge_verdict", "evidence_url", "human_verdict"]
    assert len(hand) <= 8 and all(r["human_verdict"] == "" for r in hand)

    key = json.loads((out / "blind_key.json").read_text(encoding="utf-8"))
    assert set(key) == {"s1", "s3"} and sorted(key["s1"].values()) == ["agent", "baseline"]
    blind_a = (out / "blind" / "s1_A.md").read_text(encoding="utf-8")
    plan_for_a = (out / "plans" / f"s1__{key['s1']['A']}.md").read_text(encoding="utf-8")
    assert blind_a.strip() == plan_for_a.strip() or plan_for_a.strip() in blind_a
    assert "agent" not in (out / "blind" / "s1_A.md").name and "baseline" not in blind_a.lower()[:200]
    ratings = read_csv(out / "ratings.csv")
    assert list(ratings[0].keys()) == ["scenario", "plan", "rating"]
    assert sorted((r["scenario"], r["plan"]) for r in ratings) == [("s1", "A"), ("s1", "B"), ("s3", "A"), ("s3", "B")]

    # the user fills in the sheets, then summarizes
    with open(out / "ratings.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["scenario", "plan", "rating"])
        writer.writeheader()
        for sid in ("s1", "s3"):
            for plan in ("A", "B"):
                writer.writerow({"scenario": sid, "plan": plan, "rating": 5 if key[sid][plan] == "agent" else 2})
    for r in hand:
        r["human_verdict"] = r["judge_verdict"]
    with open(out / "handcheck.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(hand[0].keys()))
        writer.writeheader()
        writer.writerows(hand)

    assert summarize(["--run", str(out)]) == 0
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "agent" in summary and "baseline" in summary
    assert "agreement" in summary.lower() and "100" in summary
    rated = {(r["scenario"], r["system"]): r["personalization"] for r in read_csv(out / "results.csv")}
    assert float(rated[("s1", "agent")]) == 5 and float(rated[("s3", "baseline")]) == 2


def test_dry_run_is_reproducible(tmp_path):
    from eval.run import main

    main(["--fake", "--scenarios", "s2", "--out", str(tmp_path / "a"), "--seed", "3"])
    main(["--fake", "--scenarios", "s2", "--out", str(tmp_path / "b"), "--seed", "3"])
    assert (tmp_path / "a" / "blind_key.json").read_text() == (tmp_path / "b" / "blind_key.json").read_text()
    assert (tmp_path / "a" / "handcheck.csv").read_text() == (tmp_path / "b" / "handcheck.csv").read_text()


# --------------------------------------------------------------- demo mode


def test_demo_mode_runs_the_app_offline(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("TRAVEL_DEMO", "1")
    monkeypatch.setenv("TRIPS_DIR", str(tmp_path / "trips"))
    from backend.app.main import create_app

    client = TestClient(create_app())
    trip_id = client.post("/api/trips", json={"title": "Demo"}).json()["id"]
    form = {"destinations": "Tokyo", "start_date": "2027-03-27", "end_date": "2027-04-02", "travelers": "4", "budget": "6000 USD", "interests": "pokemon", "constraints": ""}
    interview = client.post(f"/api/trips/{trip_id}/interview", json={"form": form, "answers": []}).json()
    assert interview["brief"]["stops"]
    trip = client.post(f"/api/trips/{trip_id}/research?wait=true").json()
    assert {o["category"] for o in trip["options"]} == {"lodging", "activities", "food", "transport"}
    assert any(o["price"]["status"] == "confirmed" for o in trip["options"])
    first = [o["id"] for o in trip["options"] if o["category"] == "activities"][:2]
    for option_id in first:
        client.post(f"/api/trips/{trip_id}/saved", json={"option_id": option_id, "saved": True})
    draft = client.post(f"/api/trips/{trip_id}/itinerary/draft").json()
    assert draft["items"]
