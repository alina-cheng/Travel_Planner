# M4c — Itinerary chained from research and the traveller's criteria; budget; constraint checks

Binding contract: `tests/acceptance/test_m4c.py` (and M1–M4b, with `test_m4.py`'s drafter test
updated to the new contract). Read them first.

**The rule:** there are no fixed time slots. The agent decides which day each saved option goes on
and in what order; code computes every time from researched availability and durations, travel times
and the traveller's criteria. Anything assumed is labelled, and anything that does not fit is listed
with its reason.

## Sub-steps (run the M1–M4c acceptance tests after each)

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
