import { useEffect, useMemo, useRef, useState } from "react";
import { draftItinerary, getTrip, saveItinerary } from "../api";
import { errorMessage } from "../components";
import type { CheckIssue, ItineraryItem, Option, TabProps } from "../types";
import { CalendarView } from "./CalendarView";
import { IssuesPanel } from "./IssuesPanel";
import { MapView } from "./MapView";
import { earliestDay, moveItem, toCalendarEvents, toMarkers } from "./schedule";

export function ItineraryTab({ trip, onTripChange }: TabProps) {
  const [items, setItems] = useState<ItineraryItem[]>(trip.itinerary);
  const [issues, setIssues] = useState<CheckIssue[]>(trip.issues);
  const [focusDate, setFocusDate] = useState<string>(
    () => earliestDay(trip.itinerary) ?? trip.brief.start_date ?? new Date().toISOString().slice(0, 10),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const itemsRef = useRef(items);
  itemsRef.current = items;

  const optionsById = useMemo(() => {
    const map: Record<string, Option> = {};
    for (const o of trip.options) map[o.id] = o;
    return map;
  }, [trip.options]);
  const events = useMemo(() => toCalendarEvents(items, optionsById), [items, optionsById]);
  const markers = useMemo(() => toMarkers(items, optionsById), [items, optionsById]);
  const lodging = trip.options.filter((o) => o.category === "lodging" && trip.saved.includes(o.id));

  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  async function refresh() {
    const fresh = await getTrip(trip.id);
    if (!alive.current) return;
    onTripChange(fresh);
  }

  async function draft() {
    setBusy(true);
    setError(null);
    try {
      const result = await draftItinerary(trip.id);
      if (!alive.current) return;
      setItems(result.items);
      setIssues(result.issues);
      const day = earliestDay(result.items);
      if (day) setFocusDate(day);
      await refresh();
    } catch (e) {
      if (alive.current) setError(errorMessage(e));
    } finally {
      if (alive.current) setBusy(false);
    }
  }

  async function onEventMove(id: string, newStart: string) {
    const previous = itemsRef.current;
    const next = moveItem(previous, id, newStart);
    setItems(next);
    setError(null);
    try {
      const result = await saveItinerary(trip.id, next);
      if (!alive.current) return;
      setItems(result.items);
      setIssues(result.issues);
      await refresh();
    } catch (e) {
      if (!alive.current) return;
      setItems(previous);
      setError(errorMessage(e));
    }
  }

  return (
    <div className="itinerary-tab">
      <div className="toolbar">
        <button type="button" className="primary" onClick={draft} disabled={busy}>
          Auto-draft itinerary
        </button>
        <span className="muted">Drag an event in the calendar to move it; the plan is re-checked each time.</span>
      </div>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {items.length === 0 && (
        <p className="muted">Save a few activities and restaurants in Research, then draft an itinerary.</p>
      )}
      <div className="itinerary-grid">
        <div className="itinerary-main">
          <CalendarView events={events} initialDate={focusDate} onEventMove={onEventMove} />
          <MapView markers={markers} />
        </div>
        <aside className="itinerary-side">
          <IssuesPanel issues={issues} />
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
