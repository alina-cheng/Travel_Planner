# Travel Planner — a research & validation agent for trip planning

CSE 490 Project 10. A travel research agent that **interviews** the traveller, **researches**
lodging, activities, food and transport across every stop, **validates** each claim against its
source (labelling it confirmed / estimated / unverified), and turns the options the user saves
into an **itinerary on a map and a calendar** that is re-checked after every edit.

It is evaluated against the same model used as a plain chatbot (no tools) on 5 travel scenarios,
measuring factual accuracy, constraint coverage, and personalization.

> **Status:** in progress. The build harness is set up; the app is being built milestone by
> milestone (see [plan.md](plan.md)). App run instructions will be filled in by milestone M7.

## Repository layout

| Path | What it is |
|---|---|
| [plan.md](plan.md) | Full design and build plan: architecture, contracts, scenarios, metrics, milestones |
| [p10_criteria.txt](p10_criteria.txt) | Assignment criteria |
| [harness/](harness/) | The course agent harness (from P08), extended to build this project |
| `backend/` | FastAPI app and agents *(built in M1–M4)* |
| `frontend/` | React + Vite UI: Interview, Research, Itinerary tabs *(M5)* |
| `eval/` | Scenarios, baseline runner, judge, results *(M6)* |
| `tests/acceptance/` | Fixed acceptance tests each milestone must pass |
| `build/` | Milestone specs and build state for the `/build` command |

## Architecture (summary)

```
Interview form ─▶ Interviewer agent ─▶ TripBrief (+ conflicts, follow-up questions)
                                          │
                                          ▼
                  Planner ─▶ Researchers in parallel (lodging · activities · food · transport)
                                          │      tools: web_search, fetch_page, geocode, travel_time
                                          ▼
                  Validator ─▶ options with per-field status + sources + gaps
                                          │
                                          ▼
     Research tab (cards, compare, fit score) ─▶ Itinerary tab (map + calendar, schedule checker)
```

Course concepts used: multi-agent orchestration, tool calling, system prompts, skills, hooks
(cache, rate limits, source ledger), and a decision model (weighted fit score). See
[plan.md](plan.md) §2.

## Requirements

- Python 3.12
- Node.js 20+ and npm
- A course LiteLLM key (`LITELLM_BASE_URL`, `LITELLM_API_KEY`)
- A [Tavily](https://tavily.com) API key (free tier) for web search

## Setup

```bash
# 1. keys
cp .env.example .env                 # app keys: LiteLLM + Tavily
cp harness/.env.example harness/.env # harness keys: LiteLLM

# 2. harness environment
python3.12 -m venv harness/.venv-harness
harness/.venv-harness/bin/pip install -r harness/requirements.txt

# 3. app environment (the builder installs app packages into it)
python3.12 -m venv .venv
```

## Running the harness

Run it from the project root so its file and command tools work on this project:

```bash
harness/.venv-harness/bin/python harness/harness.py
```

Harness additions for this project (see [harness/harness.py](harness/harness.py)):

- **Tools:** `edit_file`, `list_files`, `search_code`, and `run_command` (no shell; allowlisted
  programs and packages; runs in the project `.venv` with keys removed from the environment).
- **Roles:** `builder` (implements a milestone) and `reviewer` (a different model, fresh context,
  read-only; returns an APPROVE / REQUEST_CHANGES / ESCALATE verdict).
- **Hooks:** agents cannot write protected paths (acceptance tests, `harness/`, `build/`,
  `eval/scenarios/`, keys); every file change is logged to `harness/trace.jsonl`.
- **No agent commits:** `git commit`, `push`, `reset` and `checkout` are refused for every agent.
  `/build` stages each reviewer-approved milestone, writes `build/COMMIT_MSG.txt` describing
  what each staged milestone changed, and waits for you to run `git commit -F build/COMMIT_MSG.txt`.
  Backend and frontend milestones run in parallel lanes that own separate folders.
- **Context compaction:** old tool results are shortened in long build turns.

## Running the app

*To be written in milestone M7.*

## Evaluation

*To be written in milestone M6.* Scenarios: island hopping (Philippines), solo Peru, family Tokyo,
wheelchair-accessible Paris, honeymoon Egypt — see [plan.md](plan.md) §5.
