// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { flore, orsay, tripWith } from "./__acceptance__/fixtures";

vi.mock("./itinerary/CalendarView", () => ({
  CalendarView: (props: any) => (
    <div>
      {props.events.map((e: any) => (
        <button key={e.id} onClick={() => props.onEventMove(e.id, "2027-06-16T14:30:00")}>
          move {e.title}
        </button>
      ))}
    </div>
  ),
}));
vi.mock("./itinerary/MapView", () => ({ MapView: () => <div /> }));

import { InterviewTab } from "./interview/InterviewTab";
import { ItineraryTab } from "./itinerary/ItineraryTab";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function deferredFetch(gatedPart: string, gatedResult: unknown) {
  let release: () => void = () => {};
  const gate = new Promise<void>((r) => {
    release = r;
  });
  const urls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: any, init: any = {}) => {
      const url = String(input);
      const method = (init.method || "GET").toUpperCase();
      urls.push(`${method} ${url}`);
      let result: unknown = tripWith();
      if (url.includes(gatedPart) && method !== "GET") {
        await gate;
        result = gatedResult;
      }
      return { ok: true, status: 200, json: async () => result, text: async () => JSON.stringify(result) };
    }),
  );
  return { release, urls };
}

describe("stale async results after unmount", () => {
  it("InterviewTab does not republish an old trip", async () => {
    const result = { questions: [], complete: true, brief: tripWith().brief, conflicts: [] };
    const { release, urls } = deferredFetch("/interview", result);
    const onTripChange = vi.fn();
    const { unmount } = render(<InterviewTab trip={tripWith() as any} onTripChange={onTripChange} />);
    fireEvent.click(screen.getByRole("button", { name: /start interview/i }));
    await waitFor(() => expect(urls.some((u) => u.startsWith("POST ") && u.includes("/interview"))).toBe(true));
    unmount();
    release();
    await new Promise((r) => setTimeout(r, 30));
    expect(onTripChange).not.toHaveBeenCalled();
    expect(urls.filter((u) => u.startsWith("GET "))).toHaveLength(0);
  });

  it("ItineraryTab does not republish an old trip after a draft", async () => {
    const { release, urls } = deferredFetch("/itinerary/draft", { items: [], issues: [] });
    const onTripChange = vi.fn();
    const { unmount } = render(<ItineraryTab trip={tripWith() as any} onTripChange={onTripChange} />);
    fireEvent.click(screen.getByRole("button", { name: /auto-draft itinerary/i }));
    await waitFor(() => expect(urls.some((u) => u.includes("/itinerary/draft"))).toBe(true));
    unmount();
    release();
    await new Promise((r) => setTimeout(r, 30));
    expect(onTripChange).not.toHaveBeenCalled();
    expect(urls.filter((u) => u.startsWith("GET ") && !u.endsWith("/budget"))).toHaveLength(0);
  });

  it("ItineraryTab does not republish an old trip after a save", async () => {
    const item = { id: "i1", option_id: orsay.id, day: "2027-06-15", start: "2027-06-15T10:00:00", end: "2027-06-15T12:00:00", travel_from_prev_min: null, locked: false, note: "" };
    const { release, urls } = deferredFetch("/itinerary", { items: [item], issues: [] });
    const onTripChange = vi.fn();
    const trip = tripWith({ saved: [orsay.id, flore.id], itinerary: [item] });
    const { unmount } = render(<ItineraryTab trip={trip as any} onTripChange={onTripChange} />);
    fireEvent.click(screen.getByRole("button", { name: /move musee d'orsay/i }));
    await waitFor(() => expect(urls.some((u) => u.startsWith("PUT "))).toBe(true));
    unmount();
    release();
    await new Promise((r) => setTimeout(r, 30));
    expect(onTripChange).not.toHaveBeenCalled();
    expect(urls.filter((u) => u.startsWith("GET ") && !u.endsWith("/budget"))).toHaveLength(0);
  });
});
