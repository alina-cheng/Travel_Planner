// Shared sample data and a fetch mock for the M5 acceptance tests.
// The mock returns plain objects with ok, status, json() and text(): src/api.ts must use only those.
import { vi } from "vitest";

export type Call = { url: string; method: string; body: any };

export function mockFetch(routes: Record<string, any | ((call: Call) => any)>) {
  const calls: Call[] = [];
  const fn = vi.fn(async (input: any, init: any = {}) => {
    const url = typeof input === "string" ? input : input.url;
    const method = (init.method || "GET").toUpperCase();
    const body = init.body ? JSON.parse(init.body) : undefined;
    const call = { url, method, body };
    calls.push(call);
    const path = url.split("?")[0];
    const key = Object.keys(routes).find((k) => k === `${method} ${url}`) ?? Object.keys(routes).find((k) => k === `${method} ${path}`);
    if (!key) {
      return { ok: false, status: 404, json: async () => ({ detail: "no mock" }), text: async () => "no mock" };
    }
    const value = routes[key];
    const result = typeof value === "function" ? value(call) : value;
    return { ok: true, status: 200, json: async () => result, text: async () => JSON.stringify(result) };
  });
  vi.stubGlobal("fetch", fn);
  return calls;
}

export const orsay = {
  id: "paris-activities-1",
  city: "Paris",
  category: "activities",
  name: "Musee d'Orsay",
  description: "Impressionist art in a former railway station",
  tags: ["museum"],
  price: { value: "16 EUR", status: "confirmed", source_url: "https://www.musee-orsay.fr/en/visit" },
  price_usd: 17,
  price_unit: "per person",
  hours: { value: "09:30-18:00, closed Monday", status: "estimated", source_url: null },
  open_hours: { tue: ["09:30-18:00"] },
  age_restriction: { value: "Free under 18", status: "confirmed", source_url: "https://www.musee-orsay.fr/en/visit" },
  accessibility: { value: "Step-free entrance, lifts to all levels", status: "unverified", source_url: null },
  address: { value: "Esplanade Valery Giscard d'Estaing, 75007 Paris", status: "confirmed", source_url: "https://www.musee-orsay.fr/en/visit" },
  lat: 48.86,
  lng: 2.3266,
  est_duration_min: 120,
  transport_notes: "RER C Musee d'Orsay",
  sources: ["https://www.musee-orsay.fr/en/visit"],
  fit_score: 82.4,
  fit_breakdown: { budget: 30, interests: 30, accessibility: 15, proximity: 7.4 },
  gaps: ["Wheelchair loan not confirmed"],
};

export const flore = {
  ...orsay,
  id: "paris-food-1",
  category: "food",
  name: "Cafe de Flore",
  description: "Classic Left Bank cafe",
  price: { value: "about 30 EUR", status: "estimated", source_url: null },
  hours: { value: "07:30-01:30", status: "unverified", source_url: null },
  lat: 48.8541,
  lng: 2.3326,
  sources: [],
  fit_score: 64,
  gaps: [],
};

export const lostPlace = { ...flore, id: "paris-food-2", name: "No Coordinates Bistro", lat: null, lng: null };

export function tripWith(overrides: Record<string, any> = {}) {
  return {
    id: "t1",
    created_at: "2026-12-07T12:00:00",
    title: "Paris",
    form: {},
    brief: {
      travelers: [{ age: 34, notes: "manual wheelchair" }],
      origin: "Chicago",
      stops: [{ city: "Paris", country: "France", nights: 5 }],
      start_date: "2027-06-14",
      end_date: "2027-06-19",
      budget: { amount: 3500, currency: "USD", scope: "total", excludes: "flights" },
      interests: ["museums"],
      constraints: ["wheelchair"],
      priorities: { budget: 0.5, interests: 0.5, accessibility: 1, proximity: 0.5 },
      conflicts: [],
      open_questions: [],
    },
    questions: [],
    answers: [],
    options: [orsay, flore],
    saved: [],
    itinerary: [],
    issues: [],
    ...overrides,
  };
}
