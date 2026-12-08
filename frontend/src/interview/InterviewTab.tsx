import { useEffect, useRef, useState } from "react";
import { getTrip, submitInterview } from "../api";
import { Badge, errorMessage } from "../components";
import { BriefEditor } from "./BriefEditor";
import type { Answer, Conflict, InterviewForm, InterviewQuestion, TabProps, TripBrief } from "../types";

const FIELDS: { key: string; label: string; multiline?: boolean; type?: string; placeholder?: string }[] = [
  { key: "destinations", label: "Destinations", placeholder: "e.g. Tokyo, Kyoto" },
  { key: "start_date", label: "Start date", type: "date" },
  { key: "end_date", label: "End date", type: "date" },
  { key: "travelers", label: "Travelers", placeholder: "e.g. 2 adults, kids 11 and 12" },
  { key: "budget", label: "Budget", placeholder: "e.g. 6000 USD" },
  { key: "interests", label: "Interests", placeholder: "e.g. food, temples" },
  { key: "constraints", label: "Constraints", multiline: true, placeholder: "e.g. wheelchair, peanut allergy" },
];

interface Draft {
  choice: string | null;
  text: string;
}

function composeAnswer(d: Draft | undefined): string {
  if (!d) return "";
  const text = d.text.trim();
  if (d.choice && text) return `${d.choice}; ${text}`;
  return d.choice ?? text;
}

