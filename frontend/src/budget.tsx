import type { BudgetSummary } from "./types";

const usd = (n: number) => `$${Math.round(n).toLocaleString("en-US")}`;

interface Props {
  budget: BudgetSummary | null | undefined;
  names?: Record<string, string>;
}

/** Estimated total against the budget, as a sentence and a bar (not a table). */
export function BudgetBar({ budget, names = {} }: Props) {
  if (!budget || typeof budget.total_usd !== "number") return null;
  const total = budget.total_usd;
  const limit = typeof budget.budget_usd === "number" && budget.budget_usd > 0 ? budget.budget_usd : null;
  const status = budget.status === "within" || budget.status === "over" ? budget.status : "unknown";
  const verdict = status === "within" ? "within budget" : status === "over" ? "over budget" : "budget unknown";
  const summary = `Estimated total ${usd(total)}${limit != null ? ` of ${usd(limit)}` : ""} — ${verdict}`;
  const pct = limit != null ? Math.min(100, Math.round((total / limit) * 100)) : 0;
  const unknown = budget.unknown ?? [];
  return (
    <section className={`budget-bar budget-${status}`} aria-label="Budget">
      <p className="budget-summary">
        <strong>{summary}</strong>
      </p>
      {limit != null && (
        <div className="budget-track" aria-hidden="true">
          <div className="budget-fill" style={{ width: `${pct}%` }} />
        </div>
      )}
      <p className="muted budget-note">
        This is an estimate from researched prices and approximate exchange rates, not a quote.
        {budget.fx_source ? ` Exchange rates: ${budget.fx_source}.` : ""}
      </p>
      {unknown.length > 0 && (
        <p className="muted budget-unknown">
          {`No price found for: ${unknown.map((id) => names[id] ?? id).join(", ")}`}
        </p>
      )}
    </section>
  );
}
