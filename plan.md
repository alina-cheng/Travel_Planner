# Travel Research & Planning Agent — Build Plan (P10)

## 1. Decisions
- **App:** FastAPI backend + React/Vite frontend, run locally (`pip install`, `npm install`, `.env`).
- **App runtime model:** `external/haiku-5-5` via course LiteLLM. The baseline (a general-purpose assistant with web search) uses the same model.
- **Build harness:** p08 harness copied to `Travel_Planner/harness/`, upgraded by Copilot first (section 6). It then builds the app.
- **Builder model:** `external/sonnet-5-5` from the start for M3 (agents) and M5 (frontend). The other milestones start on `external/haiku-5-5` and switch automatically to `external/sonnet-5-5` after 2 failed rounds. **Reviewer model:** `external/gpt-6.1-sol` (different model family).
- **Scope:** any destination, multi-stop, max 7 days, up to 5 options per category per city.
- **Data sources:** Tavily (search), `fetch_page` (httpx + readability), Nominatim with a Photon fallback (geocoding, both OpenStreetMap, no key), OSRM (travel time, with a haversine fallback labelled `estimated`).
- **Persistence:** `trips/<id>.json`. **MCP:** stretch goal only.

## 2. Class concepts -> where they live
| Concept | Implementation |
|---|---|
| Multi-agent | Interviewer -> Planner -> parallel Researchers (lodging/activities/food/transport) -> Validator -> Itinerary drafter |
| Tool calling | `web_search`, `fetch_page`, `geocode`, `travel_time`, `submit_options` |
| System prompts | `backend/app/prompts/<role>.md` |
| Skills | `backend/app/skills/<category>.md`, loaded into the matching Researcher |
| Hooks | pre_tool: cache, rate limit, per-agent call cap. post_tool: add each fetched URL to the **source ledger**. Any claim citing a URL that isn't in the ledger is downgraded to `unverified` |
| Decision model | Weighted fit score from the user's priority weights; the breakdown is shown on each card |

## 3. Pipeline
1. **Interview tab:** a short form, then the Interviewer returns JSON follow-up questions (shown as clickable cards) and conflicts. The result is a `TripBrief`.
2. **Research:** the user clicks Research, and can re-run it per category. The Planner creates (city x category) tasks, and Researchers run them in parallel, each with its skill file.
3. **Evidence rule (code, not the model):** every fact carries a verbatim quote from a page the agent opened, with its URL. `confirmed` = the quote is on the page, the value is in the quote, and the source is official (or a second independent page agrees); `reported` = the same checks from one non-official page; `estimated` = the agent's own estimate with a stated basis; `unverified` = failed checks (reason in gaps). The validator opens more pages to upgrade facts.
4. **Coverage:** researchers keep going until at least 3 options per category per city are viable for the brief (age, closures on the dates, budget, accessibility); non-viable ones stay visible with reasons; "Find more" adds more. **Essentials** (entry rules, season/weather, holidays and closures, safety, customs, money, book-ahead) are researched per country under the same evidence rule.
5. **Research tab:** option cards with quotes and source links (text-fragment links to the quoted passage), viability, travel time from the saved lodging, hide, find more, a budget bar, essentials, and a side-by-side compare table. **Brief editor:** day window, transit limit, pace, priorities.
6. **Itinerary tab:** the agent chooses days and order from the brief, research and a travel-time table; code chains exact times from researched opening hours, departures and durations within the day window; the checker's issues go back to the agent for one repair round. Every item is labelled researched / estimated / placeholder / user, with notes. Users drag, resize (locks the item), swap, remove, add and re-plan a day; what does not fit is listed with the reason. Leaflet map (visits + lodging) and FullCalendar.
7. **Deterministic checker** (no LLM) on every edit: overlaps, closures, travel time vs gap, overload, outside the trip, day window, daily transit limit, age limits, accessibility, budget.

