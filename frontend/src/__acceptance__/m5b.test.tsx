// @vitest-environment jsdom
// M5b acceptance: evidence, viability, travel times, find more, hide, essentials, budget, brief editor,
// and itinerary editing (timing labels, resize, remove, swap, unscheduled list, re-plan, lodging on the map).
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as api from "../api";
import { OptionCard } from "../research/OptionCard";
import { ResearchTab } from "../research/ResearchTab";
import { InterviewTab } from "../interview/InterviewTab";
import { mockFetch, tripWith } from "./fixtures";

vi.mock("../itinerary/CalendarView", () => ({
  CalendarView: (props: any) => (
    <div data-testid="calendar">
      {props.events.map((e: any) => (
        <div key={e.id} data-testid={`event-${e.id}`} data-timing={e.extendedProps.timing} className={(e.classNames || []).join(" ")}>
          {e.title}
          <button onClick={() => props.onEventClick(e.id)}>open {e.title}</button>
          <button onClick={() => props.onEventResize(e.id, e.start, "2027-06-15T13:00:00")}>resize {e.title}</button>
        </div>
      ))}
    </div>
  ),
}));
vi.mock("../itinerary/MapView", () => ({
  MapView: (props: any) => (
    <div data-testid="map">
      {props.markers.length} places, {(props.lodging || []).length} lodging
    </div>
  ),
}));

import { ItineraryTab } from "../itinerary/ItineraryTab";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const OFFICIAL = "https://www.musee-orsay.fr/en/visit";
const evidenced = {
  id: "orsay",
  city: "Paris",
  category: "activities",
  name: "Musee d'Orsay",
  description: "Impressionist art",
  tags: [],
  website: "https://www.musee-orsay.fr/",
  price: { value: "16 EUR", status: "confirmed", source_url: OFFICIAL, quote: "Full price: 16 EUR", source_quality: "official", corroborated_by: [], basis: null },
  price_usd: 17,
  price_unit: "per person",
  hours: { value: "09:30-18:00", status: "reported", source_url: "https://blog.example.com/orsay", quote: "open from 9:30 to 18:00", source_quality: "third_party", corroborated_by: [], basis: null },
  open_hours: { tue: ["09:30-18:00"] },
  age_restriction: { value: "Free under 18", status: "confirmed", source_url: OFFICIAL, quote: "Free for visitors under 18", source_quality: "official", corroborated_by: [], basis: null },
  accessibility: { value: "Step-free entrance", status: "unverified", source_url: null, quote: null, source_quality: null, corroborated_by: [], basis: null },
  address: { value: "75007 Paris", status: "confirmed", source_url: OFFICIAL, quote: "Esplanade Valery Giscard d'Estaing, 75007 Paris", source_quality: "official", corroborated_by: [], basis: null },
  duration: { value: "about 2 hours", status: "estimated", source_url: null, quote: null, source_quality: null, corroborated_by: [], basis: "typical visit length" },
  lat: 48.86,
  lng: 2.3266,
  est_duration_min: 120,
  transport_notes: "",
  departures: [],
  sources: [OFFICIAL, "https://blog.example.com/orsay"],
  fit_score: 80,
  fit_breakdown: {},
  gaps: ["Accessibility: no quote found"],
  viable: false,
  viability: ["Closed on every day of your trip"],
  travel_from_lodging: { from_option_id: "hotel", from_name: "Hotel One", minutes: 15, km: 6, mode: "driving", source: "osrm", status: "estimated" },
};
const hotel = { ...evidenced, id: "hotel", category: "lodging", name: "Hotel One", viable: true, viability: [], travel_from_lodging: null, lat: 48.857, lng: 2.333 };
const cafe = { ...evidenced, id: "cafe", category: "food", name: "Cafe de Flore", viable: true, viability: [], hours: { ...evidenced.hours, status: "estimated" } };

describe("api client (M5b)", () => {
  it("calls the new endpoints", async () => {
    const calls = mockFetch({
      "POST /api/trips/t1/research/more?city=Paris&category=food&wait=true": { id: "t1" },
      "POST /api/trips/t1/hidden": { hidden: ["o1"] },
      "POST /api/trips/t1/essentials?wait=true": { essentials: [] },
      "GET /api/trips/t1/budget": { total_usd: 0 },
      "POST /api/trips/t1/itinerary/replan": { items: [] },
      "POST /api/trips/t1/itinerary/swap": { items: [] },
      "DELETE /api/trips/t1/itinerary/items/i1": { items: [] },
      "POST /api/trips/t1/itinerary/add": { items: [] },
    });
    await api.findMore("t1", "Paris", "food");
    await api.setHidden("t1", "o1", true);
    await api.runEssentials("t1");
    await api.getBudget("t1");
    await api.replanDay("t1", "2027-06-15");
    await api.swapItem("t1", "i1", "o2");
    await api.removeItem("t1", "i1");
    await api.addItem("t1", "o2", "2027-06-16");
    expect(calls.map((c) => `${c.method} ${c.url}`)).toEqual([
      "POST /api/trips/t1/research/more?city=Paris&category=food&wait=true",
      "POST /api/trips/t1/hidden",
      "POST /api/trips/t1/essentials?wait=true",
      "GET /api/trips/t1/budget",
      "POST /api/trips/t1/itinerary/replan",
      "POST /api/trips/t1/itinerary/swap",
      "DELETE /api/trips/t1/itinerary/items/i1",
      "POST /api/trips/t1/itinerary/add",
    ]);
    expect(calls[1].body).toEqual({ option_id: "o1", hidden: true });
    expect(calls[4].body).toEqual({ day: "2027-06-15" });
    expect(calls[5].body).toEqual({ item_id: "i1", option_id: "o2" });
    expect(calls[7].body).toEqual({ option_id: "o2", day: "2027-06-16" });
  });
});

