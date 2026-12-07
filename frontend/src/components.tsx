export function Badge({ kind, children }: { kind: string; children: string }) {
  return <span className={`badge badge-${kind}`}>{children}</span>;
}

export function StatusBadge({ status }: { status: string }) {
  return <Badge kind={status}>{status}</Badge>;
}

export function errorMessage(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}
