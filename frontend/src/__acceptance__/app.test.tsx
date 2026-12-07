// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("../itinerary/CalendarView", () => ({ CalendarView: () => <div data-testid="calendar" /> }));
vi.mock("../itinerary/MapView", () => ({ MapView: () => <div data-testid="map" /> }));

import App from "../App";
import { mockFetch, tripWith } from "./fixtures";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("App", () => {
  it("creates a trip when there is none and switches between the three tabs", async () => {
    const calls = mockFetch({
      "GET /api/trips": [],
      "POST /api/trips": tripWith(),
      "GET /api/trips/t1": tripWith(),
    });
    render(<App />);
    expect(screen.getByRole("heading", { name: /travel planner/i })).toBeInTheDocument();
    const interview = await screen.findByRole("tab", { name: /interview/i });
    const research = screen.getByRole("tab", { name: /research/i });
    const itinerary = screen.getByRole("tab", { name: /itinerary/i });
    expect(interview).toHaveAttribute("aria-selected", "true");
    await screen.findByLabelText(/destinations/i);
    expect(calls.some((c) => c.method === "POST" && c.url === "/api/trips")).toBe(true);

    fireEvent.click(research);
    expect(research).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("article", { name: "Musee d'Orsay" })).toBeInTheDocument();

    fireEvent.click(itinerary);
    expect(itinerary).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("button", { name: /auto-draft itinerary/i })).toBeInTheDocument();
  });

  it("opens the most recent existing trip", async () => {
    const calls = mockFetch({
      "GET /api/trips": [{ id: "t1", title: "Paris", created_at: "2026-12-07T12:00:00" }],
      "GET /api/trips/t1": tripWith(),
    });
    render(<App />);
    await screen.findByRole("tab", { name: /interview/i });
    await screen.findByLabelText(/destinations/i);
    expect(calls.some((c) => c.method === "POST" && c.url === "/api/trips")).toBe(false);
    expect(calls.some((c) => c.url === "/api/trips/t1")).toBe(true);
  });
});
