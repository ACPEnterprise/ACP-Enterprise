import { ImportedEstimateHistory } from "./ImportedEstimateHistory";
import { contactMatchText } from "./contactMatchText";
import { historicalLabels } from "./historicalSearchText";
import { ImportedServiceHistory } from "./ImportedServiceHistory";
import { useState, type FormEvent } from "react";
import { Search } from "lucide-react";
import { Link } from "react-router";

import { useHcpCustomerSourceHistoryBySource, useHcpHistoricalCustomerSearch } from "../../hooks/useHcpSourceHistory";
import { useHasPermission } from "../../auth";
import { useCustomerScope } from "../../hooks/useCustomerScope";
import type { HcpHistoricalCustomerSearch } from "../../types/hcpSourceHistory";
import type { CustomerSummary } from "../../types/customers";
import { Alert, Badge, Button, EmptyState, Input, Spinner } from "../../ui";
import { nativeCustomerTarget, nativeLinkNotice } from "./nativeCustomerTarget";
import { HistoryBoundary } from "./HistoryBoundary";
import { HcpHistoryDetails } from "./HcpHistoryDetails";

type HistorySearchProps = {
  readonly pagination?: { offset: number; onChange: (offset: number) => void };
  readonly rosterKey?: string;
  readonly nativeItems?: readonly CustomerSummary[];
  readonly query?: string;
  readonly locationQuery?: string;
};

export function HistoricalCustomerSearch(props: HistorySearchProps) {
  const scope = useCustomerScope();
  return (
    <HistoryBoundary key={JSON.stringify([scope, props.query, props.locationQuery])}>
      <HistorySearch {...props} />
    </HistoryBoundary>
  );
}

