# M4c — Itinerary chained from research and the traveller's criteria; budget; constraint checks

Binding contract: `tests/acceptance/test_m4c.py` (and M1–M4b, with `test_m4.py`'s drafter test
updated to the new contract). Read them first.

**The rule:** there are no fixed time slots. The agent decides which day each saved option goes on
and in what order; code computes every time from researched availability and durations, travel times
and the traveller's criteria. Anything assumed is labelled, and anything that does not fit is listed
with its reason.

## Sub-steps (run the M1–M4c acceptance tests after each)

### 0. Carry-over fixes from the live check after M4b
A live run (haiku + Tavily, Tokyo) showed three defects in approved M4b code. Fix them first, each with
offline unit tests in `tests/unit/test_m4c_step0.py` (FakeLLM and fake toolboxes only; no network). The
evidence status rules (confirmed / reported / estimated / unverified) do not change.

**0a. Reworded quotes — `backend/app/agents/evidence.py`.** The model often reorders or adds words to a
quote (live example: value "Adult ¥1,000 (about $6.26)", quote "Adult $6.26 (¥1,000), ages 19 and over",
page text "Ghibli Museum, Mitaka $6.26 (¥1,000) for ages 19 and over, down to $0.63 (¥100) at ages 4 to 6").
When the page was opened and the quote meets the minimum length but is not a substring of the page:
- Search the page text (whitespace collapsed) for the shortest run of consecutive words, at most 60 words,
  that (1) supports the value by the existing `_supported` rule (every number in the value; with no
  numbers, at least half its key words), and (2) contains a majority (more than half) of the quote's
  key words (`_WORD_RE`), or every number in the quote when it has no key words. Rule (2) keeps the match on the
  passage the model was quoting, and a quote that adds a claim the page lacks ("at the door") stays unverified.
- Widen that run to the enclosing sentence (`.`, `!`, `?`, `。` or the text edge), capped at 300 characters
  (when over the cap, keep the run plus up to 10 words of context on each side).
- Replace the claim's `quote` with that exact page text. Then apply the usual source-quality and
  corroboration rules. If nothing qualifies, it stays "quote not found on the page".
- This applies everywhere `verify_claim` is used (option fields and essentials). Tests:
  - the Ghibli example becomes `reported`, and its new quote is a substring of the page;
  - a quote whose words are not on the page stays unverified;
  - a value number absent from the page stays unverified;
  - the 300-character cap holds;
  - exact quotes behave as before.

**0b. Official sites — `backend/app/prompts/researcher.md` (prompt only).** For each place, search
"<name> official site" and open the place's own site before third-party pages. Set `website` to that site,
and quote facts from it when it states them. Use the third-party pages only to fill what the official site
lacks, or to corroborate. Leave `website` empty when no official site exists; never guess it. No
deterministic website inference: a look-alike domain (e.g. a fan site named after the place) would be
promoted to "official" and make facts "confirmed" wrongly.

**0c. Essentials came back empty with no error — `essentials.py`, `researcher.py`, `agent/loop.py`.**
The live trace was not kept. These are the code paths that can return nothing silently; close each:
- **Submit tools never hit the tool cap.** `max_tool_calls` (12) equals the search + fetch caps (6 + 6),
  and the submit call counts too, so an agent that uses its whole research budget is refused when it
  submits. Add `Agent(..., uncapped=())`: tool names in it are not counted or refused by
  `max_tool_calls`. Pass `uncapped=("submit_essentials",)` and `("submit_options",)`. Test: 6 searches,
  6 fetches, then a submit is accepted.
- **One nudge when nothing was submitted.** Add `Agent(..., finish_check=None)`: a callable returning a
  message or None. When the model replies without tool calls and `finish_check()` returns a message, append it
  as a user message and continue, at most once per run. The researcher and essentials agents use it: "You have
  not submitted any <options|advisories>. Call submit_<...> now with what you found; mark unbacked facts
  estimated with a basis." Test: an agent that answers in text first, then submits after the nudge, yields
  its items. An agent that never submits makes exactly one extra model call.
- **Accept a JSON-encoded array.** If the `advisories` / `options` argument is a string that parses to a
  list, use the parsed list. Test it.