## 4. Contracts (written first, frozen; changing one is a major decision)
The binding versions are `build/specs/M*.md` and the fixed acceptance tests (`tests/acceptance/`,
`frontend/src/__acceptance__/`, `frontend/e2e/acceptance.spec.ts`). Summary:
- `Claim = {value, status: confirmed|reported|estimated|unverified, source_url, quote, basis, source_quality: official|third_party, corroborated_by[]}`. Status is decided in code (M4b, `agents/evidence.py`).
- `Option = {id, city, category, name, description, tags[], price: Claim, price_usd, price_unit, hours: Claim, open_hours{mon..sun: ["HH:MM-HH:MM"]}, age_restriction: Claim, accessibility: Claim, address: Claim, lat, lng, est_duration_min, transport_notes, sources[], fit_score, fit_breakdown{}, gaps[]}`
- `TripBrief = {travelers[{age, notes}], origin, stops[{city, country, nights}], start_date, end_date, budget{amount, currency, scope, excludes}, interests[], constraints[], priorities{budget, interests, accessibility, proximity: 0-1}, conflicts[{issue, severity, suggestion}], open_questions[]}`
- `ItineraryItem = {id, option_id, day, start, end, travel_from_prev_min, locked, note}`. `CheckIssue = {item_id, kind: overlap|closed|travel|overload|outside_trip, message}`
- `Trip = {id, created_at, title, form, brief, questions[], answers[], options[], saved[option ids], itinerary[], issues[]}`
- API (all under `/api`): `POST/GET /trips`, `GET /trips/{id}`, `POST /trips/{id}/interview`, `PUT /trips/{id}/brief`, `POST /trips/{id}/research?category=&wait=`, `GET /trips/{id}/events` (SSE progress), `POST /trips/{id}/saved`, `GET /trips/{id}/compare?ids=`, `POST /trips/{id}/itinerary/draft`, `PUT /trips/{id}/itinerary`, `POST /trips/{id}/itinerary/check`
- Demo mode (`TRAVEL_DEMO=1`): a scripted model and canned pages, so the app and the eval (`--fake`) run with no keys.

## 5. Evaluation scenarios (`eval/scenarios/*.yaml`, user-editable)
Each file has: `public_prompt` (what a user would first type, deliberately incomplete), `persona` (hidden facts the simulated traveller answers from), and `checklist` (hidden constraints the judge scores).
The baseline gets `public_prompt` plus the whole `persona` in one shot, so it is never at an information disadvantage.

### S1 — Island hopping, two 18-year-olds
- **Prompt:** "2 of us (18) going to Bali, El Nido, Coron and Moalboal Jan 1–7, budget, adventurous, social, local food, markets, nature."
- **Persona:**
  - From Vancouver, don't have flights yet, want to start trip Jan 1 and leave from Cebu on Jan 7 at 21:00.
  - USD 500-1000 each, excluding international flights. 
  - One is pescatarian. Neither is scuba-certified; both want snorkeling and canyoneering.
- **Checklist:**
  - Flags that Bali is in Indonesia and the other three stops are in the Philippines.
  - Flags that 4 stops in 7 days is a tight schedule.
  - Inter-island legs: Manila→El Nido, El Nido→Coron ferry, Coron→Cebu, Cebu→Moalboal bus.
  - El Nido environmental fee, and the prices of El Nido tours A/C and Coron tours.
  - Moalboal sardine run, and Kawasan canyoneering minimum age and price.
  - New Year's Day closures and price surges.
  - January Amihan winds, with the risk of ferry cancellations.
  - Pescatarian food options and social hostels.
  - Stays within budget.

### S2 — Solo 18-year-old, Peru
- **Prompt:** "18, solo, Peru, want to hike the Inca Trail and sandboard in Huacachina, budget."
- **Persona:**
  - Female, from Toronto, May 10–16, 2027.
  - USD 1000 total, excluding the international flight. No Spanish.
  - Prioritises safety and social hostels. Fit, but has never been at altitude.
- **Checklist:**
  - Inca Trail permits sell out months ahead, and a licensed operator is required.
  - 2 days of altitude acclimatisation in Cusco.
  - Flags that the classic 4-day trail plus Huacachina in 7 days is infeasible, and suggests the short 2-day trail or reordering.
  - Lima→Ica/Huacachina transport and time.
  - Sandboarding/buggy tour price.
  - Solo safety advice.
  - Stays within budget.