function HistorySearch({ pagination, rosterKey, nativeItems = [], query: controlledQuery, locationQuery = "" }: HistorySearchProps) {
  const canReadEstimates = useHasPermission("COMPANY_ESTIMATE_READ");
  const canReadInvoices = useHasPermission("COMPANY_INVOICE_READ");
  const canReadPayments = useHasPermission("COMPANY_PAYMENT_READ");
  const canReadJobs = useHasPermission("COMPANY_JOB_READ");
  const full = canReadEstimates && canReadInvoices && canReadPayments;
  const canOpenHistory = canReadEstimates || canReadJobs;
  const [input, setInput] = useState("");
  const [localQuery, setLocalQuery] = useState("");
  const [localOffset, setLocalOffset] = useState(0);
  const [selection, setSelection] = useState<{ id: string; manifest: string; full: boolean } | null>(null);
  const query = controlledQuery ?? localQuery;
  const offset = pagination?.offset ?? localOffset;
  const search = useHcpHistoricalCustomerSearch(query, offset, locationQuery);


  const changePage = (nextOffset: number) => {
    setSelection(null);
    if (pagination) pagination.onChange(nextOffset);
    else setLocalOffset(nextOffset);
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setLocalQuery(input.trim());
    changePage(0);
  };

  const nativeIds = new Set(nativeItems.map((item) => item.id));
  const results = search.isError ? undefined : search.data;
  const sourceItems = (results?.items ?? []).filter(({ matching_reference: ref }) =>
    !ref || (ref.id === query.trim() && (ref.kind === "location" || (ref.kind === "job" && canReadJobs))),
  ).map(item => ({
    ...item, native_customer_id: nativeCustomerTarget(item),
    matching_sites: validSites(item.matching_sites),
    sourceChannels: contactMatchText("imported", item.matching_channels),
    earlierChannels: contactMatchText("imported", item.earlier_matching_channels),
  })).filter(
    (item) => !item.native_customer_id || !nativeIds.has(item.native_customer_id) || Boolean(item.matching_reference || item.matching_sites.length || item.sourceChannels || item.earlierChannels || item.matching_locations?.length || historicalLabels(item.matching_tags).length),
  );
  const selectedSourceId = canOpenHistory && selection && selection.full === full && selection.manifest === results?.source_manifest_sha256
    && sourceItems.some(item => item.source_customer_id === selection.id)
    ? selection.id : null;
  const history = useHcpCustomerSourceHistoryBySource(full ? selectedSourceId : null);
  const standalone = controlledQuery === undefined;
  const earlierLocation = (item: (typeof sourceItems)[number]) => {
    if (item.matching_locations?.some(location => location.kind === "earlier_snapshot")) return;
    const labels = item.earlier_customer_snapshot?.addresses.map(address =>
      [address.street || address.address, address.street_line_2, address.city, address.state, address.zip || address.postal_code]
        .filter(Boolean).join(", "),
    );
    const normalize = (text: string) => text.toLowerCase().replace(/[,\s]+/g, " ").trim();
    return labels?.find(label => normalize(label).includes(normalize(query))) ?? labels?.[0];
  };

  const resultLabel = (item: (typeof sourceItems)[number]) => (
    <>
      <span className="flex flex-wrap items-center gap-2"><strong>{item.display_name}</strong><Badge variant="information">Customer</Badge>{standalone && <span className="sr-only">OLDER HISTORY</span>}</span>
      <span className="mt-1 block text-sm text-content-muted">{item.primary_location ?? "Location unavailable in source evidence"}</span>
      <span className="block break-all text-xs text-content-muted">
        {item.customer_number && `Customer #${item.customer_number} · `}HCP ID {item.source_customer_id}
      </span>
      {item.matching_reference && <span className="block break-words text-sm">
        Matched HCP {item.matching_reference.kind} ID · {item.matching_reference.id}
        {item.matching_reference.address && " · " + item.matching_reference.address}
      </span>}
      {item.sourceChannels && <span className="block">Imported match · {item.sourceChannels}</span>}
      {item.earlierChannels && <span className="block">Earlier snapshot match · {item.earlierChannels}</span>}
      {!!historicalLabels(item.matching_tags).length && <span className="block">Matching customer tags · {historicalLabels(item.matching_tags).join(", ")}</span>}
      {item.matching_locations?.map(({ kind, label }) => (
        <span key={kind + label} className="block text-sm">
          {{ customer: "Matching service location", earlier_snapshot: "Earlier address", job: "Historical job address" }[kind]} · {label}
        </span>
      ))}
      {item.customer_evidence_disposition === "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE" && <span className="mt-1 block text-xs text-status-warning">Current Customer payload unavailable; child history remains held and source-backed.</span>}
      {item.earlier_customer_snapshot && <span className="mt-1 block text-xs text-content-muted">HCP source-backed earlier snapshot ({item.earlier_customer_snapshot.acquisition_cutoff}): {item.earlier_customer_snapshot.display_name}{earlierLocation(item) ? ` · ${earlierLocation(item)}` : ""}. Not current Customer truth.</span>}
    </>
  );

  return (
    <div className="mt-5 border-t border-stroke pt-5">
      <div className="flex items-start gap-3">
        <Search className="mt-1 shrink-0 text-action-primary" size={20} />
        <div>
          <h3 className="font-semibold">Customers and service history</h3>
          <p className="mt-1 text-sm text-content-muted">Search service history by name, contact information, service address, customer number, or Housecall Pro customer ID.
            {" "}You can also paste an exact HCP location ID{canReadJobs && " or job ID"}.</p>
          {standalone && <span className="sr-only">Older history is view-only</span>}
        </div>
      </div>
      {controlledQuery === undefined && <form className="mt-4 flex flex-col gap-3 sm:flex-row" onSubmit={submit}>
        <label className="relative min-w-0 flex-1">
          <span className="sr-only">Search historical customers</span>
          <Input aria-label="Search historical customers" className="pl-3" value={input} onChange={(event) => setInput(event.target.value)} placeholder="Name, phone, email, address, tag, customer number, or source ID" />
        </label>
        <Button type="submit">Search history</Button>
        {query && <Button type="button" variant="ghost" onClick={() => { setInput(""); setLocalQuery(""); changePage(0); }}>Clear</Button>}
      </form>}

      {[query, locationQuery].some(value => value.trim().length === 1) && <p role="status">Enter at least two characters in each filled search field to search history.</p>}
      {!!results?.held_customer_count && <p role="status" className="mt-3 text-sm text-status-warning">
        Conflicting customer records withheld for reconciliation · {results.held_customer_count.toLocaleString()}
      </p>}
      {search.isLoading && <div className="mt-4"><Spinner label="Loading customers and service history" /></div>}
      {search.isError && <div className="mt-4"><Alert variant="warning" title="Some customer history is unavailable" action={<Button onClick={() => void search.refetch()}>Retry history search</Button>}>The source-backed history could not be loaded. Available customer records remain visible above.</Alert></div>}
      {results && (sourceItems.length > 0 || results.limited || offset > 0) && (
        <div className="mt-4">
          {!canOpenHistory && sourceItems.length > 0 && <p className="mb-2 text-sm text-content-muted">Your access is limited to directory information for imported records.</p>}
          {sourceItems.length === 0 ? <p className="text-sm text-content-muted">No additional customers on this page.</p> : <ul className="divide-y divide-stroke rounded-lg border border-stroke">
            {sourceItems.map((item) => (
              <li className="p-3" key={item.source_customer_id}>
                {item.native_customer_id ? (
                  <Link state={{ rosterKey }} className="block min-h-11 text-left" to={`/customers/${item.native_customer_id}`}>
                    {resultLabel(item)}
                  </Link>
                ) : !canOpenHistory && resultLabel(item)}
                {!item.native_customer_id && item.native_link_status && item.native_link_status !== "unlinked" &&
                  <p className="text-sm text-content-muted">{nativeLinkNotice(item)}</p>}
                {canOpenHistory && (
                  <button className={item.native_customer_id ? "block min-h-11 text-sm text-action-primary" : "block min-h-11 w-full text-left"} type="button" aria-pressed={selectedSourceId === item.source_customer_id}
                    onClick={() => setSelection(selectedSourceId === item.source_customer_id
                      ? null : { id: item.source_customer_id, full, manifest: results.source_manifest_sha256 })}>
                    {item.native_customer_id ? <>
                      {selectedSourceId === item.source_customer_id ? "Close" : "Open"} {full ? "imported history" : canReadJobs ? "imported service history" : "imported estimates"}{" "}
                      <span className="sr-only">for {item.display_name} · HCP ID {item.source_customer_id}</span>
                    </> : resultLabel(item)}
                  </button>
                )}
                {item.matching_sites.length > 0 && <MatchedSites
                  key={JSON.stringify([results.source_manifest_sha256, item.source_customer_id, item.matching_sites])}
                  manifest={results.source_manifest_sha256} sourceId={item.source_customer_id}
                  sites={item.matching_sites} canReadJobs={canReadJobs} canReadEstimates={canReadEstimates} />}
                {item.matching_reference?.kind === "location" && (canReadJobs || canReadEstimates) && <MatchedSites
                  key={JSON.stringify([results.source_manifest_sha256, item.source_customer_id, item.matching_reference.id])}
                  manifest={results.source_manifest_sha256} sourceId={item.source_customer_id}
                  sites={[item.matching_reference]} canReadJobs={canReadJobs} canReadEstimates={canReadEstimates} exact />}
                {canReadJobs && item.matching_reference?.kind === "job" && <MatchedJob
                  key={JSON.stringify([results.source_manifest_sha256, item.source_customer_id, item.matching_reference.kind, item.matching_reference.id])}
                  manifest={results.source_manifest_sha256} sourceId={item.source_customer_id} jobId={item.matching_reference.id} />}
              </li>
            ))}
          </ul>}
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-xs text-content-muted">
            <span>{results.match_count.toLocaleString()} source-backed customer records available</span>
            <div className="flex gap-2">
              <Button type="button" variant="outline" disabled={offset === 0} onClick={() => changePage(Math.max(0, offset - 20))}>Previous</Button>
              <Button type="button" variant="outline" disabled={!results.limited} onClick={() => changePage(offset + 20)}>More customers</Button>
            </div>
          </div>
        </div>
      )}
      {results && sourceItems.length === 0 && results.match_count === 0 && <div className="mt-4"><EmptyState title="No additional customers match." description="Try a different name, contact value, address, or source ID." /></div>}
      {results && selection && !selectedSourceId && <Alert variant="warning" action={<Button onClick={() => setSelection(null)}>Dismiss</Button>}>
        The directory changed. Select a customer again to open their history.
      </Alert>}
      {selectedSourceId && canReadEstimates && results &&
        <ImportedEstimateHistory sourceId={selectedSourceId} manifest={results.source_manifest_sha256} propertySearch={full && !history.isError} initiallyOpen={!canReadJobs && !full} />}
      {selectedSourceId && canReadJobs && (!full || history.isError) && results && <ImportedServiceHistory sourceId={selectedSourceId} manifest={results.source_manifest_sha256} />}
      {full && selectedSourceId && history.isLoading && <div className="mt-4"><Spinner label="Loading customer service history" /></div>}
      {full && selectedSourceId && history.isError && <div className="mt-4"><Alert variant="warning" action={<Button onClick={() => void history.refetch()}>Retry selected history</Button>}>The selected customer history is unavailable. No missing information was inferred.</Alert></div>}
      {full && !history.isError && history.data && selectedSourceId && (
        history.data.source_customer_id === selectedSourceId && !!results?.source_manifest_sha256
            && history.data.source_manifest_sha256 === results.source_manifest_sha256
          ? <HistoryBoundary key={selectedSourceId}><HcpHistoryDetails history={history.data} refreshing={history.isFetching}
              retryFiles={() => void history.refetch()} /></HistoryBoundary>
          : <Alert variant="warning" action={<Button onClick={() => { void search.refetch(); void history.refetch(); }}>Refresh history</Button>}>
              The history response does not match the selected customer or directory version.
            </Alert>
      )}
    </div>
  );
}