describe("OptionCard evidence", () => {
  it("shows the quote, a link to the quoted passage, source quality, viability and travel time", () => {
    const onToggleHide = vi.fn();
    render(<OptionCard option={evidenced as any} saved={false} onToggleSave={vi.fn()} onToggleHide={onToggleHide} />);
    const card = screen.getByRole("article", { name: "Musee d'Orsay" });
    expect(card).toHaveAttribute("data-viable", "false");
    expect(within(card).getByText(/Full price: 16 EUR/)).toBeInTheDocument();
    const link = within(card).getAllByRole("link").find((a) => (a.getAttribute("href") || "").startsWith(`${OFFICIAL}#:~:text=`));
    expect(link).toBeDefined();
    expect(link!.getAttribute("href")).toBe(`${OFFICIAL}#:~:text=${encodeURIComponent("Full price: 16 EUR")}`);
    expect(within(card).getByText("reported")).toBeInTheDocument();
    expect(within(card).getAllByText(/official/i).length).toBeGreaterThanOrEqual(1);
    expect(within(card).getAllByText(/third.party/i).length).toBeGreaterThanOrEqual(1);
    expect(within(card).getByText(/typical visit length/)).toBeInTheDocument(); // the basis of an estimate
    expect(within(card).getByText(/Closed on every day of your trip/)).toBeInTheDocument();
    expect(within(card).getByText(/15 min/)).toHaveTextContent(/Hotel One/);
    fireEvent.click(within(card).getByRole("button", { name: /hide/i }));
    expect(onToggleHide).toHaveBeenCalledWith("orsay", true);
  });
});

describe("ResearchTab (M5b)", () => {
  it("finds more, hides options, checks essentials and shows the budget", async () => {
    const onTripChange = vi.fn();
    const advisory = { country: "France", topic: "entry", title: "Visa-free stay", severity: "info", detail: { value: "90 days", status: "confirmed", source_url: "https://france-visas.gouv.fr/", quote: "stay up to 90 days without a visa", source_quality: "official", corroborated_by: [], basis: null } };
    const calls = mockFetch({
      "GET /api/trips/t1/budget": { total_usd: 904, budget_usd: 2000, status: "within", status_label: "estimated", lines: [], unknown: [], fx_source: "" },
      "POST /api/trips/t1/research/more?city=Paris&category=activities&wait=true": tripWith({ options: [evidenced, cafe, hotel] }),
      "POST /api/trips/t1/hidden": { hidden: ["cafe"] },
      "POST /api/trips/t1/essentials?wait=true": { essentials: [advisory] },
      "GET /api/trips/t1": tripWith({ options: [evidenced, cafe, hotel], hidden: ["cafe"] }),
    });
    render(<ResearchTab trip={tripWith({ options: [evidenced, cafe, hotel], hidden: [] }) as any} onTripChange={onTripChange} />);

    expect(await screen.findByText(/904/)).toBeInTheDocument();
    expect(screen.getByText(/within budget/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /find more activities in paris/i }));
    await waitFor(() => expect(calls.some((c) => c.url.startsWith("/api/trips/t1/research/more"))).toBe(true));

    const cafeCard = screen.getByRole("article", { name: "Cafe de Flore" });
    fireEvent.click(within(cafeCard).getByRole("button", { name: /hide/i }));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/trips/t1/hidden" && c.body.option_id === "cafe" && c.body.hidden === true)).toBe(true));
    await waitFor(() => expect(screen.queryByRole("article", { name: "Cafe de Flore" })).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole("checkbox", { name: /show hidden/i }));
    expect(screen.getByRole("article", { name: "Cafe de Flore" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /check essentials/i }));
    expect(await screen.findByText(/stay up to 90 days without a visa/)).toBeInTheDocument();
    expect(screen.getByText("Visa-free stay")).toBeInTheDocument();
  });
});