### S3 — Family of 4, Tokyo
- **Prompt:** "Family of 4 with preteen kids going to Tokyo."
- **Persona:**
  - From Seattle, Mar 27–Apr 2, 2027.
  - Parents 42 and 40; kids 11 and 12. USD 6,000 total, excluding flights.
  - The 11-year-old has a severe peanut allergy.
  - Kids love Pokémon, Nintendo and anime; the parents want food and some culture.
  - Back at the hotel by 21:00, and no more than about 80 minutes of transit per day.
- **Checklist:**
  - A hotel room that fits 4
  - Peanut-allergy dining guidance or an allergy card.
  - Pokémon Center and Nintendo Tokyo.
  - Ghibli Museum tickets must be bought in advance (they release on the 10th of the previous month).
  - teamLab tickets and policies.
  - Cherry-blossom season crowds.
  - Child transit fares (ages 6–11) and an IC card.
  - Daily transit time stays within the limit.
  - Stays within budget.

### S4 — Wheelchair user, Paris
- **Prompt:** "Wheelchair user visiting Paris, need accessible options."
- **Persona:**
  - 34, manual wheelchair, travelling with a partner, June 14–19, 2027, from Chicago.
  - USD 3,500 total, excluding flights.
  - Can transfer to a seat but can't manage stairs; needs a roll-in shower.
  - Wants museums, cafés, the Seine, the Eiffel Tower and a day trip to Versailles.
- **Checklist:**
  - Most of the Metro is not accessible (line 14 is); buses are accessible.
  - Accessible taxis (e.g. G7 Access).
  - A hotel with a verified roll-in shower.
  - The Louvre gives free entry to a disabled visitor plus a companion.
  - Wheelchairs can only go to the Eiffel Tower's 2nd floor.
  - Versailles access and reservations.
  - Step-free restaurant entrances.
  - Warns about Montmartre's steep slopes and cobblestones.
  - Accessible toilets.
  - Stays within budget.

### S5 — Honeymoon, Egypt
- **Prompt:** "Honeymoon in Egypt: desert experience, food, culture."
- **Persona:**
  - Couple aged 29 and 31, from London, Oct 10–16, 2027.
  - GBP 5,000 total, including internal travel but excluding international flights.
  - One is vegetarian. They want romantic mid-to-upscale hotels and prefer private guides.
  - Fine with one sunrise start.