function BriefSummary({ brief }: { brief: TripBrief }) {
  const stops = brief.stops.map((s) => `${s.city}${s.country ? `, ${s.country}` : ""}${s.nights != null ? ` (${s.nights} nights)` : ""}`);
  const travelers = brief.travelers.map((t) => (t.age != null ? `${t.age}` : "age ?") + (t.notes ? ` (${t.notes})` : ""));
  const budget = brief.budget.amount != null ? `${brief.budget.amount} ${brief.budget.currency} ${brief.budget.scope === "per_person" ? "per person" : "total"}` : "";
  const rows: [string, string][] = [
    ["Stops", stops.join(" → ")],
    ["Dates", brief.start_date || brief.end_date ? `${brief.start_date ?? "?"} to ${brief.end_date ?? "?"}` : ""],
    ["Travellers", travelers.length ? `${travelers.length}: ${travelers.join(", ")}` : ""],
    ["Budget", budget],
    ["Interests", brief.interests.join(", ")],
    ["Constraints", brief.constraints.join(", ")],
    ["Day", brief.day_start || brief.day_end ? `${brief.day_start ?? "?"} to ${brief.day_end ?? "?"}` : ""],
    ["Transit limit", brief.max_transit_min_per_day != null ? `${brief.max_transit_min_per_day} min per day` : ""],
    ["Pace", brief.pace ?? ""],
  ];
  const filled = rows.filter(([, v]) => v);
  return (
    <section className="brief-summary">
      <h3>Trip brief</h3>
      {filled.length === 0 ? (
        <p className="muted">Nothing here yet. Fill in the form and start the interview.</p>
      ) : (
        <dl>
          {filled.map(([k, v]) => (
            <div key={k} className="brief-row">
              <dt>{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
      )}
    </section>
  );
}

function QuestionCard({ q, draft, onChange }: { q: InterviewQuestion; draft: Draft | undefined; onChange: (d: Draft) => void }) {
  const current: Draft = draft ?? { choice: null, text: "" };
  const inputId = `answer-${q.id}`;
  return (
    <div role="group" aria-label={q.question} className="question-card">
      <p className="question-text">{q.question}</p>
      {q.why && <p className="muted why">{q.why}</p>}
      {q.choices.length > 0 && (
        <div className="choices">
          {q.choices.map((choice) => {
            const pressed = current.choice === choice;
            return (
              <button
                type="button"
                key={choice}
                className={pressed ? "choice is-pressed" : "choice"}
                aria-pressed={pressed}
                onClick={() => onChange({ ...current, choice: pressed ? null : choice })}
              >
                {choice}
              </button>
            );
          })}
        </div>
      )}
      {q.allow_free_text && (
        <div className="field">
          <label htmlFor={inputId}>Your answer</label>
          <input id={inputId} type="text" value={current.text} onChange={(e) => onChange({ ...current, text: e.target.value })} />
        </div>
      )}
    </div>
  );
}

export function InterviewTab({ trip, onTripChange }: TabProps) {
  const [form, setForm] = useState<InterviewForm>(() => {
    const initial: InterviewForm = {};
    for (const f of FIELDS) {
      const v = (trip.form as Record<string, unknown> | undefined)?.[f.key];
      initial[f.key] = v == null ? "" : Array.isArray(v) ? v.join(", ") : String(v);
    }
    return initial;
  });
  const [questions, setQuestions] = useState<InterviewQuestion[]>(trip.questions);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [complete, setComplete] = useState(trip.questions.length === 0 && trip.answers.length > 0);
  const [brief, setBrief] = useState<TripBrief>(trip.brief);
  const [conflicts, setConflicts] = useState<Conflict[]>(trip.brief.conflicts);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  async function run(sendForm: InterviewForm | null, answers: Answer[]) {
    setBusy(true);
    setError(null);
    try {
      const result = await submitInterview(trip.id, sendForm, answers);
      if (!alive.current) return;
      setQuestions(result.questions);
      setDrafts({});
      setComplete(result.complete);
      setBrief(result.brief);
      setConflicts(result.conflicts);
      const fresh = await getTrip(trip.id);
      if (!alive.current) return;
      onTripChange(fresh);
    } catch (e) {
      if (alive.current) setError(errorMessage(e));
    } finally {
      if (alive.current) setBusy(false);
    }
  }

  function submitAnswers() {
    const answers: Answer[] = [];
    for (const q of questions) {
      const answer = composeAnswer(drafts[q.id]);
      if (answer) answers.push({ question_id: q.id, answer });
    }
    void run(null, answers);
  }

  const answeredCount = questions.filter((q) => composeAnswer(drafts[q.id])).length;

  return (
    <div className="interview-tab">
      <div className="interview-grid">
        <section>
          <h2>About your trip</h2>
          <form
            className="trip-form"
            onSubmit={(e) => {
              e.preventDefault();
              void run(form, []);
            }}
          >
            {FIELDS.map((f) => {
              const id = `form-${f.key}`;
              return (
                <div className="field" key={f.key}>
                  <label htmlFor={id}>{f.label}</label>
                  {f.multiline ? (
                    <textarea id={id} rows={2} placeholder={f.placeholder} value={form[f.key]} onChange={(e) => setForm({ ...form, [f.key]: e.target.value })} />
                  ) : (
                    <input id={id} type={f.type ?? "text"} placeholder={f.placeholder} value={form[f.key]} onChange={(e) => setForm({ ...form, [f.key]: e.target.value })} />
                  )}
                </div>
              );
            })}
            <button type="submit" className="primary" disabled={busy}>
              Start interview
            </button>
          </form>
        </section>
        <section>
          <BriefSummary brief={brief} />
          {editing ? (
            <BriefEditor
              brief={trip.brief}
              tripId={trip.id}
              isAlive={() => alive.current}
              onClose={() => setEditing(false)}
              onSaved={(saved) => {
                setBrief(saved.brief);
                onTripChange(saved);
              }}
            />
          ) : (
            <button type="button" onClick={() => setEditing(true)}>
              Edit brief
            </button>
          )}
        </section>
      </div>

      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}

      {conflicts.length > 0 && (
        <section className="conflicts">
          <h3>Conflicts</h3>
          <ul>
            {conflicts.map((c, i) => (
              <li key={i}>
                <Badge kind={`sev-${c.severity}`}>{c.severity}</Badge> <span className="conflict-issue">{c.issue}</span>
                {c.suggestion && <div className="muted suggestion">{c.suggestion}</div>}
              </li>
            ))}
          </ul>
        </section>
      )}

      {questions.length > 0 && (
        <section className="questions">
          <h3>A few questions</h3>
          {questions.map((q) => (
            <QuestionCard key={q.id} q={q} draft={drafts[q.id]} onChange={(d) => setDrafts({ ...drafts, [q.id]: d })} />
          ))}
          <button type="button" className="primary" disabled={busy || answeredCount === 0} onClick={submitAnswers}>
            Submit answers
          </button>
        </section>
      )}

      {complete && (
        <p className="complete">
          <strong>Interview complete.</strong> Open the Research tab to look for places to stay, things to do and food.
        </p>
      )}
    </div>
  );
}
