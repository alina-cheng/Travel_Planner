import { Badge } from "../components";
import type { CheckIssue } from "../types";

export function IssuesPanel({ issues }: { issues: CheckIssue[] }) {
  return (
    <section className="issues-panel">
      <h3>Schedule check</h3>
      {issues.length === 0 ? (
        <p className="muted">No issues found</p>
      ) : (
        <ul className="issue-list">
          {issues.map((issue, i) => (
            <li key={`${issue.item_id ?? "day"}-${issue.kind}-${i}`}>
              <Badge kind={`issue-${issue.kind}`}>{issue.kind}</Badge> <span>{issue.message}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