describe("Brief editor", () => {
  it("edits the day window, transit limit, pace and priorities", async () => {
    const onTripChange = vi.fn();
    const calls = mockFetch({ "PUT /api/trips/t1/brief": (call: any) => tripWith({ brief: call.body }) });
    render(<InterviewTab trip={tripWith() as any} onTripChange={onTripChange} />);
    fireEvent.click(screen.getByRole("button", { name: /edit brief/i }));
    fireEvent.change(screen.getByLabelText(/day starts at/i), { target: { value: "08:00" } });
    fireEvent.change(screen.getByLabelText(/back by/i), { target: { value: "21:00" } });
    fireEvent.change(screen.getByLabelText(/max transit per day/i), { target: { value: "60" } });
    fireEvent.change(screen.getByLabelText(/pace/i), { target: { value: "relaxed" } });
    fireEvent.change(screen.getByLabelText(/importance of price/i), { target: { value: "0.9" } });
    fireEvent.click(screen.getByRole("button", { name: /save brief/i }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    const body = calls.find((c) => c.method === "PUT")!.body;
    expect(body).toMatchObject({ day_start: "08:00", day_end: "21:00", max_transit_min_per_day: 60, pace: "relaxed" });
    expect(body.priorities.budget).toBeCloseTo(0.9);
    expect(body.stops[0].city).toBe("Paris"); // the rest of the brief is kept
    await waitFor(() => expect(onTripChange).toHaveBeenCalled());
  });
});

describe("ItineraryTab (M5b)", () => {
  const items = [
    { id: "i1", option_id: "orsay", day: "2027-06-15", start: "2027-06-15T09:30:00", end: "2027-06-15T11:30:00", travel_from_prev_min: 15, locked: false, note: "", timing: "researched", timing_notes: [] },
    { id: "i2", option_id: "cafe", day: "2027-06-15", start: "2027-06-15T11:50:00", end: "2027-06-15T13:05:00", travel_from_prev_min: 20, locked: false, note: "", timing: "placeholder", timing_notes: ["Duration not found in research; assumed 75 minutes"] },
  ];
  const trip = () => tripWith({ options: [evidenced, cafe, hotel], saved: ["orsay", "cafe", "hotel"], itinerary: items, unscheduled: [{ option_id: "cafe", reason: "Removed by you" }] });

  it("labels timing, edits items and shows what is unscheduled", async () => {
    const result = { items, issues: [], unscheduled: [], budget: null };
    const calls = mockFetch({
      "GET /api/trips/t1/budget": { total_usd: 100, budget_usd: 2000, status: "within", status_label: "estimated", lines: [], unknown: [], fx_source: "" },
      "PUT /api/trips/t1/itinerary": (call: any) => ({ ...result, items: call.body.items }),
      "DELETE /api/trips/t1/itinerary/items/i2": { ...result, items: [items[0]], unscheduled: [{ option_id: "cafe", reason: "Removed by you" }] },
      "POST /api/trips/t1/itinerary/swap": result,
      "POST /api/trips/t1/itinerary/add": result,
      "POST /api/trips/t1/itinerary/replan": result,
      "GET /api/trips/t1": trip(),
    });
    render(<ItineraryTab trip={trip() as any} onTripChange={vi.fn()} />);

    expect(screen.getByTestId("event-i2")).toHaveAttribute("data-timing", "placeholder");
    expect(screen.getByTestId("event-i2").className).toMatch(/placeholder/);
    expect(screen.getByTestId("map")).toHaveTextContent("1 lodging");

    fireEvent.click(screen.getByRole("button", { name: /resize musee d'orsay/i }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    const put = calls.find((c) => c.method === "PUT")!;
    expect(put.body.items.find((i: any) => i.id === "i1")).toMatchObject({ start: "2027-06-15T09:30:00", end: "2027-06-15T13:00:00", locked: true });

    fireEvent.click(screen.getByRole("button", { name: /open cafe de flore/i }));
    const details = await screen.findByRole("region", { name: /cafe de flore/i });
    expect(within(details).getByText(/Duration not found in research/)).toBeInTheDocument();
    fireEvent.change(within(details).getByLabelText(/swap with/i), { target: { value: "orsay" } });
    fireEvent.click(within(details).getByRole("button", { name: /^swap$/i }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/itinerary/swap") && c.body.item_id === "i2" && c.body.option_id === "orsay")).toBe(true));
    fireEvent.click(within(details).getByRole("button", { name: /remove/i }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));

    const unscheduled = await screen.findByRole("region", { name: /not scheduled/i });
    expect(within(unscheduled).getByText(/Removed by you/)).toBeInTheDocument();
    fireEvent.change(within(unscheduled).getByLabelText(/day for cafe de flore/i), { target: { value: "2027-06-16" } });
    fireEvent.click(within(unscheduled).getByRole("button", { name: /add cafe de flore/i }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/itinerary/add") && c.body.option_id === "cafe" && c.body.day === "2027-06-16")).toBe(true));

    fireEvent.change(screen.getByLabelText(/day to re-plan/i), { target: { value: "2027-06-15" } });
    fireEvent.click(screen.getByRole("button", { name: /re-plan day/i }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/itinerary/replan") && c.body.day === "2027-06-15")).toBe(true));
  });
});
