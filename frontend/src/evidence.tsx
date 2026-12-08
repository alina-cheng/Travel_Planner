import { StatusBadge } from "./components";
import type { Claim } from "./types";

export function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

/** A link to the page that opens (in supporting browsers) at the quoted passage. */
export function quoteHref(url: string, quote?: string | null): string {
  if (!quote) return url;
  return `${url}#:~:text=${encodeURIComponent(quote).replace(/-/g, "%2D")}`;
}

function qualityLabel(q: string): string {
  return q === "third_party" ? "third-party" : q;
}

/** Status, verbatim quote, source quality, source link, corroboration and basis of one claim. */
export function Evidence({ claim }: { claim: Claim }) {
  const corroborated = (claim.corroborated_by ?? []).filter((u) => u && u !== claim.source_url);
  return (
    <>
      <StatusBadge status={claim.status} />
      {claim.source_quality && (
        <span className={`badge badge-quality badge-${claim.source_quality}`}>{qualityLabel(claim.source_quality)}</span>
      )}
      {claim.quote && <q className="claim-quote">{claim.quote}</q>}
      {claim.source_url && (
        <a className="claim-source" href={quoteHref(claim.source_url, claim.quote)} target="_blank" rel="noopener noreferrer">
          {hostOf(claim.source_url)}
        </a>
      )}
      {corroborated.length > 0 && (
        <span className="claim-also muted">
          also stated by{" "}
          {corroborated.map((u, i) => (
            <span key={u}>
              {i > 0 && ", "}
              <a href={u} target="_blank" rel="noopener noreferrer">
                {hostOf(u)}
              </a>
            </span>
          ))}
        </span>
      )}
      {claim.basis && <span className="claim-basis muted">{`Estimate: ${claim.basis}`}</span>}
    </>
  );
}