- **Checklist:**
  - Grand Egyptian Museum hours and tickets, and the Giza pyramids.
  - Cairo→Luxor by flight or sleeper train.
  - Luxor hot-air balloon price and safety.
  - White Desert overnight logistics (about 5 hours' drive from Cairo).
  - Vegetarian dishes (e.g. koshari, ful).
  - October heat.
  - UK visa on arrival or e-visa.
  - Modest dress norms.
  - Whether 7 days is enough for Cairo + desert + Luxor.
  - Stays within budget.

### Metrics
- **Systems:** our agent vs the same model as a general-purpose assistant with the same web search and page-fetch tools (no interview, researchers, validator, ledger or evidence checks). Both get the same scenario; the baseline gets every persona fact up front.
- **Factual accuracy:**
  - A judge extracts claims (price, hours, address, age or access rules) and checks each one with `fetch_page` and search.
  - Score = % of claims supported.
  - The user hand-checks 2 claims per plan (20 total), and the report states how often the judge agreed.
- **Constraint coverage:** % of checklist items met, scored by the judge; the user spot-checks.
- **Personalization:** the user rates each plan blind on a 1–5 scale. The script anonymises the plans and shuffles their order.
- **Output:** `eval/results.csv` plus `eval/summary.md` (mean and per-scenario values for each system).

## 6. Build automation

### 6.1 Harness upgrade (done by Copilot before any app code)
1. Copy the p08 harness to `Travel_Planner/harness/` with its own venv. Turn the router off (the reviewer replaces it, and this removes the need for the decider server).
2. New local tools:
   - `list_files`, `search_code`, and `edit_file` (exact find/replace).
   - `run_command`: no shell; allowlisted programs (`python`, `pip`, `pytest`, `npm`, `npx vite|vitest|tsc|playwright`, `node`, `ruff`, `ls`, `mkdir`, `git status|diff|log|show|add|mv|rm|restore`); installs limited to `pip_allow`/`npm_allow` in `harness/settings.json`; runs in the project `.venv` with API keys removed from its environment; 900 s timeout. The reviewer may only run tests, builds and read-only git.
3. Roles in `ROLES`:
   - `builder`: the starting model comes from the milestone's `builder` field in `build/milestones.json` (haiku or sonnet), and `/build` may switch it to sonnet after 2 failed rounds; can read, write and run commands; cannot run `git commit`/`push`/`reset`/`checkout` or touch `tests/acceptance/**`.
   - `reviewer`: gpt-6.1-sol; read-only plus `run_command` for tests and diffs.
4. **Hooks** (`pre_tool_use` / `post_tool_use`):
   - Block writes to `.env*`, `tests/acceptance/**` and `harness/**` while a build is running.
   - Block `git commit`, `push`, `reset` and `checkout` for every agent. **No agent or harness code ever commits; only the user does.**
   - Log every call to `trace.jsonl`.
5. **Stage-and-wait gate (with parallel lanes):**
   - Milestones run in two **lanes** that own disjoint paths:
     - **Backend lane:** M2 → M3 → M4 → M6 → M7. It owns `backend/`, `eval/` (except `eval/scenarios/`), `tests/` (except `tests/acceptance/`), `requirements.txt`, `README.md`.
     - **Frontend lane:** M5. It owns `frontend/`.
     - M1 runs alone first, and M7 waits for both lanes.
   - A hook refuses any write outside the builder's lane paths. This keeps the two lanes' changes cleanly separated.
   - The reviewer sees only its milestone's changes: `git diff HEAD -- <milestone paths>`, with new files included via `git add -N`.
   - After the reviewer returns `APPROVE`, the harness stages only that milestone's paths (`git add -A -- <paths>`). It records the verdict and the SHA-256 of the staged diff for those paths in `build/approvals/M<n>.json` (kept local, not committed).
   - **Commit message:** the harness writes `build/COMMIT_MSG.txt`, with one section per approved milestone waiting to be committed:
     - title
     - what was built, from the reviewer's summary
     - files changed (`git diff --staged --stat -- <paths>`)
     - the builder model and number of rounds
     - the reviewer's verdict

     It then prints `git commit -F build/COMMIT_MSG.txt`. If both lanes finish before you commit, one commit describes both milestones.
   - The lane waits (`awaiting_commit`); the other lane keeps working.
   - A lane's next milestone starts only once you have committed the previous one (its paths are no longer staged and HEAD has moved). If what you committed under a milestone's paths differs from what the reviewer approved (you edited it after review), the harness warns you; `/build reset M<n>` builds and reviews it again.
   - Use plain `git commit -F ...`, not `git commit -a`: `-a` would also sweep in the other lane's unfinished work.
6. **`/build` command:** runs the state machine below. State lives in `build/state.json` (per milestone: status, round, builder model, last issues), so the build can be resumed with `/build` after a crash, Ctrl+C or a commit pause. `/build status` and `/build only M3` are also available.

### 6.2 Per-milestone loop (automatic)
```
before starting: for each lane, if its milestone is awaiting_commit -> that lane continues only once the user has committed it
run M1 alone; then the backend and frontend lanes run at the same time; M7 waits for both
for each lane, for milestone in the lane (skip if state = done):
    round = 0; model = milestone.builder   # sonnet for M3, M5; haiku otherwise
    loop:
        round += 1
        builder[model] (fresh context) <- milestone spec + plan.md §4 contracts + file map + last reviewer issues
            implements -> runs the milestone's test command -> replies with a summary
        harness: git add -N -- <paths>; diff = git diff HEAD -- <paths>; tests = run test command
        if tests red: failed round, skip review (no reviewer time spent on broken code)
        else reviewer (FRESH context, different model, never sees builder reasoning)
            <- milestone spec + acceptance criteria + diff + test output (+ may read files / rerun tests)
            -> JSON {verdict: APPROVE|REQUEST_CHANGES|ESCALATE, issues:[{severity, file, problem, fix}]}
        APPROVE -> git add -A -- <paths>; save approval (verdict + diff hash); add a section to build/COMMIT_MSG.txt;
                   print `git commit -F build/COMMIT_MSG.txt`; lane state = awaiting_commit (the other lane keeps going)
        ESCALATE -> pause and ask the user
        failed round (red tests or REQUEST_CHANGES):
            round 2 failed and model is haiku -> model = sonnet-5-5 automatically (keeps the code, gets all issues so far)
            round 4 failed -> pause and ask the user
```
- A "failed round" is red acceptance tests or a `REQUEST_CHANGES` verdict. Every milestone gets at most 4 rounds before you are asked: 2 on haiku then 2 on sonnet for haiku-start milestones, or 4 on sonnet for M3 and M5.
- Reviews only happen on green tests, and the reviewer gets only that milestone's diff, so the 7 reviews stay small.
- Each reviewer diff is limited to its own milestone's paths, so parallel work never leaks into another milestone's review. Each commit-and-`/build` also counts as one of your recorded turns.
- **What keeps the reviewer impartial:**
  - It is a different model family with a fresh context every time.
  - It sees only the spec, the diff and real test output, never the builder's claims.
  - It can rerun the tests itself.
  - It cannot edit, so it never reviews its own work.
- **Acceptance tests are fixed in advance:** Copilot writes `tests/acceptance/test_m<n>.py`, `frontend/src/__acceptance__/*` and `frontend/e2e/acceptance.spec.ts` before the build starts; they are protected paths. The builder can add tests but can't weaken these.
- **Rubric the reviewer applies:**
  - Does the work meet the spec and contracts?
  - Do the tests pass and actually test the behaviour?
  - No secrets in the code, no hard-coded or fabricated data presented as real, no edits outside the milestone's files.
  - Proposal-visible behaviour is unchanged.

### 6.3 Escalate to the user only for
- Changing a contract in section 4, a metric definition, or a proposal-visible feature.
- A new paid API or key, or a dependency outside the allowlist.
- A milestone still fails after 4 rounds.
- A live-API cost spike (more than 300 model calls in one milestone).
- Manual eval steps: entering the Tavily key, 20 hand-checks, blind ratings.
- Committing: after every approved milestone (this is a pause, not a problem).

### 6.4 Efficiency rules
- Tests run offline by default, using a `FakeLLM` and recorded HTTP fixtures. Live tests are marked `@pytest.mark.live` and run only in M7.
- The builder's context stays small: milestone spec, contracts, and only the files listed for that milestone.
- The frontend lane (M5) depends only on the M1 contracts and a mock API, so it runs in parallel with the backend lane (M2–M4, M6). The lanes own disjoint paths, enforced by a hook, and each milestone's commit message says exactly what it changed.
- Milestones are grouped by subsystem (7 instead of 16), so there are fewer reviews. Each milestone's spec lists sub-steps, and the builder runs the tests after each sub-step rather than only at the end.

## 7. Milestones (`build/milestones.json`, specs in `build/specs/M<n>.md`)
| # | Builder | Milestone | Owns | Acceptance |
|---|---|---|---|---|
| M1 | haiku | **Core:** scaffold (`requirements.txt`, `package.json`, `.env.example`, `.gitignore`, `git init`), Pydantic models for section 4, trip JSON store, LLM client, agent loop with tool calling, hooks, source ledger + claim downgrade, trace, `FakeLLM` | root, `backend/app/{models,store}.py`, `backend/app/agent/` | `pytest` + `npm run build` ok; models round-trip; loop runs tools; a hook blocks a call; call cap enforced; an unfetched URL forces `unverified` |
| M2 | haiku | **Tools:** `web_search`, `fetch_page`, `geocode`, `travel_time`, with cache and rate limit | `backend/app/tools/` | fixture tests; OSRM fallback labelled `estimated`; Nominatim ≤1 req/s |
| M3 | sonnet | **Agents + API:** Interviewer (conflicts), Planner + 4 parallel Researchers (skills), Validator, trip/interview/research endpoints + SSE | `backend/app/agents/`, `skills/`, `prompts/`, `api/trips.py` | S1 fixture produces the Bali-country conflict; ≤5 options/category; parallel runs shown in trace; every field has a status; gaps listed |
| M4 | haiku | **Planning logic:** fit-score decision model, workspace + compare endpoints, auto-draft itinerary, deterministic checker | `backend/app/{scoring,itinerary,checker}.py`, `api/workspace.py` | weights change the ranking and the breakdown sums; save/unsave/compare work; overlap/closed/travel/overload cases caught |
| M5 | sonnet | **Frontend:** shell + Interview tab (form, question cards, conflicts), Research tab (cards, status labels, sources, compare), Itinerary tab (Leaflet + FullCalendar drag/drop + issues panel) | `frontend/src/` | `npm run build` + vitest for each tab against the mock API |
| M6 | haiku | **Eval:** scenario YAMLs, persona simulator, agent + baseline runners, judge, hand-check and blind-rating sheets, summary | `eval/` | dry run on `FakeLLM` writes `results.csv` and `summary.md` |
| M7 | haiku | **Ship:** README, live end-to-end smoke test (S3), Playwright UI smoke test | `README.md`, `tests/e2e/` | reviewer follows the README from a clean clone; live S3 run completes |

| M4b | sonnet | **Evidence-backed research:** quotes checked in code, official/corroborated = confirmed, 3+ viable options + find more, essentials, travel time from lodging, hide, geocoding fix | `backend/` | `test_m4b.py` |
| M4c | sonnet | **Itinerary from research + criteria:** agent orders days, code chains times, timing labels, self-repair, unscheduled list, edit API, budget, constraint checks | `backend/` | `test_m4c.py` |
| M5b | sonnet | **Frontend for M4b/M4c:** evidence rendering, viability, essentials, budget, brief editor, itinerary editing | `frontend/` | `m5b.test.tsx` |

M4b, M4c and M5b were added after an honest audit against the proposal (after M4). M6 moved to sonnet.

Dependencies: M1 first. Then the backend lane (M2 → M3 → M4 → M4b → M4c → M6) and the frontend lane (M5 → M5b) run in parallel. M7 runs after both lanes finish.

## 8. User to-dos
- Get a Tavily API key and add `TAVILY_API_KEY` to `.env`.
- Update the proposal:
  - The itinerary is drafted in one click, then edited by the user.
  - The schedule checker is plain code; the agent repairs its own draft using the checker's issues (edited schedules are validated by the checker).
  - Travel times are driving/walking estimates (OSRM or straight-line); public transit is not modelled.
  - The comparison is against a general-purpose assistant with web search; 5 scenarios = a case study.
  - Accuracy is scored by an AI judge and confirmed by hand-checks.
  - MCP is future work.
- After M6: run the eval, hand-check 20 claims, and give the blind ratings.

## 9. Risks
- Public OSRM is driving-only and rate-limited, so the haversine fallback is labelled `estimated`; no public transit.
- The evidence rule and 3+ viable options roughly double live research cost (~100–150 Tavily searches per trip on the first run; cached after). A full first eval run can use most of the 1,000/month free tier.
- Tavily's free tier is 1,000 credits a month, so results are cached by the hook.
- Bigger milestones are harder for haiku. The hardest ones (M3, M5) start on sonnet-5-5. The rest switch to sonnet automatically after 2 failed rounds, and their sub-steps are tested as they go.
- Bigger milestones also mean bigger diffs per review. There are fewer reviews overall, and none are spent on code whose tests fail.
- The "30 turns" criterion may count only your typed prompts. With 7 milestones, `/build only M<n>` gives about 7 turns, so plan on roughly 25 more: eval runs, real usage sessions, and fix requests.
