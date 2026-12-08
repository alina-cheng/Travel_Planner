// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { flore, orsay, tripWith } from "../__acceptance__/fixtures";

vi.mock("./CalendarView", () => ({
  CalendarView: (props: any) => (
    <div>
      {props.events.map((e: any) => (
        <span key={e.id}>
          <button onClick={() => props.onEventMove(e.id, "2027-06-16T14:30:00")}>move {e.title}</button>
          <button onClick={() => props.onEventClick(e.id)}>open {e.title}</button>
        </span>
      ))}
    </div>
  ),
}));
vi.mock("./MapView", () => ({ MapView: () => <div /> }));

import { ItineraryTab } from "./ItineraryTab";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const i1 = { id: "i1", option_id: orsay.id, day: "2027-06-15", start: "2027-06-15T10:00:00", end: "2027-06-15T12:00:00", travel_from_prev_min: null, locked: false, note: "" };
const i2 = { id: "i2", option_id: flore.id, day: "2027-06-15", start: "2027-06-15T13:00:00", end: "2027-06-15T14:00:00", travel_from_prev_min: null, locked: false, note: "" };

/** A fetch whose non-GET calls wait until released, in the order they were made. */
function gatedFetch(handler: (method: string, url: string, body: any) => unknown) {
  const calls: { method: string; url: string; body: any; release: () => void }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: any, init: any = {}) => {
      const url = String(input);
      const method = (init.method || "GET").toUpperCase();
      const body = init.body ? JSON.parse(init.body) : undefined;
      if (method !== "GET") {
        await new Promise<void>((resolve) => calls.push({ method, url, body, release: resolve }));
      }
      const result = method === "GET" && !url.endsWith("/budget") ? tripWith() : handler(method, url, body);
      return { ok: true, status: 200, json: async () => result, text: async () => JSON.stringify(result) };
    }),
  );
  return calls;
}

const trip = () => tripWith({ saved: [orsay.id, flore.id], itinerary: [i1, i2] });

describe("itinerary edits are coordinated", () => {
  it("does not bring back a removed item when another event is dragged while the removal is pending", async () => {
    const calls = gatedFetch((method, _url, body) => {
      if (method === "DELETE") return { items: [i2], issues: [], unscheduled: [] };
      if (method === "PUT") return { items: body.items, issues: [], unscheduled: [] };
      return {};
    });
    render(<ItineraryTab trip={trip() as any} onTripChange={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: /open musee d'orsay/i }));
    fireEvent.click(screen.getByRole("button", { name: /remove/i }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
    fireEvent.click(screen.getByRole("button", { name: /move cafe de flore/i }));
    await new Promise((r) => setTimeout(r, 20));
    expect(calls.filter((c) => c.method === "PUT")).toHaveLength(0); // waits for the removal
    calls[0].release();
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    const put = calls.find((c) => c.method === "PUT")!;
    expect(put.body.items.map((i: any) => i.id)).toEqual(["i2"]);
    expect(put.body.items[0]).toMatchObject({ start: "2027-06-16T14:30:00", locked: true });
    put.release();
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByRole("button", { name: /move musee d'orsay/i })).not.toBeInTheDocument();
  });

  it("runs an auto-draft and a drag in order, the drag building on the draft's result", async () => {
    const drafted = [{ ...i2, id: "d1" }];
    const calls = gatedFetch((method, url, body) => {
      if (url.endsWith("/itinerary/draft")) return { items: drafted, issues: [], unscheduled: [] };
      if (method === "PUT") return { items: body.items, issues: [], unscheduled: [] };
      return {};
    });
    render(<ItineraryTab trip={trip() as any} onTripChange={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: /auto-draft itinerary/i }));
    await waitFor(() => expect(calls).toHaveLength(1));
    fireEvent.click(screen.getByRole("button", { name: /move cafe de flore/i }));
    await new Promise((r) => setTimeout(r, 20));
    expect(calls).toHaveLength(1); // the drag waits for the draft
    calls[0].release();
    // the dragged item (i2) no longer exists after the draft, so nothing is saved over the draft
    await waitFor(() => expect(screen.getByRole("button", { name: /auto-draft itinerary/i })).not.toBeDisabled());
    await new Promise((r) => setTimeout(r, 20));
    expect(calls.filter((c) => c.method === "PUT")).toHaveLength(0);
    expect(screen.getByRole("button", { name: /move cafe de flore/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /move musee d'orsay/i })).not.toBeInTheDocument();
  });
});
