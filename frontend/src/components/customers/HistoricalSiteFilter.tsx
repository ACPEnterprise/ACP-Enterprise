type Site = { id?: string | null; label: string };

export function HistoricalSiteFilter({ sites, selection, select, estimates = false }: {
  estimates?: boolean;
  sites: Site[]; selection: string; select: (value: string) => void;
}) {
  const labels = new Map<string, string>();
  let missing = false;
  for (const { id, label } of sites) {
    if (!id) {
      missing = true;
      continue;
    }
    const other = labels.get(id);
    labels.set(id, other && other !== label ? "Multiple recorded addresses" : label);
  }
  if (!labels.size && !selection) return null;
  const title = estimates ? "Estimate location" : "Historical service location";
  return <label className="my-3 block text-sm font-medium">
    {title}
    <select aria-label={title} value={selection}
      onChange={event => select(event.target.value)}
      className="block min-h-11 w-full max-w-full rounded-lg border border-stroke bg-surface px-2 text-sm">
      <option value="">All historical locations</option>
      {Array.from(labels, ([id, label]) => <option key={id} value={"id:" + id}>{label} · {id}</option>)}
      {missing && <option value="missing">No location ID in source</option>}
    </select>
    <span className="text-xs font-normal text-content-muted">
      {estimates ? "Filters each estimate version by its recorded HCP location ID."
        : "Filters jobs and their files by the location ID recorded on each job."}
    </span>
  </label>;
}

export function HeldLocationNotice({ count }: { count?: number }) {
  if (!count || !Number.isSafeInteger(count) || count < 1) return null;
  return <p role="status" className="text-sm">
    {count === 1 ? "One imported location is" : count + " imported locations are"} withheld for reconciliation.
    Job addresses reflect the original service records.
  </p>;
}

export function JobLocationIdentity({ id }: { id?: string | null }) {
  return <p className="break-all text-xs text-content-muted">
    {id ? "HCP location ID · " + id : "No location ID in source"}
  </p>;
}
