# M4b — Evidence-backed research

Binding contract: `tests/acceptance/test_m4b.py`. The M1–M4 acceptance tests must still pass;
`test_m3.py` was updated for the stricter evidence rule (quotes required; one non-official page gives
`reported`). Read them all first.

**The rule this milestone exists for:** every fact shown to the traveller is backed by a verbatim
quote from a web page the agent actually opened, with the page's URL, and *code* — not the model —
decides the status. A fact that cannot be backed that way is never presented as found: it is
`estimated` (the agent's own estimate, with its stated basis) or `unverified` (with the reason in `gaps`).

## Sub-steps (run the M1–M4 and M4b acceptance tests after each)

### 1. Contract changes — `backend/app/models.py`
- `Status = Literal["confirmed", "reported", "estimated", "unverified"]`.
- `Claim` gains `quote: str | None = None` (verbatim text from the page), `basis: str | None = None`
  (why an estimate is reasonable), `source_quality: Literal["official", "third_party"] | None = None`
  (set by code), `corroborated_by: list[str] = []` (URLs of independent pages that agree; kept only
  when they pass the checks below).
- `Option` gains `website: str | None = None` (the place's own site, if any), `duration: Claim`
  (visit/ride length evidence; `est_duration_min` stays the number used for scheduling),
  `viable: bool | None = None`, `viability: list[str] = []` (reasons it does not fit the brief),
  `travel_from_lodging: TravelInfo | None = None`.
- `TravelInfo`: `from_option_id`, `from_name`, `minutes: int`, `km: float`, `mode: "walking" | "driving"`,
  `source: "osrm" | "haversine"`, `status: "estimated"`.
- `Advisory`: `country`, `topic: Literal["entry", "health", "weather", "holidays", "safety", "customs",
  "booking", "money", "transport", "other"]`, `title`, `severity: Literal["info", "warning", "blocker"]`,
  `detail: Claim`.
- `Trip` gains `hidden: list[str] = []` and `essentials: list[Advisory] = []`.

### 2. Evidence checks (deterministic) — `backend/app/agents/evidence.py`
- `normalize_text(s)`: Unicode NFKC; lowercase; map typographic quotes to `"`/`'` and dashes
  (– — ‐ ‑ −) to `-`; collapse all whitespace (incl. NBSP) to single spaces; strip.
- `numbers_in(s) -> list[str]` in order of appearance: times `H:MM`/`HH:MM` as `"{int(h)}:{mm}"`; other
  numbers with thousands separators removed (`"1,000"` → `"1000"`, keep decimals).
- `registrable_domain(url)`: host without `www.`; keep the last two labels, or three when the TLD is a
  2-letter country code and the second-level label is one of `co, com, go, gov, gob, gouv, ac, or, ne,
  org, net, edu` (`shop.pokemon.co.jp` → `pokemon.co.jp`).
- `short_name(name)`: remove parenthesised parts, cut at the first `" - "`, `" – "`, `" and "`, `" & "`
  or `","`, strip.
- `names_place(text, option)`: at least half (rounded up, minimum 1) of the short name's words of 4+
  letters appear in `normalize_text(text)`.
- `source_quality(url, option, ledger)`: `"official"` when the domain is a government domain (TLD `gov`,
  or a second-level `gov/go/gob/gouv/govt`, e.g. `mofa.go.jp`, `state.gov`, `france-visas.gouv.fr`), or
  when `registrable_domain(url) == registrable_domain(option.website)`, that domain is not an
  aggregator/review/booking/social site (tripadvisor, booking, agoda, expedia, hotels, hostelworld,
  airbnb, klook, viator, getyourguide, yelp, google, facebook, instagram, tiktok, youtube, wikipedia,
  reddit, timeout, lonelyplanet …), and some fetched page on that domain `names_place`. Else `"third_party"`.
- `verify_claim(name, claim, option, ledger) -> (Claim, gaps)` — the status is decided here:
  1. No value → unchanged.
  2. With a `quote` and `source_url`: **unverified** unless all hold — the page was fetched
     (`ledger.fetched`); the normalized quote is at least 12 characters and 2 words and is a substring of
     the normalized page text; every `numbers_in(value)` appears in `numbers_in(quote)`; when the value
     has no numbers, at least half of its words of 4+ letters appear in the normalized quote. If all hold:
     `source_quality` is set; **confirmed** when official, or when at least one `corroborated_by` page
     passes (fetched; a different registrable domain from `source_url` and from the other corroborators;
     `names_place`; contains every number of the value, or half its 4+ letter words) — failing
     corroborators are removed; otherwise **reported**.
  3. Without a quote: **estimated** if the model said `estimated` and gave a `basis`; otherwise **unverified**.
  Every downgrade adds a gap naming the field and the reason ("price: quote not found on the page").
- `verify_option(option, ledger) -> Option`: `enforce_sources` (M1) first, then `verify_claim` for
  `price, hours, age_restriction, accessibility, address, duration`; returns a copy. Advisories use
  `verify_claim` on `detail` with the advisory's country as the "place" (government sources are official).

### 3. Prompts, skills, validator
- Researcher prompt + skills: for every field give `value`, `source_url` and a **verbatim** `quote`
  copied from the opened page (one or two sentences); `website` when the place has its own site; open the
  official site when one exists; add `corroborated_by` URLs only for pages actually opened that state the
  same fact; use `estimated` + `basis` only when no page states it; never invent URLs or quotes. Record
  `est_duration_min` and `duration`; transport: departure times/frequency in `hours`.
- Validator: for claims not yet `confirmed`, fetch up to 2 more pages (claim `source_url`s, then
  `sources`, then one `web_search` for "<short name> <field> <city>") and let the model return
  `{"fields": {name: {value, status, source_url, quote, corroborated_by}}, "gaps": []}`. Always finish
  with `verify_option`. Budget: at most 3 fetches and 1 search per option.

### 4. Viability — `backend/app/agents/viability.py`
`assess_viability(option, brief) -> (viable: bool, reasons: list[str])`, using claim values whatever their status:
- **age**: a minimum age parsed from `age_restriction` ("12 and over", "12+", "ages 12 and up",
  "minimum age 12", "12 years and older", "over 12") above the youngest traveller's age → not viable.
- **closed**: `open_hours` present and closed on every day of the trip (or of the option's stop).
- **budget**: `price_usd` above 3× the category's daily allowance per person (M4 scoring shares).
- **access**: a mobility need in the brief (wheelchair/mobility/stroller/stairs) and negative accessibility
  wording (M4 scoring list).
Unknown information is never a reason; reasons are short sentences naming the rule ("Minimum age 13;
youngest traveller is 11").

### 5. At least 3 viable options, and "find more" — `backend/app/agents/researcher.py`
- `research_until_viable(task, brief, llm, toolbox, ledger, min_viable=3, max_batches=3, on_event=None)`:
  run `research` batches until at least `min_viable` options are viable, a batch adds no new viable
  option, or `max_batches` is reached. Batch 2+ gets the line
  `Already found (do not repeat): <names>` and the reasons earlier options were not viable, after the
  `Task:` line. Drop duplicates (same normalized short name). Apply `verify_option`, `assess_viability`
  and `locate` to every option. Keep non-viable options (flagged).
- The pipeline uses it for every task. `POST /api/trips/{id}/research/more?city=&category=&wait=`
  runs one more round for that (city, category) asking for at least 3 *new* viable options and keeps the
  existing ones.
- Efficiency: search results and pages are cached (M2); `CallCap` per batch stays 6 searches + 6 fetches.

### 6. Geocoding real names (carry-over from the live check after M4)
- `Toolbox.geocode`: when Nominatim has no result (or fails), try Photon once
  (`https://photon.komoot.io/api/?q=...&limit=1`, same User-Agent; `features[0].geometry.coordinates`
  is `[lng, lat]`); add `"source": "nominatim" | "photon"`. The 1/s limit is for Nominatim. M2 tests stay green.
- `locate(option, brief, toolbox) -> Option`: if no coordinates, try in order, skipping queries already
  tried: `short_name + city + country`; the `address` value without floor/unit prefixes (+ country);
  the full name + city + country. Reject results more than 100 km from the stop centre
  (`"{city}, {country}"`, geocoded once and cached). Nothing found → gap `"Location not found on the map"`.

### 7. Essentials — `backend/app/agents/essentials.py`
`research_essentials(brief, llm, toolbox, ledger) -> list[Advisory]`: one agent per country in the
brief with the toolbox tools plus `submit_essentials(advisories)`. It covers: entry/visa for the
travellers' nationality (ask the brief/origin), weather/season for the dates, public holidays and
closures on the dates, safety, customs/dress, money, and what must be booked ahead. Prefer government
and official tourism sources. Every advisory's `detail` is checked with `verify_claim`.
`POST /api/trips/{id}/essentials?wait=` stores and returns `{"essentials": [...]}` (202 without wait).
Not part of `run_research` (its events must not change).

### 8. Travel time from lodging, hiding
- When the saved options change or research finishes: for each city with a saved lodging (the first
  saved one) set every other option's `travel_from_lodging`: walking when the straight-line distance is
  ≤ 1.2 km (haversine), else `toolbox.travel_time` driving. Clear it when no lodging is saved.
- `POST /api/trips/{id}/hidden` `{option_id, hidden}` → `{"hidden": [...]}`. Hidden options are excluded
  from compare (400) and from itinerary drafting; they stay in `trip.options`.
- Interviewer prompt: ask the travellers' nationality (for entry rules) when unknown.

## Done when
M1–M4 and M4b acceptance tests pass. Statuses are decided by code; no test calls the network.
