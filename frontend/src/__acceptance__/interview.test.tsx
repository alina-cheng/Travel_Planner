// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { InterviewTab } from "../interview/InterviewTab";
import { mockFetch, tripWith } from "./fixtures";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const interviewResult = {
  brief: tripWith().brief,
  questions: [
    { id: "shower", question: "Do you need a roll-in shower?", why: "Hotel filter", choices: ["Yes", "No"], allow_free_text: true },
    { id: "pace", question: "How many sights per day?", why: "", choices: [], allow_free_text: true },
  ],
  conflicts: [{ issue: "Most Metro stations are not step-free", severity: "warning", suggestion: "Use buses and line 14" }],
  complete: false,
};

describe("InterviewTab", () => {
  it("submits the form, shows question cards and conflicts, and sends answers", async () => {
    const onTripChange = vi.fn();
    const calls = mockFetch({
      "POST /api/trips/t1/interview": (call: any) => (call.body.answers.length ? { ...interviewResult, questions: [], complete: true } : interviewResult),
      "GET /api/trips/t1": tripWith({ questions: interviewResult.questions }),
    });
    render(<InterviewTab trip={tripWith({ brief: { ...tripWith().brief, stops: [] } }) as any} onTripChange={onTripChange} />);

    fireEvent.change(screen.getByLabelText(/destinations/i), { target: { value: "Paris" } });
    fireEvent.change(screen.getByLabelText(/start date/i), { target: { value: "2027-06-14" } });
    fireEvent.change(screen.getByLabelText(/end date/i), { target: { value: "2027-06-19" } });
    fireEvent.change(screen.getByLabelText(/travelers/i), { target: { value: "2 adults" } });
    fireEvent.change(screen.getByLabelText(/budget/i), { target: { value: "3500 USD" } });
    fireEvent.change(screen.getByLabelText(/interests/i), { target: { value: "museums, cafes" } });
    fireEvent.change(screen.getByLabelText(/constraints/i), { target: { value: "manual wheelchair" } });
    fireEvent.click(screen.getByRole("button", { name: /start interview/i }));

    const card = await screen.findByRole("group", { name: "Do you need a roll-in shower?" });
    expect(calls[0].body.form).toMatchObject({ destinations: "Paris", constraints: "manual wheelchair" });
    expect(calls[0].body.answers).toEqual([]);
    expect(screen.getByRole("group", { name: "How many sights per day?" })).toBeInTheDocument();
    expect(screen.getByText(/Most Metro stations are not step-free/)).toBeInTheDocument();
    expect(screen.getAllByText(/warning/i).length).toBeGreaterThanOrEqual(1);

    const yes = within(card).getByRole("button", { name: "Yes" });
    fireEvent.click(yes);
    expect(yes).toHaveAttribute("aria-pressed", "true");
    const pace = screen.getByRole("group", { name: "How many sights per day?" });
    fireEvent.change(within(pace).getByLabelText(/your answer/i), { target: { value: "Two, slow pace" } });
    fireEvent.click(screen.getByRole("button", { name: /submit answers/i }));

    await screen.findByText(/interview complete/i);
    const answerCall = calls.find((c) => c.method === "POST" && c.body.answers.length);
    expect(answerCall!.body.answers).toEqual([
      { question_id: "shower", answer: "Yes" },
      { question_id: "pace", answer: "Two, slow pace" },
    ]);
    expect(answerCall!.body.form ?? null).toBeNull();
    await waitFor(() => expect(onTripChange).toHaveBeenCalled());
  });
});
