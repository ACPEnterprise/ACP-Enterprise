import { useEffect, useState, type FormEvent } from "react";
import { Search } from "lucide-react";
import { Link } from "react-router";

import { useHcpCustomerSourceHistoryBySource, useHcpHistoricalCustomerSearch } from "../../hooks/useHcpSourceHistory";
import { useAuth } from "../../auth";
import type { CustomerSummary } from "../../types/customers";
import { Alert, Badge, Button, EmptyState, Input, Spinner } from "../../ui";
import { HcpHistoryDetails } from "./HcpHistoryDetails";

export function HistoricalCustomerSearch({
  nativeItems = [],
  query: controlledQuery,
}: {
  readonly nativeItems?: readonly CustomerSummary[];
  readonly query?: string;
}) {
  const { activeCompany, sessionId } = useAuth();
  const scopeKey = `${sessionId ?? "no-session"}:${activeCompany?.id ?? "no-company"}:${activeCompany?.default_branch_id ?? activeCompany?.branches[0]?.id ?? "no-branch"}`;
  const [input, setInput] = useState("");
  const [localQuery, setLocalQuery] = useState("");
  const [searchState, setSearchState] = useState({
    scopeKey,
    query: "",
    offset: 0,
    selectedSourceId: null as string | null,
  });
  const query = controlledQuery ?? localQuery;
  const stateForQuery = searchState.scopeKey === scopeKey && searchState.query === query
    ? searchState
    : { scopeKey, query, offset: 0, selectedSourceId: null };
  const search = useHcpHistoricalCustomerSearch(query, stateForQuery.offset);
  const history = useHcpCustomerSourceHistoryBySource(stateForQuery.selectedSourceId);

  useEffect(() => {
    setSearchState((current) => ({ ...current, scopeKey, offset: 0, selectedSourceId: null }));
  }, [scopeKey]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const nextQuery = input.trim();
    setLocalQuery(nextQuery);
    setSearchState({ scopeKey, query: nextQuery, offset: 0, selectedSourceId: null });
  };

  const nativeIds = new Set(nativeItems.map((item) => item.id));
  const sourceItems = (search.data?.items ?? []).filter(
    (item) => !item.native_customer_id || !nativeIds.has(item.native_customer_id),
  );
  const standalone = controlledQuery === undefined;
  const earlierLocation = (item: (typeof sourceItems)[number]) => {
    const address = item.earlier_customer_snapshot?.addresses[0];
    return address
      ? [address.street ?? address.address, address.street_line_2, address.city, address.state, address.zip]
        .filter(Boolean)
        .join(", ")
      : null;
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
        {query && <Button type="button" variant="ghost" onClick={() => { setInput(""); setLocalQuery(""); }}>Clear</Button>}
      </form>}

      {search.isLoading && <div className="mt-4"><Spinner label="Loading customers and service history" /></div>}
      {search.isError && <div className="mt-4"><Alert variant="warning" title="Some customer history is unavailable">The source-backed history could not be loaded. Available customer records remain visible above.</Alert></div>}
      {search.data && (sourceItems.length > 0 || search.data.limited || stateForQuery.offset > 0) && (
        <div className="mt-4">
          {sourceItems.length === 0 ? <p className="text-sm text-content-muted">No additional customers on this page.</p> : <ul className="divide-y divide-stroke rounded-lg border border-stroke">
            {sourceItems.map((item) => (
              <li className="p-3" key={item.source_customer_id}>
                {item.native_customer_id ? (
                  <Link className="block min-h-11 text-left" to={`/customers/${item.native_customer_id}`}>
                    <span className="flex flex-wrap items-center gap-2"><strong>{item.display_name}</strong><Badge variant="information">Customer</Badge>{standalone && <span className="sr-only">OLDER HISTORY</span>}</span>
                    <span className="mt-1 block text-sm text-content-muted">{item.primary_location ?? "Location unavailable in source evidence"}</span>
                    {item.customer_evidence_disposition === "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE" && <span className="mt-1 block text-xs text-status-warning">Current Customer payload unavailable; child history remains held and source-backed.</span>}
                    {item.earlier_customer_snapshot && <span className="mt-1 block text-xs text-content-muted">HCP source-backed earlier snapshot ({item.earlier_customer_snapshot.acquisition_cutoff}): {item.earlier_customer_snapshot.display_name}{earlierLocation(item) ? ` · ${earlierLocation(item)}` : ""}. Not current Customer truth.</span>}
                  </Link>
                ) : (
                  <button className="block min-h-11 w-full text-left" type="button" onClick={() => setSearchState({ scopeKey, query, offset: stateForQuery.offset, selectedSourceId: item.source_customer_id })}>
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
            <span>{search.data.match_count.toLocaleString()} source-backed customer records available</span>
            <div className="flex gap-2">
              <Button type="button" variant="outline" disabled={stateForQuery.offset === 0} onClick={() => setSearchState({ scopeKey, query, offset: Math.max(0, stateForQuery.offset - 20), selectedSourceId: null })}>Previous</Button>
              <Button type="button" variant="outline" disabled={!search.data.limited} onClick={() => setSearchState({ scopeKey, query, offset: stateForQuery.offset + 20, selectedSourceId: null })}>More customers</Button>
            </div>
          </div>
        </div>
      )}
      {search.data && sourceItems.length === 0 && search.data.match_count === 0 && <div className="mt-4"><EmptyState title="No additional customers match." description="Try a different name, contact value, address, or source ID." /></div>}
      {history.isLoading && <div className="mt-4"><Spinner label="Loading customer service history" /></div>}
      {history.isError && <div className="mt-4"><Alert variant="warning">The selected customer history is unavailable. No missing information was inferred.</Alert></div>}
      {!history.isError && history.data && stateForQuery.selectedSourceId && (
        history.data.source_customer_id === stateForQuery.selectedSourceId
          ? <HcpHistoryDetails history={history.data} />
          : <Alert variant="warning">The history response does not match the selected customer.</Alert>
      )}
    </div>
  );
}
