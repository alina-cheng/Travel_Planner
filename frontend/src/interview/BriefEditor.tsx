import { useState } from "react";
import { updateBrief } from "../api";
import { errorMessage } from "../components";
import type { Pace, Priorities, Trip, TripBrief } from "../types";

const PRIORITIES: { key: keyof Priorities; label: string }[] = [
  { key: "budget", label: "Importance of price" },
  { key: "interests", label: "Importance of interests" },
  { key: "accessibility", label: "Importance of accessibility" },
  { key: "proximity", label: "Importance of being close by" },
];

interface Props {
  brief: TripBrief;
  tripId: string;
  onSaved: (trip: Trip) => void;
  onClose: () => void;
  isAlive: () => boolean;
}

/** Day window, transit limit, pace and priority weights; saved with PUT /brief. */
export function BriefEditor({ brief, tripId, onSaved, onClose, isAlive }: Props) {
  const [dayStart, setDayStart] = useState(brief.day_start ?? "");
  const [dayEnd, setDayEnd] = useState(brief.day_end ?? "");
  const [transit, setTransit] = useState(brief.max_transit_min_per_day != null ? String(brief.max_transit_min_per_day) : "");
  const [pace, setPace] = useState<string>(brief.pace ?? "");
  const [priorities, setPriorities] = useState<Priorities>({ ...brief.priorities });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save() {
    setBusy(true);
    setError(null);
    const minutes = transit.trim() === "" ? null : Number(transit);
    const edits: Partial<TripBrief> = {
      day_start: dayStart || null,
      day_end: dayEnd || null,
      max_transit_min_per_day: minutes != null && Number.isFinite(minutes) ? minutes : null,
      pace: (pace || null) as Pace | null,
      priorities: {
        budget: Number(priorities.budget),
        interests: Number(priorities.interests),
        accessibility: Number(priorities.accessibility),
        proximity: Number(priorities.proximity),
      },
    };
    try {
      const saved = await updateBrief(tripId, { ...brief, ...edits });
      if (!isAlive()) return;
      onSaved(saved);
      onClose();
    } catch (e) {
      if (isAlive()) setError(errorMessage(e));
    } finally {
      if (isAlive()) setBusy(false);
    }
  }

  return (
    <section className="brief-editor" aria-label="Brief editor">
      <h3>Edit brief</h3>
      <div className="field">
        <label htmlFor="brief-day-start">Day starts at</label>
        <input id="brief-day-start" type="time" value={dayStart} onChange={(e) => setDayStart(e.target.value)} />
      </div>
      <div className="field">
        <label htmlFor="brief-day-end">Back by</label>
        <input id="brief-day-end" type="time" value={dayEnd} onChange={(e) => setDayEnd(e.target.value)} />
      </div>
      <div className="field">
        <label htmlFor="brief-transit">Max transit per day (minutes)</label>
        <input id="brief-transit" type="number" min={0} step={5} value={transit} onChange={(e) => setTransit(e.target.value)} />
      </div>
      <div className="field">
        <label htmlFor="brief-pace">Pace</label>
        <select id="brief-pace" value={pace} onChange={(e) => setPace(e.target.value)}>
          <option value="">Not set</option>
          <option value="relaxed">relaxed</option>
          <option value="moderate">moderate</option>
          <option value="packed">packed</option>
        </select>
      </div>
      {PRIORITIES.map((p) => (
        <div className="field" key={p.key}>
          <label htmlFor={`brief-prio-${p.key}`}>{p.label}</label>
          <input
            id={`brief-prio-${p.key}`}
            type="range"
            min={0}
            max={1}
            step={0.1}
            value={priorities[p.key]}
            onChange={(e) => setPriorities({ ...priorities, [p.key]: Number(e.target.value) })}
          />
        </div>
      ))}
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      <div className="toolbar">
        <button type="button" className="primary" disabled={busy} onClick={() => void save()}>
          Save brief
        </button>
        <button type="button" disabled={busy} onClick={onClose}>
          Cancel
        </button>
      </div>
    </section>
  );
}
