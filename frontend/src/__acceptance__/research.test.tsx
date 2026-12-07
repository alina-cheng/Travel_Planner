// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CompareTable } from "../research/CompareTable";
import { OptionCard } from "../research/OptionCard";
import { ResearchTab } from "../research/ResearchTab";
import { flore, mockFetch, orsay, tripWith } from "./fixtures";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("OptionCard", () => {
  it("shows fields with their status, sources, fit score and gaps", () => {
    const onToggleSave = vi.fn();
    render(<OptionCard option={orsay as any} saved={false} onToggleSave={onToggleSave} />);
    const card = screen.getByRole("article", { name: "Musee d'Orsay" });
    expect(within(card).getByText("16 EUR")).toBeInTheDocument();
    expect(within(card).getByText("Free under 18")).toBeInTheDocument();
    expect(within(card).getAllByText("confirmed").length).toBeGreaterThanOrEqual(3);
    expect(within(card).getByText("estimated")).toBeInTheDocument();
    expect(within(card).getByText("unverified")).toBeInTheDocument();
    const link = within(card).getAllByRole("link").find((a) => a.getAttribute("href") === "https://www.musee-orsay.fr/en/visit");
    expect(link).toBeDefined();
    expect(link).toHaveAttribute("target", "_blank");
    expect(within(card).getByText(/fit 82/i)).toBeInTheDocument();
    expect(within(card).getByText("Wheelchair loan not confirmed")).toBeInTheDocument();

    const save = within(card).getByRole("button", { name: /save/i });
    expect(save).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(save);
    expect(onToggleSave).toHaveBeenCalledWith("paris-activities-1", true);
  });

  it("shows a saved option as saved", () => {
    const onToggleSave = vi.fn();
    render(<OptionCard option={flore as any} saved={true} onToggleSave={onToggleSave} />);
    const save = screen.getByRole("button", { name: /saved/i });
    expect(save).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(save);
    expect(onToggleSave).toHaveBeenCalledWith("paris-food-1", false);
  });
});

describe("CompareTable", () => {
  it("puts options side by side", () => {
    render(<CompareTable options={[orsay, flore] as any} />);
    const table = screen.getByRole("table");
    expect(within(table).getByRole("columnheader", { name: "Musee d'Orsay" })).toBeInTheDocument();
    expect(within(table).getByRole("columnheader", { name: "Cafe de Flore" })).toBeInTheDocument();
    for (const label of ["Price", "Hours", "Age restriction", "Accessibility", "Address", "Fit score", "Sources"]) {
      expect(within(table).getByRole("rowheader", { name: label })).toBeInTheDocument();
    }
    const priceRow = within(table).getByRole("rowheader", { name: "Price" }).closest("tr")!;
    expect(priceRow).toHaveTextContent("16 EUR");
    expect(priceRow).toHaveTextContent("about 30 EUR");
    expect(priceRow).toHaveTextContent("estimated");
  });
});

describe("ResearchTab", () => {
  it("starts research, saves options and compares selected ones", async () => {
    const onTripChange = vi.fn();
    const calls = mockFetch({
      "POST /api/trips/t1/research": { status: "started" },
      "POST /api/trips/t1/saved": { saved: ["paris-activities-1"] },
      "GET /api/trips/t1": tripWith({ saved: ["paris-activities-1"] }),
    });
    render(<ResearchTab trip={tripWith() as any} onTripChange={onTripChange} />);

    expect(screen.getByRole("article", { name: "Musee d'Orsay" })).toBeInTheDocument();
    expect(screen.getByRole("article", { name: "Cafe de Flore" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /research all/i }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/trips/t1/research")).toBe(true));

    fireEvent.click(screen.getByRole("button", { name: /research food/i }));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/trips/t1/research?category=food")).toBe(true));

    const card = screen.getByRole("article", { name: "Musee d'Orsay" });
    fireEvent.click(within(card).getByRole("button", { name: /save/i }));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/trips/t1/saved" && c.body.option_id === "paris-activities-1" && c.body.saved === true)).toBe(true));
    await waitFor(() => expect(onTripChange).toHaveBeenCalled());

    fireEvent.click(screen.getByRole("checkbox", { name: /compare musee d'orsay/i }));
    fireEvent.click(screen.getByRole("checkbox", { name: /compare cafe de flore/i }));
    fireEvent.click(screen.getByRole("button", { name: /compare selected/i }));
    const table = await screen.findByRole("table");
    expect(within(table).getByRole("columnheader", { name: "Cafe de Flore" })).toBeInTheDocument();
  });
});
