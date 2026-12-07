import type {
  Answer,
  Category,
  CheckIssue,
  InterviewForm,
  InterviewResult,
  ItineraryItem,
  ItineraryResult,
  Trip,
  TripBrief,
  TripSummary,
} from "./types";

async function request<T>(method: string, url: string, body?: unknown): Promise<T> {
  const init: { method: string; headers?: Record<string, string>; body?: string } = { method };
  if (body !== undefined) {
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(body);
  }
  const res = await fetch(url, init);
  if (!res.ok) {
    let detail = "";
    try {
      detail = await res.text();
    } catch {
      detail = "";
    }
    throw new Error(`${method} ${url} failed (${res.status})${detail ? `: ${detail}` : ""}`);
  }
  return (await res.json()) as T;
}

const base = (id: string) => `/api/trips/${encodeURIComponent(id)}`;

export function createTrip(title: string, form?: InterviewForm): Promise<Trip> {
  const body: { title: string; form?: InterviewForm } = { title };
  if (form !== undefined) body.form = form;
  return request("POST", "/api/trips", body);
}

export function listTrips(): Promise<TripSummary[]> {
  return request("GET", "/api/trips");
}

export function getTrip(id: string): Promise<Trip> {
  return request("GET", base(id));
}

export function submitInterview(id: string, form: InterviewForm | null, answers: Answer[]): Promise<InterviewResult> {
  const body: { form?: InterviewForm; answers: Answer[] } = { answers };
  if (form !== null) body.form = form;
  return request("POST", `${base(id)}/interview`, body);
}

export function updateBrief(id: string, brief: TripBrief): Promise<Trip> {
  return request("PUT", `${base(id)}/brief`, brief);
}

export function startResearch(id: string, category?: Category): Promise<{ status: string }> {
  const query = category ? `?category=${encodeURIComponent(category)}` : "";
  return request("POST", `${base(id)}/research${query}`);
}

export function setSaved(id: string, optionId: string, saved: boolean): Promise<{ saved: string[] }> {
  return request("POST", `${base(id)}/saved`, { option_id: optionId, saved });
}

export function draftItinerary(id: string): Promise<ItineraryResult> {
  return request("POST", `${base(id)}/itinerary/draft`);
}

export function saveItinerary(id: string, items: ItineraryItem[]): Promise<ItineraryResult> {
  return request("PUT", `${base(id)}/itinerary`, { items });
}

export function checkItinerary(id: string, items: ItineraryItem[]): Promise<{ issues: CheckIssue[] }> {
  return request("POST", `${base(id)}/itinerary/check`, { items });
}

export function eventsUrl(id: string, after: number): string {
  return `${base(id)}/events?after=${after}`;
}

export type ProgressEvent = { seq?: number; type?: string; [key: string]: unknown };

/** Parse the `data: <json>` lines of a text/event-stream body. */
export function parseEventStream(text: string): ProgressEvent[] {
  const events: ProgressEvent[] = [];
  for (const line of text.split("\n")) {
    if (!line.startsWith("data:")) continue;
    try {
      const parsed = JSON.parse(line.slice(5).trim());
      if (parsed && typeof parsed === "object") events.push(parsed as ProgressEvent);
    } catch {
      // ignore a malformed line
    }
  }
  return events;
}

/** One-shot read of the events after `after` (used when EventSource is unavailable). */
export async function getEvents(id: string, after: number): Promise<ProgressEvent[]> {
  const url = `${eventsUrl(id, after)}&once=true`;
  const res = await fetch(url, { method: "GET", headers: { Accept: "text/event-stream" } });
  if (!res.ok) throw new Error(`GET ${url} failed (${res.status})`);
  return parseEventStream(await res.text());
}
