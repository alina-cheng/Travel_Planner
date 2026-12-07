// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import * as api from "../api";
import { mockFetch } from "./fixtures";

afterEach(() => vi.unstubAllGlobals());

describe("api client", () => {
  it("calls each endpoint with the right method, path and body", async () => {
    const calls = mockFetch({
      "POST /api/trips": { id: "t1" },
      "GET /api/trips": [],
      "GET /api/trips/t1": { id: "t1" },
      "POST /api/trips/t1/interview": { questions: [] },
      "PUT /api/trips/t1/brief": { id: "t1" },
      "POST /api/trips/t1/research": { status: "started" },
      "POST /api/trips/t1/saved": { saved: ["o1"] },
      "POST /api/trips/t1/itinerary/draft": { items: [], issues: [] },
      "PUT /api/trips/t1/itinerary": { items: [], issues: [] },
      "POST /api/trips/t1/itinerary/check": { issues: [] },
    });

    expect(await api.createTrip("Paris", { destinations: "Paris" })).toEqual({ id: "t1" });
    await api.listTrips();
    await api.getTrip("t1");
    await api.submitInterview("t1", { destinations: "Paris" }, [{ question_id: "q1", answer: "Yes" }]);
    await api.updateBrief("t1", { interests: ["art"] } as any);
    await api.startResearch("t1");
    await api.startResearch("t1", "food");
    expect(await api.setSaved("t1", "o1", true)).toEqual({ saved: ["o1"] });
    await api.draftItinerary("t1");
    await api.saveItinerary("t1", []);
    await api.checkItinerary("t1", []);

    const summary = calls.map((c) => `${c.method} ${c.url}`);
    expect(summary).toEqual([
      "POST /api/trips",
      "GET /api/trips",
      "GET /api/trips/t1",
      "POST /api/trips/t1/interview",
      "PUT /api/trips/t1/brief",
      "POST /api/trips/t1/research",
      "POST /api/trips/t1/research?category=food",
      "POST /api/trips/t1/saved",
      "POST /api/trips/t1/itinerary/draft",
      "PUT /api/trips/t1/itinerary",
      "POST /api/trips/t1/itinerary/check",
    ]);
    expect(calls[0].body).toEqual({ title: "Paris", form: { destinations: "Paris" } });
    expect(calls[3].body).toEqual({ form: { destinations: "Paris" }, answers: [{ question_id: "q1", answer: "Yes" }] });
    expect(calls[7].body).toEqual({ option_id: "o1", saved: true });
    expect(calls[9].body).toEqual({ items: [] });
    expect(api.eventsUrl("t1", 5)).toBe("/api/trips/t1/events?after=5");
  });

  it("throws on an error response", async () => {
    mockFetch({});
    await expect(api.getTrip("missing")).rejects.toThrow();
  });
});
