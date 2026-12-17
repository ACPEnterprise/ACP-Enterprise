import { useState, type FormEvent } from "react";
import { Search } from "lucide-react";
import { Link } from "react-router";

import { useHcpCustomerSourceHistoryBySource, useHcpHistoricalCustomerSearch } from "../../hooks/useHcpSourceHistory";
import { useCustomerScope } from "../../hooks/useCustomerScope";
import type { CustomerSummary } from "../../types/customers";
import { Alert, Badge, Button, EmptyState, Input, Spinner } from "../../ui";
import { HistoryBoundary } from "./HistoryBoundary";
import { HcpHistoryDetails } from "./HcpHistoryDetails";

type HistorySearchProps = {
  readonly pagination?: { offset: number; onChange: (offset: number) => void };
  readonly rosterKey?: string;
  readonly nativeItems?: readonly CustomerSummary[];
  readonly query?: string;
};

export function HistoricalCustomerSearch(props: HistorySearchProps) {
  const scope = useCustomerScope();
  return (
    <HistoryBoundary key={JSON.stringify([scope, props.query])}>
      <HistorySearch {...props} />
    </HistoryBoundary>
  );
}

function HistorySearch({ pagination, rosterKey, nativeItems = [], query: controlledQuery }: HistorySearchProps) {
  const [input, setInput] = useState("");
  const [localQuery, setLocalQuery] = useState("");
  const [localOffset, setLocalOffset] = useState(0);
  const [selectedSourceId, setSelectedSourceId] = useState<string | null>(null);
  const query = controlledQuery ?? localQuery;
  const offset = pagination?.offset ?? localOffset;
  const search = useHcpHistoricalCustomerSearch(query, offset);
  const history = useHcpCustomerSourceHistoryBySource(selectedSourceId);

  const changePage = (nextOffset: number) => {
    setSelectedSourceId(null);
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
  const sourceItems = (results?.items ?? []).filter(
    (item) => !item.native_customer_id || !nativeIds.has(item.native_customer_id),
  );
  const standalone = controlledQuery === undefined;
  const earlierLocation = (item: (typeof sourceItems)[number]) => {
    const labels = item.earlier_customer_snapshot?.addresses.map(address =>
      [address.street || address.address, address.street_line_2, address.city, address.state, address.zip || address.postal_code]
        .filter(Boolean).join(", "),
    );
    const normalize = (text: string) => text.toLowerCase().replace(/[,\s]+/g, " ").trim();
    return labels?.find(label => normalize(label).includes(normalize(query))) ?? labels?.[0];
  };

  return (
    <div className="mt-5 border-t border-stroke pt-5">
      <div className="flex items-start gap-3">
        <Search className="mt-1 shrink-0 text-action-primary" size={20} />
        <div>
          <h3 className="font-semibold">Customers and service history</h3>
          <p className="mt-1 text-sm text-content-muted">Search the complete customer directory. Open any customer to review service history, invoices, payments, notes, photographs, and documents.</p>
          {standalone && <span className="sr-only">Older history is view-only</span>}
        </div>
      </div>
      {controlledQuery === undefined && <form className="mt-4 flex flex-col gap-3 sm:flex-row" onSubmit={submit}>
        <label className="relative min-w-0 flex-1">
          <span className="sr-only">Search historical customers</span>
          <Input aria-label="Search historical customers" className="pl-3" value={input} onChange={(event) => setInput(event.target.value)} placeholder="Name, phone, email, address, customer number, or source ID" />
        </label>
        <Button type="submit">Search history</Button>
        {query && <Button type="button" variant="ghost" onClick={() => { setInput(""); setLocalQuery(""); changePage(0); }}>Clear</Button>}
      </form>}

      {search.isLoading && <div className="mt-4"><Spinner label="Loading customers and service history" /></div>}
      {search.isError && <div className="mt-4"><Alert variant="warning" title="Some customer history is unavailable" action={<Button onClick={() => void search.refetch()}>Retry history search</Button>}>The source-backed history could not be loaded. Available customer records remain visible above.</Alert></div>}
      {results && (sourceItems.length > 0 || results.limited || offset > 0) && (
        <div className="mt-4">
          {sourceItems.length === 0 ? <p className="text-sm text-content-muted">No additional customers on this page.</p> : <ul className="divide-y divide-stroke rounded-lg border border-stroke">
            {sourceItems.map((item) => (
              <li className="p-3" key={item.source_customer_id}>
                {item.native_customer_id ? (
                  <Link state={{ rosterKey }} className="block min-h-11 text-left" to={`/customers/${item.native_customer_id}`}>
                    <span className="flex flex-wrap items-center gap-2"><strong>{item.display_name}</strong><Badge variant="information">Customer</Badge>{standalone && <span className="sr-only">OLDER HISTORY</span>}</span>
                    <span className="mt-1 block text-sm text-content-muted">{item.primary_location ?? "Location unavailable in source evidence"}</span>
                    {item.customer_evidence_disposition === "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE" && <span className="mt-1 block text-xs text-status-warning">Current Customer payload unavailable; child history remains held and source-backed.</span>}
                    {item.earlier_customer_snapshot && <span className="mt-1 block text-xs text-content-muted">HCP source-backed earlier snapshot ({item.earlier_customer_snapshot.acquisition_cutoff}): {item.earlier_customer_snapshot.display_name}{earlierLocation(item) ? ` · ${earlierLocation(item)}` : ""}. Not current Customer truth.</span>}
                  </Link>
                ) : (
                  <button className="block min-h-11 w-full text-left" type="button" onClick={() => setSelectedSourceId(item.source_customer_id)}>
                    <span className="flex flex-wrap items-center gap-2"><strong>{item.display_name}</strong><Badge variant="information">Customer</Badge>{standalone && <span className="sr-only">OLDER HISTORY</span>}</span>
                    <span className="mt-1 block text-sm text-content-muted">{item.primary_location ?? "Location unavailable in source evidence"}</span>
                    {item.customer_evidence_disposition === "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE" && <span className="mt-1 block text-xs text-status-warning">Current Customer payload unavailable; child history remains held and source-backed.</span>}
                    {item.earlier_customer_snapshot && <span className="mt-1 block text-xs text-content-muted">HCP source-backed earlier snapshot ({item.earlier_customer_snapshot.acquisition_cutoff}): {item.earlier_customer_snapshot.display_name}{earlierLocation(item) ? ` · ${earlierLocation(item)}` : ""}. Not current Customer truth.</span>}
                  </button>
                )}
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
      {history.isLoading && <div className="mt-4"><Spinner label="Loading customer service history" /></div>}
      {history.isError && <div className="mt-4"><Alert variant="warning" action={<Button onClick={() => void history.refetch()}>Retry selected history</Button>}>The selected customer history is unavailable. No missing information was inferred.</Alert></div>}
      {!history.isError && history.data && selectedSourceId && (
        history.data.source_customer_id === selectedSourceId
          ? <HistoryBoundary key={selectedSourceId}><HcpHistoryDetails history={history.data} refreshing={history.isFetching}
              retryFiles={() => void history.refetch()} /></HistoryBoundary>
          : <Alert variant="warning">The history response does not match the selected customer.</Alert>
      )}
    </div>
  );
}
