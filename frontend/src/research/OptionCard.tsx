import { Evidence, hostOf } from "../evidence";
import type { Claim, Option, TravelFromLodging } from "../types";

export function ClaimRow({ label, claim }: { label: string; claim: Claim }) {
  return (
    <div className="claim-row">
      <span className="claim-label">{label}</span>
      <span className="claim-value">{claim.value ?? "Unknown"}</span>
      <Evidence claim={claim} />
    </div>
  );
}

function travelLine(t: TravelFromLodging): string {
  const how = t.mode === "walking" ? "on foot" : t.mode === "driving" ? "by car" : t.mode;
  return `${t.minutes} min ${how} from ${t.from_name} (${t.status ?? "estimated"}, ${t.source})`;
}

interface Props {
  option: Option;
  saved: boolean;
  onToggleSave: (optionId: string, saved: boolean) => void;
  onToggleHide?: (optionId: string, hidden: boolean) => void;
  hidden?: boolean;
}

export function OptionCard({ option, saved, onToggleSave, onToggleHide, hidden = false }: Props) {
  const breakdown = Object.entries(option.fit_breakdown ?? {});
  const breakdownText = breakdown.map(([k, v]) => `${k} ${v}`).join(", ");
  const viable = typeof option.viable === "boolean" ? option.viable : undefined;
  const reasons = option.viability ?? [];
  const gaps = option.gaps ?? [];
  const sources = option.sources ?? [];
  const classes = ["option-card"];
  if (viable === false) classes.push("is-muted");
  if (hidden) classes.push("is-hidden-option");
  return (
    <article
      className={classes.join(" ")}
      aria-label={option.name}
      data-category={option.category}
      data-viable={viable === undefined ? undefined : String(viable)}
    >
      <header className="option-head">
        <div>
          <h4>{option.name}</h4>
          <p className="muted">
            {option.city} · {option.category}
            {option.website && (
              <>
                {" · "}
                <a href={option.website} target="_blank" rel="noopener noreferrer">
                  {`Website (${hostOf(option.website)})`}
                </a>
              </>
            )}
          </p>
        </div>
        <div className="option-actions">
          <button
            type="button"
            className={saved ? "save-btn is-saved" : "save-btn"}
            aria-pressed={saved}
            onClick={() => onToggleSave(option.id, !saved)}
          >
            {saved ? "Saved" : "Save"}
          </button>
          {onToggleHide && (
            <button type="button" className="hide-btn" onClick={() => onToggleHide(option.id, !hidden)}>
              {hidden ? "Unhide" : "Hide"}
            </button>
          )}
        </div>
      </header>
      {viable === false && (
        <div className="viability-box" role="note">
          <strong>Doesn't fit your brief</strong>
          {reasons.length > 0 && (
            <ul>
              {reasons.map((r, i) => (
                <li key={i}>{r}</li>
              ))}
            </ul>
          )}
        </div>
      )}
      {option.description && <p>{option.description}</p>}
      <div className="claims">
        <ClaimRow label="Price" claim={option.price} />
        <ClaimRow label="Hours" claim={option.hours} />
        {option.duration && <ClaimRow label="Duration" claim={option.duration} />}
        <ClaimRow label="Age restriction" claim={option.age_restriction} />
        <ClaimRow label="Accessibility" claim={option.accessibility} />
        <ClaimRow label="Address" claim={option.address} />
      </div>
      {option.travel_from_lodging && <p className="travel-from-lodging">{travelLine(option.travel_from_lodging)}</p>}
      {option.transport_notes && (
        <p className="transport">
          <strong>Getting there:</strong> {option.transport_notes}
        </p>
      )}
      {option.departures && option.departures.length > 0 && (
        <p className="departures">
          <strong>Departures:</strong> {option.departures.join(", ")}
        </p>
      )}
      {option.fit_score != null && (
        <p className="fit" title={breakdownText || undefined}>
          <span className="fit-score">{`Fit ${Math.round(option.fit_score)}`}</span>
          {breakdownText && <small className="muted"> ({breakdownText})</small>}
        </p>
      )}
      {gaps.length > 0 && (
        <div className="gaps">
          <strong>Still unknown</strong>
          <ul>
            {gaps.map((gap, i) => (
              <li key={i}>{gap}</li>
            ))}
          </ul>
        </div>
      )}
      {sources.length > 0 && (
        <div className="sources">
          <strong>Sources</strong>
          <ul>
            {sources.map((url) => (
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
