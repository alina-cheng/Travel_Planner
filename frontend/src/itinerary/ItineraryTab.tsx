import { useEffect, useMemo, useRef, useState } from "react";
import { addItem, draftItinerary, getBudget, getTrip, removeItem, replanDay, saveItinerary, swapItem } from "../api";
import { BudgetBar } from "../budget";
import { errorMessage } from "../components";
import type { BudgetSummary, CheckIssue, ItineraryItem, Option, TabProps, Timing, Unscheduled } from "../types";
import { CalendarView } from "./CalendarView";
import { IssuesPanel } from "./IssuesPanel";
import { MapView } from "./MapView";
import {
  TIMING_LABELS,
  daysBetween,
  earliestDay,
  moveItem,
  resizeItem,
  toCalendarEvents,
  toLodgingMarkers,
  toMarkers,
} from "./schedule";

interface Result {
  items: ItineraryItem[];
  issues?: CheckIssue[];
  unscheduled?: Unscheduled[];
  budget?: BudgetSummary | null;
}

const TIMINGS: Timing[] = ["researched", "estimated", "placeholder", "user"];

export function ItineraryTab({ trip, onTripChange }: TabProps) {
  const [items, setItems] = useState<ItineraryItem[]>(trip.itinerary);
  const [issues, setIssues] = useState<CheckIssue[]>(trip.issues);
  const [unscheduled, setUnscheduled] = useState<Unscheduled[]>(trip.unscheduled ?? []);
  const [budget, setBudget] = useState<BudgetSummary | null>(null);
  const [focusDate, setFocusDate] = useState<string>(
    () => earliestDay(trip.itinerary) ?? trip.brief.start_date ?? new Date().toISOString().slice(0, 10),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [swapTo, setSwapTo] = useState("");
  const [addDay, setAddDay] = useState<Record<string, string>>({});
  const [replanChoice, setReplanChoice] = useState("");
  const itemsRef = useRef(items);
  itemsRef.current = items;
  // The itinerary as last accepted by the server; queued edits are built from this.
  const committed = useRef<ItineraryItem[]>(trip.itinerary);
  const queue = useRef<Promise<void>>(Promise.resolve());

  const optionsById = useMemo(() => {
    const map: Record<string, Option> = {};
    for (const o of trip.options) map[o.id] = o;
    return map;
  }, [trip.options]);
  const events = useMemo(() => toCalendarEvents(items, optionsById), [items, optionsById]);
  const markers = useMemo(() => toMarkers(items, optionsById), [items, optionsById]);
  const lodgingMarkers = useMemo(() => toLodgingMarkers(trip.options, trip.saved), [trip.options, trip.saved]);
  const lodging = trip.options.filter((o) => o.category === "lodging" && trip.saved.includes(o.id));
  const names = useMemo(() => {
    const map: Record<string, string> = {};
    for (const o of trip.options) map[o.id] = o.name;
    return map;
  }, [trip.options]);

  const days = useMemo(() => {
    const set = new Set<string>(daysBetween(trip.brief.start_date, trip.brief.end_date));
    for (const i of items) set.add(i.day.slice(0, 10));
    return [...set].sort();
  }, [trip.brief.start_date, trip.brief.end_date, items]);

  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    void refreshBudget();
    return () => {
      alive.current = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function refreshBudget() {
    try {
      const b = await getBudget(trip.id);
      if (alive.current) setBudget(b);
    } catch (e) {
      if (alive.current) setError(errorMessage(e));
    }
  }

  async function refresh() {
    try {
      const fresh = await getTrip(trip.id);
      if (!alive.current) return;
      onTripChange(fresh);
    } catch (e) {
      if (alive.current) setError(errorMessage(e));
    }
  }

  /** Show the outcome of any edit: items, issues, what is not scheduled and the budget. */
  function applyResult(result: Result) {
    committed.current = result.items;
    setItems(result.items);
    setIssues(result.issues ?? []);
    if (result.unscheduled) setUnscheduled(result.unscheduled);
    if (result.budget) setBudget(result.budget);
    else void refreshBudget();
  }

  /**
   * Every itinerary change (draft, move, resize, swap, remove, add, re-plan) goes through this queue and runs
   * one at a time. A job is built when it runs, so it starts from the latest itinerary the server accepted
   * (never from a snapshot taken earlier). A job may return null to do nothing.
   */
  function runAction(job: () => Promise<Result> | null, opts: { onDone?: (r: Result) => void; onSettled?: () => void } = {}) {
    setError(null);
    queue.current = queue.current.then(async () => {
      if (!alive.current) return;
      try {
        const pending = job();
        if (!pending) {
          setItems([...committed.current]);
          return;
        }
        const result = await pending;
        if (!alive.current) return;
        applyResult(result);
        opts.onDone?.(result);
        await refresh();
      } catch (e) {
        if (!alive.current) return;
        setItems([...committed.current]);
        setError(errorMessage(e));
      } finally {
        if (alive.current) opts.onSettled?.();
      }
    });
  }

  function draft() {
    setBusy(true);
    runAction(() => draftItinerary(trip.id), {
      onDone: (result) => {
        const day = earliestDay(result.items);
        if (day) setFocusDate(day);
      },
      onSettled: () => setBusy(false),
    });
  }

  /** Show an edit at once; the save itself is computed from the latest accepted itinerary when its turn comes. */
  function saveEdited(edit: (items: ItineraryItem[]) => ItineraryItem[], id: string) {
    setItems(edit(itemsRef.current));
    runAction(() => {
      const base = committed.current;
      if (!base.some((i) => i.id === id)) return null; // it was removed or replaced meanwhile
      return saveItinerary(trip.id, edit(base));
    });
  }

  function onEventMove(id: string, newStart: string) {
    saveEdited((list) => moveItem(list, id, newStart), id);
  }

  function onEventResize(id: string, start: string, end: string) {
    saveEdited((list) => resizeItem(list, id, start, end), id);
  }

  function onEventClick(id: string) {
    setSelectedId(id);
    setSwapTo("");
  }

  const selected = items.find((i) => i.id === selectedId) ?? null;
  const selectedOption = selected ? optionsById[selected.option_id] : undefined;
  const swapChoices = selected
    ? trip.options.filter((o) => trip.saved.includes(o.id) && o.category !== "lodging" && o.id !== selected.option_id)
    : [];
  const replanValue = replanChoice || days[0] || "";

  return (
    <div className="itinerary-tab">
      <div className="toolbar">
        <button type="button" className="primary" onClick={draft} disabled={busy}>
          Auto-draft itinerary
        </button>
        <span className="muted">
          Drag an event to move it, drag its bottom edge to resize it, or click it for details. Edited events are locked; the plan is
          re-checked each time.
        </span>
      </div>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      <BudgetBar budget={budget} names={names} />
      {items.length === 0 && (
        <p className="muted">Save a few activities and restaurants in Research, then draft an itinerary.</p>
      )}
      <div className="toolbar">
        <label htmlFor="replan-day">Day to re-plan</label>
        <select id="replan-day" value={replanValue} onChange={(e) => setReplanChoice(e.target.value)}>
          {days.map((d) => (
            <option key={d} value={d}>
              {d}
            </option>
          ))}
        </select>
        <button
          type="button"
          disabled={!replanValue}
          onClick={() => runAction(() => replanDay(trip.id, replanValue))}
        >
          Re-plan day
        </button>
      </div>
      <div className="itinerary-grid">
        <div className="itinerary-main">
          <ul className="legend" aria-label="Timing legend">
            {TIMINGS.map((t) => (
              <li key={t}>
                <span className={`legend-swatch timing-${t}`} aria-hidden="true" />
                {TIMING_LABELS[t]}
              </li>
            ))}
          </ul>
          <CalendarView
            events={events}
            initialDate={focusDate}
            onEventMove={onEventMove}
            onEventClick={onEventClick}
            onEventResize={onEventResize}
          />
          {selected && (
            <section className="item-details" aria-label={selectedOption ? selectedOption.name : selected.option_id}>
              <h3>{selectedOption ? selectedOption.name : selected.option_id}</h3>
              <p>
                {`${selected.start.slice(0, 10)} ${selected.start.slice(11, 16)}–${selected.end.slice(11, 16)}`}
                {selected.locked ? " (locked)" : ""}
              </p>
              <p>
                <strong>{`Timing: ${selected.timing ?? "estimated"}`}</strong>
              </p>
              {(selected.timing_notes ?? []).length > 0 && (
                <ul>
                  {(selected.timing_notes ?? []).map((n, i) => (
                    <li key={i}>{n}</li>
                  ))}
                </ul>
              )}
              {selected.note && <p className="muted">{selected.note}</p>}
              <p>
                {selected.travel_from_prev_min != null
                  ? `Travel from the previous place: ${selected.travel_from_prev_min} min`
                  : "Travel from the previous place: not known"}
              </p>
              <div className="row">
                <label htmlFor="swap-with">Swap with</label>
                <select id="swap-with" value={swapTo} onChange={(e) => setSwapTo(e.target.value)}>
                  <option value="">Choose a saved option…</option>
                  {swapChoices.map((o) => (
                    <option key={o.id} value={o.id}>
                      {o.name}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  disabled={!swapTo}
                  onClick={() => {
                    const itemId = selected.id;
                    const optionId = swapTo;
                    runAction(() => swapItem(trip.id, itemId, optionId));
                  }}
                >
                  Swap
                </button>
                <button
                  type="button"
                  onClick={() => {
                    const itemId = selected.id;
                    runAction(() => removeItem(trip.id, itemId));
                  }}
                >
                  Remove
                </button>
                <button type="button" onClick={() => setSelectedId(null)}>
                  Close
                </button>
              </div>
            </section>
          )}
          <MapView markers={markers} lodging={lodgingMarkers} />
        </div>
        <aside className="itinerary-side">
          <IssuesPanel issues={issues} />
          <section aria-label="Not scheduled">
            <h3>Not scheduled</h3>
            {unscheduled.length === 0 ? (
              <p className="muted">Everything saved is on the calendar.</p>
            ) : (
              <ul className="plain-list">
                {unscheduled.map((u) => {
                  const name = names[u.option_id] ?? u.option_id;
                  const day = addDay[u.option_id] ?? days[0] ?? "";
                  return (
                    <li key={u.option_id} className="unscheduled-item">
                      <strong>{name}</strong>
                      <span className="muted">{u.reason}</span>
                      <select
                        aria-label={`Day for ${name}`}
                        value={day}
                        onChange={(e) => setAddDay({ ...addDay, [u.option_id]: e.target.value })}
                      >
                        {days.map((d) => (
                          <option key={d} value={d}>
                            {d}
                          </option>
                        ))}
                      </select>
                      <button
                        type="button"
                        disabled={!day}
                        onClick={() => runAction(() => addItem(trip.id, u.option_id, day))}
                      >
                        {`Add ${name}`}
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
          <section>
            <h3>Saved lodging</h3>
            {lodging.length === 0 ? (
              <p className="muted">No lodging saved yet.</p>
            ) : (
              <ul>
                {lodging.map((o) => (
                  <li key={o.id}>
                    <strong>{o.name}</strong> <span className="muted">{o.city}</span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </aside>
      </div>
    </div>
  );
}
