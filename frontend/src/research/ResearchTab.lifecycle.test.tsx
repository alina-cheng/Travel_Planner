// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { tripWith } from "../__acceptance__/fixtures";
import { ResearchTab } from "./ResearchTab";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("ResearchTab lifecycle", () => {
  it("does not start monitoring or publish a trip after unmounting mid-start", async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((r) => {
      release = r;
    });
    const urls: string[] = [];
    const fetchMock = vi.fn(async (input: any, init: any = {}) => {
      const url = String(input);
      urls.push(`${(init.method || "GET").toUpperCase()} ${url}`);
      if (url.includes("/research")) {
        await gate;
        return { ok: true, status: 200, json: async () => ({ status: "started" }), text: async () => "{}" };
      }
      if (url.includes("/events")) {
        return { ok: true, status: 200, json: async () => ({}), text: async () => "" };
      }
      return { ok: true, status: 200, json: async () => tripWith(), text: async () => "{}" };
    });
    vi.stubGlobal("fetch", fetchMock);
    const created: unknown[] = [];
    class FakeEventSource {
      onmessage: unknown = null;
      onerror: unknown = null;
      constructor(public url: string) {
        created.push(this);
      }
      close() {}
    }
    vi.stubGlobal("EventSource", FakeEventSource);
    const setIntervalSpy = vi.spyOn(globalThis, "setInterval");
    const onTripChange = vi.fn();

    const { unmount } = render(<ResearchTab trip={tripWith() as any} onTripChange={onTripChange} />);
    fireEvent.click(screen.getByRole("button", { name: /research all/i }));
    await waitFor(() => expect(urls.some((u) => u.startsWith("POST ") && u.includes("/research"))).toBe(true));

    unmount();
    release();
    await new Promise((r) => setTimeout(r, 30));

    expect(created).toHaveLength(0);
    expect(setIntervalSpy.mock.calls.filter((c) => c[1] === 2000)).toHaveLength(0);
    expect(onTripChange).not.toHaveBeenCalled();
    expect(urls.some((u) => u.startsWith("GET /api/trips/t1") && !u.includes("/events") && !u.endsWith("/budget"))).toBe(false);
    setIntervalSpy.mockRestore();
  });
});