type ListedSite = NonNullable<HcpHistoricalCustomerSearch["items"][number]["matching_sites"]>[number];

function validSites(rows: ListedSite[] | undefined) {
  if (!Array.isArray(rows)) return [];
  const counts = new Map<string, number>();
  for (const row of rows) {
    if (typeof row?.id === "string") counts.set(row.id, (counts.get(row.id) ?? 0) + 1);
  }
  return rows.filter(row => typeof row?.id === "string" && row.id && row.id === row.id.trim()
    && counts.get(row.id) === 1 && (row.address === null || typeof row.address === "string"));
}

function MatchedSites({ sites, sourceId, manifest, canReadJobs, canReadEstimates, exact }: {
  canReadEstimates: boolean; exact?: boolean;
  sites: ListedSite[]; sourceId: string; manifest: string; canReadJobs: boolean;
}) {
  const [selected, setSelected] = useState<{ id: string; kind: "jobs" | "estimates" }>();
  const jobSite = selected?.kind === "jobs" ? selected.id : undefined;
  const estimateSite = selected?.kind === "estimates" ? selected.id : undefined;
  return <div className="mt-2 space-y-2">
    {sites.map(site => <div className="flex flex-wrap items-center gap-2 text-sm" key={site.id}>
      {!exact && <span className="break-all">{site.address || "Address unavailable"} · HCP location ID {site.id}</span>}
      {canReadJobs && <Button type="button" variant="outline" aria-expanded={jobSite === site.id}
        aria-label={exact ? undefined : `${jobSite === site.id ? "Close" : "View"} location history for ${site.id}`}
        onClick={() => setSelected(jobSite === site.id ? undefined : { id: site.id, kind: "jobs" })}>
        {jobSite === site.id ? "Close" : "View"} {exact ? "matched location history" : "location history"}
      </Button>}
      {canReadEstimates && <Button type="button" variant="outline" aria-expanded={estimateSite === site.id}
        aria-label={`${estimateSite === site.id ? "Close" : "View"} estimates for ${site.id}`}
        onClick={() => setSelected(estimateSite === site.id ? undefined : { id: site.id, kind: "estimates" })}>
        {estimateSite === site.id ? "Close" : "View"} location estimates
      </Button>}
    </div>)}
    {canReadJobs && jobSite && <ImportedServiceHistory sourceId={sourceId} manifest={manifest} locationId={jobSite} />}
    {canReadEstimates && estimateSite && <ImportedEstimateHistory sourceId={sourceId} manifest={manifest} locationId={estimateSite} />}
  </div>;
}

function MatchedJob(props: { sourceId: string; jobId: string; manifest: string }) {
  const [open, setOpen] = useState(false);
  return <>
    <Button type="button" variant="outline" aria-expanded={open} onClick={() => setOpen(!open)}>
      {open ? "Close" : "View"} matched job
    </Button>
    {open && <ImportedServiceHistory {...props} />}
  </>;
}
