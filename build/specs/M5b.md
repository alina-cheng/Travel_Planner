# M5b — Frontend for evidence, viability, essentials, budget, brief editing and itinerary editing

Binding contract: `frontend/src/__acceptance__/m5b.test.tsx` plus all M5 acceptance tests (they must
still pass unchanged). The backend contract is in `build/specs/M4b.md` and `build/specs/M4c.md`; you
own `frontend/` only.

## Sub-steps (after each: `npm run build` and `npx vitest run` in `frontend/`)

### 1. Types and API
- `types.ts`: `Status` adds `"reported"`; `Claim` adds `quote`, `basis`, `source_quality`,
  `corroborated_by`; `Option` adds `website`, `duration`, `departures`, `viable`, `viability`,
  `travel_from_lodging`; `Advisory`; `TripBrief` adds `day_start`, `day_end`, `max_transit_min_per_day`,
  `pace`; `ItineraryItem` adds `timing`, `timing_notes`; `Unscheduled`; `Trip` adds `hidden`,
  `essentials`, `unscheduled`; `Budget` summary; `EditResult {items, issues, unscheduled, budget}`.
  Every new field is optional when reading (older trips and the M5 fixtures lack them).
- `api.ts`: `findMore(id, city, category)`, `setHidden(id, optionId, hidden)`, `runEssentials(id)`,
  `getBudget(id)`, `replanDay(id, day)`, `swapItem(id, itemId, optionId)`, `removeItem(id, itemId)`,
  `addItem(id, optionId, day)` — paths, methods and bodies exactly as the test expects.
- Status badge colours: confirmed green, reported blue, estimated amber, unverified grey.

### 2. Evidence on every field (`OptionCard`)
- Each claim row shows: value, status badge (text exactly the status), the **verbatim quote** in a
  `<q>` (rendered once), a source-quality badge (`official` / `third-party`), and a link to the source.
  The link `href` is a text-fragment link to the quoted passage:
  `` `${source_url}#:~:text=${encodeURIComponent(quote).replace(/-/g, "%2D")}` `` (plain `source_url` without
  a quote); link text = the source's domain, `target="_blank" rel="noopener noreferrer"`. Corroborating
  URLs are listed as "also stated by …" links. An estimate shows its `basis` ("Estimate: typical visit
  length"). A **Duration** row appears when `duration` is present.
- Viability: `data-viable` on the article (`"true"`/`"false"`, omitted when unknown); non-viable cards
  are visually muted with a "Doesn't fit your brief" box listing `viability` reasons.
- `travel_from_lodging`: one line "{minutes} min {by car|on foot} from {from_name} (estimated, {source})".
- Prop `onToggleHide?(id, hidden)` → a **Hide** / **Unhide** button (only when the prop is given).
- Keep everything the M5 tests rely on (e.g. exactly one element with the text of each status that
  appears once, the Save button, `Fit N`).

### 3. Research tab
- Keep a local copy of the trip (initialised from props, updated from API responses, re-synced when
  `props.trip` changes) so hide/find-more results show immediately; call `onTripChange` after changes.
- Per (city, category) group: **Find more {category} in {city}** → `findMore`.
- Hidden options are not shown unless **Show hidden** (checkbox) is ticked.
- **Budget bar** (`getBudget` on mount and after saves): "Estimated total $X of $Y — within budget /
  over budget / budget unknown", a note that it is an estimate, unknown-price items listed. Not a table.
- **Essentials** panel: shows `trip.essentials`; **Check essentials** → `runEssentials` → advisories
  grouped by country/topic with severity, value, quote, status and source link (same evidence
  rendering as claims). Not a table.
- "Research all" also starts essentials when none exist yet.

### 4. Brief editor (Interview tab)
- **Edit brief** button opens an editor (closed by default, so the M5 label rules still hold) with:
  **Day starts at** (time), **Back by** (time), **Max transit per day (minutes)** (number), **Pace**
  (select: relaxed / moderate / packed), and priority sliders **Importance of price**, **Importance of
  interests**, **Importance of accessibility**, **Importance of being close by** (0–1, step 0.1).
- **Save brief** → `updateBrief(trip.id, {...trip.brief, ...edits})` (numbers as numbers), then
  `onTripChange`.

### 5. Itinerary tab
- `toCalendarEvents` adds `extendedProps.timing`, `extendedProps.timing_notes`, and
  `classNames: ["timing-<timing>"]`; placeholder events look different (dashed border, "≈" in the title
  tooltip) and estimated ones slightly muted; a legend explains the four timings.
- `CalendarView` props add `onEventClick(id)` and `onEventResize(id, start, end)` (FullCalendar
  `eventClick` / `eventResize`); events are resizable.
- Resize or drag → update that item (`locked: true`) → `saveItinerary` → show issues.
- Clicking an event opens a details `<section aria-label="{option name}">` (role region) showing the
  timing and its notes, travel from the previous place, a **Swap with** select of the other saved
  non-lodging options and a **Swap** button (`swapItem`), and **Remove** (`removeItem`). The panel stays
  open after a swap and closes when its item is removed.
- `<section aria-label="Not scheduled">`: each unscheduled option with its reason, a select
  **Day for {name}** (the trip's days) and **Add {name}** (`addItem`).
- A select **Day to re-plan** and a **Re-plan day** button (`replanDay`).
- `MapView` gets `lodging` markers (saved lodging with coordinates, a distinct bed icon) besides the
  numbered visit markers.
- The budget bar also appears here. Every action's result (`EditResult`) updates items, issues,
  unscheduled and budget; errors are shown (`role="alert"`), never unhandled.

## Done when
`npm run build` and `npx vitest run` pass, including every M5 acceptance test.