- **Make an empty result visible.** When a country yields no advisories, because of an exception or
  because nothing was accepted, `research_essentials` returns one Advisory for it:
  - `topic="other"`, `severity="warning"`;
  - `title="Essentials not found for <country>"`;
  - `detail` is an unverified claim saying the research found nothing and to check the government travel
    advice;
  - `gaps` holds the reason (the exception type and message, or "the agent submitted no advisories
    (stopped: <reason>)").
  Log it at WARNING. Tests cover both causes.

### 1. Contract changes — `backend/app/models.py`
- `TripBrief` gains `day_start: str | None` ("HH:MM"), `day_end: str | None` (back at the lodging by),
  `max_transit_min_per_day: int | None`, `pace: Literal["relaxed", "moderate", "packed"] | None`.
  The interviewer asks for them (daily rhythm) and fills them.
- `Option` gains `departures: list[str] = []` (researched departure times "HH:MM" for transport).
- `ItineraryItem` gains `timing: Literal["researched", "estimated", "placeholder", "user"] = "estimated"`
  and `timing_notes: list[str] = []`.
- `Unscheduled`: `option_id`, `reason`. `Trip` gains `unscheduled: list[Unscheduled] = []`.
- `CheckIssue.kind` adds `"day_window"`, `"transit_limit"`, `"age"`, `"access"`, `"over_budget"`.
- Researcher transport skill: fill `departures` from the quoted timetable.

### 2. The chainer (deterministic) — `backend/app/itinerary.py`
`chain_day(day, options, brief, travel, lodging=None, locked=()) -> (items, unscheduled)`:
- Day window: `brief.day_start` / `brief.day_end`; when missing use 09:00 / 21:00 and add a placeholder
  note ("Day start time not given; assumed 09:00 — set it in the brief") to the first/last item.
- Locked items keep their times and are obstacles; others are chained in the given order into the gaps.
- For each option: earliest = previous end (or day start) + travel from the previous place (the lodging
  for the first item when one is given; `travel(a, b)` minutes). Start = earliest, moved later to:
  the opening time of a weekday `open_hours` range that can hold the whole visit; for transport with
  `departures`, the first departure ≥ earliest. Duration = `est_duration_min`; with none, a placeholder
  (activities 120, food 75, transport 120 min) and a note "Duration not found in research; assumed N minutes".
- Food without `open_hours`: start no earlier than 11:30 for the first meal of the day and 18:00 for a
  later one, with an `estimated` note "Meal time follows typical lunch/dinner hours".
- Unscheduled (with the reason) when: closed that weekday ("Closed on Tuesdays" / "Closed at that
  time"), or the visit plus travel back to the lodging would end after the day end ("Does not fit before
  21:00"), or it would overlap a locked item and no later gap fits.
- `timing`: `placeholder` if any placeholder was used for the item (duration, day window on the
  first/last item, missing departure time for transport — note "Departure time not found; check the
  timetable"); else `researched` when the duration claim and (if present) the hours claim are
  `confirmed`/`reported`; else `estimated` (add the duration `basis` as a note).
- `travel_from_prev_min` set for every item.

### 3. Agent planning with self-repair — `plan_itinerary(trip, llm=None, travel=None) -> DraftResult`
(`DraftResult`: `items`, `unscheduled`, `issues`). Saved, not hidden, non-lodging options.
- Stop days: as in M4 (nights; last stop to the end). Lodging per stop = first saved lodging in that city.
- **Agent path**: one call with the brief (travellers with ages and notes, constraints, interests, pace,
  day window, transit limit, budget), the stop days, the lodging per stop (name, coordinates), every
  option (id, name, category, city, duration and its status, `open_hours`, `hours` value, `departures`,
  `transport_notes`, fit score, viability) and a travel-time table in minutes between all of them and the
  lodging. Reply JSON `{"days": {"YYYY-MM-DD": [option ids in order]}}`. Drop unknown ids / days.
  Chain every day; run `check_itinerary`; if there are issues or unscheduled options, send them back once
  (`"Fix these: ..."` listing each issue message and each unscheduled option as "<name>: <reason>") and chain the new plan; keep the version
  with fewer (issues + unscheduled). Invalid replies → the fallback.
- **Fallback (no model)**: per stop, transport first on the stop's first day; then activities by fit
  score spread over the stop's days (never on a day the option is closed), each day ordered nearest-neighbour from the lodging by `travel`;
  food inserted after the first activity that ends at or after 11:30 and at the end of the day. Then chain.
  No fixed clock times.
- Saved options not placed → `unscheduled` ("Not placed by the planner"). `draft_itinerary(...)` returns
  `plan_itinerary(...).items` (M4 compatibility).
- `travel` defaults to haversine × 1.3 at 30 km/h when no toolbox; the API uses the toolbox
  (walking ≤ 1.2 km, else OSRM driving), cached.

### 4. Checker additions — `backend/app/checker.py`
- `day_window`: an item starting before `day_start` or ending after `day_end` (only when set).
- `transit_limit`: sum of travel minutes in a day above `max_transit_min_per_day` — between items, plus
  the legs from and back to the lodging only when `check_itinerary(..., lodging={city: Option})` is
  given (new optional keyword; the API passes it).
- `age`: a scheduled option's minimum age (M4b parser) above the youngest traveller.
- `access`: a mobility need and negative accessibility wording on a scheduled option.
The M4 checker tests must still produce exactly the kinds they expect.

### 5. Budget — `backend/app/budget.py`
`budget_summary(trip, toolbox=None) -> dict`: lines for saved, not hidden options —
lodging `price_usd × nights at its stop × travellers` (per night per person), others
`price_usd × travellers` (× number of times scheduled for food, at least 1); `total_usd`; `budget_usd`
(per-person budgets × travellers; non-USD via `Toolbox.fx_rate(base, "USD")` using
`https://api.frankfurter.app/latest?from=GBP&to=USD`, ECB rates, cached; `fx_source` names it and the
date); `status` `within` / `over` / `unknown`; `status_label: "estimated"`; `unknown` = option ids without
a price. `GET /api/trips/{id}/budget`. An `over_budget` issue is added to API results when over.

### 6. Editing API (all return `{"items", "issues", "unscheduled", "budget"}` and save the trip)
- `POST /api/trips/{id}/itinerary/draft` (agent path with `deps.llm`).
- `PUT /api/trips/{id}/itinerary` `{items}`: items whose times differ from the stored ones get
  `locked=true`, `timing="user"`, note "Set by you".
- `POST /itinerary/replan` `{day}`: re-chain that day's unlocked items (agent order kept) around locked ones.
- `POST /itinerary/swap` `{item_id, option_id}`: the item keeps its id and position with the new option;
  the new option's duration applies; re-chain that day's later unlocked items. A swapped item is never
  dropped: if it breaks a rule, that is reported in `issues`.
- `DELETE /itinerary/items/{item_id}`: remove; the option goes to `unscheduled` with "Removed by you".
- `POST /itinerary/add` `{option_id, day}`: chain it after that day's last item (never dropped; rule
  breaks are reported in `issues`); remove it from `unscheduled`.
- `POST /itinerary/check` `{items}` → `{"issues"}` (not saved), as before.

## Done when
M1–M4c acceptance tests pass.
