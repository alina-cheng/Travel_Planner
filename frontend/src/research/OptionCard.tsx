import { StatusBadge } from "../components";
import type { Claim, Option } from "../types";

function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

export function ClaimRow({ label, claim }: { label: string; claim: Claim }) {
  return (
    <div className="claim-row">
      <span className="claim-label">{label}</span>
      <span className="claim-value">{claim.value ?? "Unknown"}</span>
      <StatusBadge status={claim.status} />
    </div>
  );
}

interface Props {
  option: Option;
  saved: boolean;
  onToggleSave: (optionId: string, saved: boolean) => void;
}

export function OptionCard({ option, saved, onToggleSave }: Props) {
  const breakdown = Object.entries(option.fit_breakdown ?? {});
  const breakdownText = breakdown.map(([k, v]) => `${k} ${v}`).join(", ");
  return (
    <article className="option-card" aria-label={option.name} data-category={option.category}>
      <header className="option-head">
        <div>
          <h4>{option.name}</h4>
          <p className="muted">
            {option.city} · {option.category}
          </p>
        </div>
        <button
          type="button"
          className={saved ? "save-btn is-saved" : "save-btn"}
          aria-pressed={saved}
          onClick={() => onToggleSave(option.id, !saved)}
        >
          {saved ? "Saved" : "Save"}
        </button>
      </header>
      {option.description && <p>{option.description}</p>}
      <div className="claims">
        <ClaimRow label="Price" claim={option.price} />
        <ClaimRow label="Hours" claim={option.hours} />
        <ClaimRow label="Age restriction" claim={option.age_restriction} />
        <ClaimRow label="Accessibility" claim={option.accessibility} />
        <ClaimRow label="Address" claim={option.address} />
      </div>
      {option.transport_notes && (
        <p className="transport">
          <strong>Getting there:</strong> {option.transport_notes}
        </p>
      )}
      {option.fit_score != null && (
        <p className="fit" title={breakdownText || undefined}>
          <span className="fit-score">{`Fit ${Math.round(option.fit_score)}`}</span>
          {breakdownText && <small className="muted"> ({breakdownText})</small>}
        </p>
      )}
      {option.gaps.length > 0 && (
        <div className="gaps">
          <strong>Still unknown</strong>
          <ul>
            {option.gaps.map((gap, i) => (
              <li key={i}>{gap}</li>
            ))}
          </ul>
        </div>
      )}
      {option.sources.length > 0 && (
        <div className="sources">
          <strong>Sources</strong>
          <ul>
            {option.sources.map((url) => (
              <li key={url}>
                <a href={url} target="_blank" rel="noopener noreferrer">
                  {hostOf(url)}
                </a>
              </li>
            ))}
          </ul>
        </div>
      )}
    </article>
  );
}
