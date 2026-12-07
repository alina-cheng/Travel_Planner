// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { moveItem, toCalendarEvents, toMarkers } from "../itinerary/schedule";
import { IssuesPanel } from "../itinerary/IssuesPanel";
import { flore, lostPlace, mockFetch, orsay, tripWith } from "./fixtures";

// The real map (Leaflet) and calendar (FullCalendar) are replaced here; the Playwright smoke test (M7) renders them.
vi.mock("../itinerary/CalendarView", () => ({
  CalendarView: (props: any) => (
    <div data-testid="calendar">
      {props.events.map((e: any) => (
        <button key={e.id} onClick={() => props.onEventMove(e.id, "2027-06-16T14:30:00")}>
          move {e.title}
        </button>
      ))}
    </div>
  ),
}));
vi.mock("../itinerary/MapView", () => ({
  MapView: (props: any) => <div data-testid="map">{props.markers.length} markers</div>,
}));

import { ItineraryTab } from "../itinerary/ItineraryTab";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const byId: Record<string, any> = { [orsay.id]: orsay, [flore.id]: flore, [lostPlace.id]: lostPlace };
const items = [
  { id: "i2", option_id: flore.id, day: "2027-06-15", start: "2027-06-15T12:30:00", end: "2027-06-15T13:45:00", travel_from_prev_min: null, locked: false, note: "" },
  { id: "i1", option_id: orsay.id, day: "2027-06-15", start: "2027-06-15T10:00:00", end: "2027-06-15T12:00:00", travel_from_prev_min: null, locked: false, note: "" },
  { id: "i3", option_id: lostPlace.id, day: "2027-06-15", start: "2027-06-15T19:00:00", end: "2027-06-15T20:15:00", travel_from_prev_min: null, locked: false, note: "" },
];

describe("schedule helpers", () => {
  it("turns items into calendar events", () => {
    const events = toCalendarEvents(items, byId);
    const orsayEvent = events.find((e: any) => e.id === "i1")!;
    expect(orsayEvent.title).toBe("Musee d'Orsay");
    expect(orsayEvent.start).toBe("2027-06-15T10:00:00");
    expect(orsayEvent.end).toBe("2027-06-15T12:00:00");
    expect(orsayEvent.extendedProps.option_id).toBe(orsay.id);
    expect(events).toHaveLength(3);
  });

  it("moves an item and keeps its duration, without changing the input", () => {
    const before = JSON.stringify(items);
    const moved = moveItem(items, "i1", "2027-06-16T14:30:00");
    const m = moved.find((i: any) => i.id === "i1")!;
    expect(m.start).toBe("2027-06-16T14:30:00");
    expect(m.end).toBe("2027-06-16T16:30:00");
    expect(m.day).toBe("2027-06-16");
    expect(moved.find((i: any) => i.id === "i2")).toEqual(items[0]);
    expect(JSON.stringify(items)).toBe(before);
    expect(moveItem(items, "i2", "2027-06-15T23:30").find((i: any) => i.id === "i2")!.end).toBe("2027-06-16T00:45:00");
  });

  it("makes numbered markers in time order and skips places without coordinates", () => {
    const markers = toMarkers(items, byId);
    expect(markers.map((m: any) => [m.id, m.order])).toEqual([
      ["i1", 1],
      ["i2", 2],
    ]);
    expect(markers[0].lat).toBe(orsay.lat);
    expect(markers[0].label).toContain("Musee d'Orsay");
  });
});

describe("IssuesPanel", () => {
  it("lists issues or says there are none", () => {
    const { rerender } = render(<IssuesPanel issues={[]} />);
    expect(screen.getByText(/no issues found/i)).toBeInTheDocument();
    rerender(<IssuesPanel issues={[{ item_id: "i1", kind: "travel", message: "Needs 45 min to reach Versailles" }] as any} />);
    expect(screen.getByText("Needs 45 min to reach Versailles")).toBeInTheDocument();
    expect(screen.getAllByText(/travel/i).length).toBeGreaterThanOrEqual(1);
  });
});

describe("ItineraryTab", () => {
  it("drafts an itinerary, saves a calendar edit and shows the checker's issues", async () => {
    const onTripChange = vi.fn();
    const draft = { items: [items[1]], issues: [] };
    const calls = mockFetch({
      "POST /api/trips/t1/itinerary/draft": draft,
      "PUT /api/trips/t1/itinerary": (call: any) => ({ items: call.body.items, issues: [{ item_id: "i1", kind: "closed", message: "Musee d'Orsay is closed at that time" }] }),
      "GET /api/trips/t1": tripWith({ saved: [orsay.id, flore.id] }),
    });
    render(<ItineraryTab trip={tripWith({ saved: [orsay.id, flore.id] }) as any} onTripChange={onTripChange} />);

    fireEvent.click(screen.getByRole("button", { name: /auto-draft itinerary/i }));
    const move = await screen.findByRole("button", { name: /move musee d'orsay/i });
    expect(screen.getByTestId("map")).toHaveTextContent("1 markers");
    expect(screen.getByText(/no issues found/i)).toBeInTheDocument();

    fireEvent.click(move);
    await screen.findByText("Musee d'Orsay is closed at that time");
    const put = calls.find((c) => c.method === "PUT")!;
    expect(put.url).toBe("/api/trips/t1/itinerary");
    expect(put.body.items[0]).toMatchObject({ id: "i1", start: "2027-06-16T14:30:00", end: "2027-06-16T16:30:00", day: "2027-06-16" });
    await waitFor(() => expect(onTripChange).toHaveBeenCalled());
  });

  it("shows an existing itinerary without drafting", () => {
    mockFetch({});
    render(<ItineraryTab trip={tripWith({ saved: [orsay.id], itinerary: [items[1]] }) as any} onTripChange={vi.fn()} />);
    expect(screen.getByRole("button", { name: /move musee d'orsay/i })).toBeInTheDocument();
  });
});
