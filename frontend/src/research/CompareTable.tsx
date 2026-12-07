import { StatusBadge } from "../components";
import type { Claim, Option } from "../types";

type ClaimKey = "price" | "hours" | "age_restriction" | "accessibility" | "address";

const CLAIM_ROWS: { key: ClaimKey; label: string }[] = [
  { key: "price", label: "Price" },
  { key: "hours", label: "Hours" },
  { key: "age_restriction", label: "Age restriction" },
  { key: "accessibility", label: "Accessibility" },
  { key: "address", label: "Address" },
];

function ClaimCell({ claim }: { claim: Claim }) {
  return (
    <td>
      <span className="claim-value">{claim.value ?? "Unknown"}</span> <StatusBadge status={claim.status} />
    </td>
  );
}

export function CompareTable({ options }: { options: Option[] }) {
  return (
    <div className="compare-wrap">
      <table className="compare-table">
        <thead>
          <tr>
            <td />
            {options.map((o) => (
              <th key={o.id} scope="col">
                {o.name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {CLAIM_ROWS.map((row) => (
            <tr key={row.key}>
              <th scope="row">{row.label}</th>
              {options.map((o) => (
                <ClaimCell key={o.id} claim={o[row.key]} />
              ))}
            </tr>
          ))}
          <tr>
            <th scope="row">Fit score</th>
            {options.map((o) => (
              <td key={o.id}>{o.fit_score != null ? Math.round(o.fit_score) : "–"}</td>
            ))}
          </tr>
          <tr>
            <th scope="row">Sources</th>
            {options.map((o) => (
              <td key={o.id}>
                {o.sources.length === 0 ? (
                  <span className="muted">None</span>
                ) : (
                  <ul className="plain-list">
                    {o.sources.map((url) => (
                      <li key={url}>
                        <a href={url} target="_blank" rel="noopener noreferrer">
                          {url.replace(/^https?:\/\/(www\.)?/, "")}
                        </a>
                      </li>
                    ))}
                  </ul>
                )}
              </td>
            ))}
          </tr>
        </tbody>
      </table>
    </div>
  );
}
