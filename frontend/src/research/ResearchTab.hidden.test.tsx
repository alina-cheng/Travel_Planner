// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { flore, mockFetch, tripWith } from "../__acceptance__/fixtures";
import { ResearchTab } from "./ResearchTab";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("hidden options and comparison", () => {
  it("drops a newly hidden option from the comparison and cannot compare it while hidden", async () => {
    const calls = mockFetch({
      "GET /api/trips/t1/budget": { total_usd: 0, budget_usd: 100, status: "within", status_label: "estimated", lines: [], unknown: [], fx_source: "" },
      "POST /api/trips/t1/hidden": { hidden: [flore.id] },
      "GET /api/trips/t1": tripWith({ hidden: [flore.id] }),
    });
    render(<ResearchTab trip={tripWith() as any} onTripChange={vi.fn()} />);
    fireEvent.click(screen.getByRole("checkbox", { name: /compare musee d'orsay/i }));
    fireEvent.click(screen.getByRole("checkbox", { name: /compare cafe de flore/i }));
    fireEvent.click(screen.getByRole("button", { name: /compare selected/i }));
    expect(screen.getByRole("table")).toHaveTextContent("Cafe de Flore");

    fireEvent.click(within(screen.getByRole("article", { name: "Cafe de Flore" })).getByRole("button", { name: /hide/i }));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/trips/t1/hidden")).toBe(true));
    await waitFor(() => expect(screen.queryByRole("table")).not.toBeInTheDocument());
    expect(screen.queryByText("Cafe de Flore", { selector: "th, td" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /compare selected/i })).toBeDisabled();

    // with "Show hidden" ticked, the hidden option still cannot be selected for comparison
    fireEvent.click(screen.getByRole("checkbox", { name: /show hidden/i }));
    expect(screen.getByRole("checkbox", { name: /compare cafe de flore/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /compare selected/i })).toBeDisabled();
  });
});
