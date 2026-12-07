import { useEffect, useMemo, useRef, useState } from "react";
import { eventsUrl, getEvents, getTrip, setSaved, startResearch } from "../api";
import type { ProgressEvent } from "../api";
import { errorMessage } from "../components";
import type { Category, Option, TabProps, Trip } from "../types";
import { CompareTable } from "./CompareTable";
import { OptionCard } from "./OptionCard";

const CATEGORIES: Category[] = ["lodging", "activities", "food", "transport"];
const MAX_COMPARE = 6;
const MAX_POLLS = 300;

function describeEvent(e: ProgressEvent): string | null {
  const place = [e.city, e.category].filter((x) => typeof x === "string" && x).join(" ");
  switch (e.type) {
    case "research_started":
      return `Started ${e.tasks ?? "?"} research tasks`;
    case "task_started":
      return `Looking into ${place}…`;
    case "task_done":
      return `Found ${e.count ?? 0} options: ${place}`;
    case "task_failed":
      return `Could not research ${place}: ${String(e.error ?? "unknown error")}`;
    case "research_done":
      return "Research finished";
    default:
      return null;
  }
}

export function ResearchTab({ trip, onTripChange }: TabProps) {
  const [running, setRunning] = useState(false);
  const [lines, setLines] = useState<string[]>([]);
  const [tasks, setTasks] = useState({ total: 0, finished: 0 });
  const [error, setError] = useState<string | null>(null);
  const [savedOnly, setSavedOnly] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [comparing, setComparing] = useState(false);

  const tripRef = useRef<Trip>(trip);
  tripRef.current = trip;
  const onChangeRef = useRef(onTripChange);
  onChangeRef.current = onTripChange;
  const stopRef = useRef<(() => void) | null>(null);

  // Bumped whenever the tab unmounts or the trip changes: any async operation that started
  // earlier sees a different generation after its awaits and must do nothing further.
  const genRef = useRef(0);
  useEffect(() => {
    return () => {
      genRef.current += 1;
      stopRef.current?.();
      stopRef.current = null;
    };
  }, [trip.id]);

  function handleEvent(e: ProgressEvent) {
    if (e.type === "research_started") setTasks({ total: Number(e.tasks) || 0, finished: 0 });
    if (e.type === "task_done" || e.type === "task_failed") setTasks((t) => ({ ...t, finished: t.finished + 1 }));
    const line = describeEvent(e);
    if (line) setLines((prev) => [...prev.slice(-19), line]);
  }

  async function refreshTrip(gen: number) {
    try {
      const fresh = await getTrip(tripRef.current.id);
      if (gen !== genRef.current) return;
      onChangeRef.current(fresh);
    } catch (e) {
      if (gen === genRef.current) setError(errorMessage(e));
    }
  }

  function monitor(baseline: number, gen: number) {
    if (gen !== genRef.current) return;
    stopRef.current?.();
    const id = tripRef.current.id;
    let stopped = false;
    let seq = baseline;
    let timer: ReturnType<typeof setInterval> | null = null;
    let source: EventSource | null = null;

    const stop = () => {
      stopped = true;
      if (timer) clearInterval(timer);
      if (source) source.close();
      timer = null;
      source = null;
    };
    const finish = () => {
      if (stopped) return;
      stop();
      setRunning(false);
      void refreshTrip(gen);
    };
    stopRef.current = stop;

    const startPolling = () => {
      if (stopped || timer) return;
      let polls = 0;
      let inFlight = false;
      timer = setInterval(async () => {
        if (inFlight || stopped) return;
        inFlight = true;
        polls += 1;
        try {
          let done = false;
          try {
            for (const e of await getEvents(id, seq)) {
              if (stopped) return;
              if (typeof e.seq === "number") seq = Math.max(seq, e.seq);
              handleEvent(e);
              if (e.type === "research_done") done = true;
            }
          } catch {
            // the events endpoint may be unavailable; the trip refresh below still shows progress
          }
          if (done) {
            finish();
            return;
          }
          const fresh = await getTrip(id);
          if (stopped || gen !== genRef.current) return;
          if (fresh.options.length !== tripRef.current.options.length) onChangeRef.current(fresh);
          if (polls >= MAX_POLLS) {
            stop();
            setRunning(false);
          }
        } catch (e) {
          if (!stopped) setError(errorMessage(e));
        } finally {
          inFlight = false;
        }
      }, 2000);
    };

    if (typeof EventSource !== "undefined") {
      try {
        source = new EventSource(eventsUrl(id, baseline));
        source.onmessage = (msg: MessageEvent) => {
          try {
            const e = JSON.parse(String(msg.data)) as ProgressEvent;
            handleEvent(e);
            if (e.type === "research_done") finish();
          } catch {
            // ignore malformed event
          }
        };
        source.onerror = () => {
          if (stopped) return;
          source?.close();
          source = null;
          startPolling();
        };
        return;
      } catch {
        source = null;
      }
    }
    startPolling();
  }

  async function run(category?: Category) {
    const gen = genRef.current;
    setError(null);
    try {
      let baseline = 0;
      try {
        const history = await getEvents(tripRef.current.id, 0);
        for (const e of history) if (typeof e.seq === "number") baseline = Math.max(baseline, e.seq);
      } catch {
        baseline = 0;
      }
      if (gen !== genRef.current) return;
      await startResearch(tripRef.current.id, category);
      if (gen !== genRef.current) return;
      setLines([]);
      setTasks({ total: 0, finished: 0 });
      setRunning(true);
      monitor(baseline, gen);
    } catch (e) {
      if (gen === genRef.current) setError(errorMessage(e));
    }
  }

  async function toggleSave(optionId: string, saved: boolean) {
    const gen = genRef.current;
    setError(null);
    try {
      const result = await setSaved(tripRef.current.id, optionId, saved);
      if (gen !== genRef.current) return;
      onChangeRef.current({ ...tripRef.current, saved: result.saved });
    } catch (e) {
      if (gen === genRef.current) setError(errorMessage(e));
    }
  }

  function toggleSelected(id: string) {
    setSelected((prev) => {
      if (prev.includes(id)) return prev.filter((x) => x !== id);
      return prev.length >= MAX_COMPARE ? prev : [...prev, id];
    });
  }

  const groups = useMemo(() => {
    const visible = trip.options.filter((o) => !savedOnly || trip.saved.includes(o.id));
    const cities: string[] = [];
    for (const o of visible) if (!cities.includes(o.city)) cities.push(o.city);
    return cities.map((city) => ({
      city,
      categories: CATEGORIES.map((category) => ({
        category,
        options: visible
          .filter((o) => o.city === city && o.category === category)
          .sort((a, b) => (b.fit_score ?? -1) - (a.fit_score ?? -1)),
      })).filter((c) => c.options.length > 0),
    }));
  }, [trip.options, trip.saved, savedOnly]);

  const compared: Option[] = trip.options.filter((o) => selected.includes(o.id));
  const canCompare = compared.length >= 2 && compared.length <= MAX_COMPARE;

  return (
    <div className="research-tab">
      <div className="toolbar">
        <button type="button" className="primary" onClick={() => void run()}>
          Research all
        </button>
        {CATEGORIES.map((c) => (
          <button type="button" key={c} onClick={() => void run(c)}>
            {`Research ${c}`}
          </button>
        ))}
      </div>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {(running || lines.length > 0) && (
        <div className="progress" role="status">
          <strong>
            {running ? "Researching" : "Last research run"}
            {tasks.total > 0 ? ` — ${tasks.finished}/${tasks.total} tasks done` : ""}
          </strong>
          <ul>
            {lines.map((line, i) => (
              <li key={i}>{line}</li>
            ))}
          </ul>
        </div>
      )}
      <div className="toolbar">
        <label className="inline">
          <input type="checkbox" checked={savedOnly} onChange={(e) => setSavedOnly(e.target.checked)} /> Saved only
        </label>
        <button
          type="button"
          disabled={!canCompare}
          onClick={() => setComparing(true)}
          title="Tick 2 to 6 options with their Compare checkbox"
        >
          Compare selected
        </button>
        {comparing && (
          <button type="button" onClick={() => setComparing(false)}>
            Hide comparison
          </button>
        )}
      </div>
      {comparing && canCompare && <CompareTable options={compared} />}
      {trip.options.length === 0 && <p className="muted">No options yet. Run the interview, then press “Research all”.</p>}
      {groups.map((g) => (
        <section key={g.city} className="city-group">
          <h2>{g.city}</h2>
          {g.categories.map((c) => (
            <div key={c.category} className="category-group">
              <h3>{c.category}</h3>
              <div className="cards">
                {c.options.map((o) => (
                  <div key={o.id} className="card-wrap">
                    <label className="inline compare-box">
                      <input
                        type="checkbox"
                        checked={selected.includes(o.id)}
                        onChange={() => toggleSelected(o.id)}
                      />
                      {` Compare ${o.name}`}
                    </label>
                    <OptionCard option={o} saved={trip.saved.includes(o.id)} onToggleSave={toggleSave} />
                  </div>
                ))}
              </div>
            </div>
          ))}
        </section>
      ))}
    </div>
  );
}
