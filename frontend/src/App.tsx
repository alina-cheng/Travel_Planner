import { useEffect, useRef, useState } from "react";
import { createTrip, getTrip, listTrips } from "./api";
import { errorMessage } from "./components";
import { InterviewTab } from "./interview/InterviewTab";
import { ItineraryTab } from "./itinerary/ItineraryTab";
import { ResearchTab } from "./research/ResearchTab";
import type { Trip } from "./types";

type TabId = "interview" | "research" | "itinerary";
const TABS: { id: TabId; label: string }[] = [
  { id: "interview", label: "Interview" },
  { id: "research", label: "Research" },
  { id: "itinerary", label: "Itinerary" },
];

export default function App() {
  const [trip, setTrip] = useState<Trip | null>(null);
  const [tab, setTab] = useState<TabId>("interview");
  const [researchVisited, setResearchVisited] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    (async () => {
      try {
        const trips = await listTrips();
        setTrip(trips.length > 0 ? await getTrip(trips[0].id) : await createTrip("My trip"));
      } catch (e) {
        setError(errorMessage(e));
      }
    })();
  }, []);

  async function newTrip() {
    setBusy(true);
    setError(null);
    try {
      setTrip(await createTrip("My trip"));
      setResearchVisited(false);
      setTab("interview");
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  function selectTab(id: TabId) {
    setTab(id);
    if (id === "research") setResearchVisited(true);
  }

  return (
    <div className="app">
      <header className="app-header">
        <h1>Travel Planner</h1>
        <div className="header-right">
          {trip && <span className="muted trip-title">{trip.title || "Untitled trip"}</span>}
          <button type="button" onClick={() => void newTrip()} disabled={busy}>
            New trip
          </button>
        </div>
      </header>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      <div role="tablist" aria-label="Planner sections" className="tabs">
        {TABS.map((t) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            id={`tab-${t.id}`}
            aria-selected={tab === t.id}
            aria-controls="tabpanel"
            className={tab === t.id ? "tab is-active" : "tab"}
            onClick={() => selectTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </div>
      <main role="tabpanel" id="tabpanel" aria-labelledby={`tab-${tab}`} className="tabpanel">
        {!trip ? (
          !error && <p className="muted">Loading…</p>
        ) : (
          <>
            {tab === "interview" && <InterviewTab key={trip.id} trip={trip} onTripChange={setTrip} />}
            {researchVisited && (
              <div hidden={tab !== "research"}>
                <ResearchTab key={trip.id} trip={trip} onTripChange={setTrip} />
              </div>
            )}
            {tab === "itinerary" && <ItineraryTab key={trip.id} trip={trip} onTripChange={setTrip} />}
          </>
        )}
      </main>
    </div>
  );
}
