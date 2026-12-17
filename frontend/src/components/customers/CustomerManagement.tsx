import { SearchWarning } from "./SearchWarning";
import { contactMatchText } from "./contactMatchText";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { ChevronLeft, ChevronRight, Plus, Search, Star } from "lucide-react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";

import { getOperatorApiError } from "../../api/errors";
import { useIntakeAttempt, intakeMatch, needsDuplicateReview } from "../../hooks/useIntakeAttempt";
import { useCustomerScope } from "../../hooks/useCustomerScope";
import { useHasPermission } from "../../auth";
import {
  useCustomerMutations,
  useCustomerSearch,
} from "../../hooks/useCustomers";
import { customerContactPath, customerDetailPath, customerLocationPath } from "../../routing/paths";
import { serviceLocationLabel, type CustomerIntakeInput, type CustomerSearchCriteria, type DuplicateMatch } from "../../types/customers";
import { Alert, Button, Card, EmptyState, Input, Spinner } from "../../ui";
import { ArchivedCustomerRow } from "./ArchivedCustomerRow";
import { CustomerForm } from "./CustomerForm";
import { CustomerServiceSearch, type ServiceSearchState } from "./CustomerServiceSearch";
import { CustomerFileSearch, type FileSearchState } from "./CustomerFileSearch";
import { HistoricalCustomerSearch } from "./HistoricalCustomerSearch";

const PAGE_SIZE = 20;

type DirectoryFilters = {
  location: string;
  contact: string;
  sites: string;
  vip: string;
  sort: NonNullable<CustomerSearchCriteria["sort_by"]>;
  direction: NonNullable<CustomerSearchCriteria["sort_direction"]>;
};
const sortLabels: Record<DirectoryFilters["sort"], string> = {
  display_name: "Customer name", customer_number: "Customer number",
  created_at: "Date created", updated_at: "Last updated", status: "Status",
};
const defaults: DirectoryFilters = {
  location: "", contact: "", sites: "", vip: "", sort: "display_name", direction: "asc",
};
const selection = (value: string) => value === "" ? undefined : value === "yes";

type Roster = {
  filters: DirectoryFilters;
  search: string;
  status: string;
  customerType: string;
  recordState: "current" | "archived" | "all";
  page: number;
  historyOffset: number;
  serviceSearch: ServiceSearchState | null;
  fileSearch: FileSearchState | null;
};

export function CustomerManagement() {
  const scope = useCustomerScope();
  const location = useLocation();
  return <CustomerDirectory key={JSON.stringify([scope, location.key])} scope={scope} />;
}

function CustomerDirectory({ scope }: { scope: string }) {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const reviewId = searchParams.get("reviewCustomer") ?? "";
  const reviewCustomer = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(reviewId);
  const queryFromUrl = reviewCustomer ? reviewId : searchParams.get("query") ?? "";
  const canManage = useHasPermission("COMPANY_CUSTOMER_MANAGE");
  const client = useQueryClient();
  const location = useLocation();
  // Only an opaque navigation key crosses routes. Keep search terms in the
  // in-memory query cache, isolated by user, organization, branch and grants.
  const [saved] = useState(() => {
    const read = (key: string) => client.getQueryData<Roster>(["customer-roster", scope, key]);
    const previous = location.state?.rosterKey;
    return read(location.key) ?? (!reviewCustomer && !searchParams.has("query") && typeof previous === "string" ? read(previous) : undefined);
  });
  const [searchInput, setSearchInput] = useState(saved?.search ?? queryFromUrl);
  const [search, setSearch] = useState(saved?.search ?? queryFromUrl);
  const [filters, setFilters] = useState(saved?.filters ?? defaults);
  const [siteInput, setSiteInput] = useState(filters.location);
  const [status, setStatus] = useState(saved?.status ?? "");
  const [customerType, setCustomerType] = useState(saved?.customerType ?? "");
  const [recordState, setRecordState] = useState<Roster["recordState"]>(saved?.recordState ?? (reviewCustomer ? "all" : "current"));
  const [page, setPage] = useState(saved?.page ?? 1);
  const [serviceSearch, setServiceSearch] = useState(saved?.serviceSearch ?? null);
  const [jobLookup, setJobLookup] = useState(0);
  const [fileSearch, setFileSearch] = useState(saved?.fileSearch ?? null);
  const [historyOffset, setHistoryOffset] = useState(saved?.historyOffset ?? 0);
  useEffect(() => {
    client.setQueryData<Roster>(["customer-roster", scope, location.key], {
      search, status, customerType, recordState, filters, page, historyOffset, serviceSearch, fileSearch,
    });
  }, [client, scope, location.key, search, status, customerType, recordState, filters, page, historyOffset, serviceSearch, fileSearch]);
  const [isCreating, setIsCreating] = useState(false);
  const [duplicateWarnings, setDuplicateWarnings] = useState<DuplicateMatch[]>([]);

  const customers = useCustomerSearch({
    query: search || undefined,
    status: status ? status as "prospect" | "active" | "inactive" : undefined,
    customer_type: customerType ? customerType as "residential" | "commercial" | "municipal" | "hoa" | "property_management" : undefined,
    location_query: filters.location || undefined,
    has_active_service_locations: selection(filters.sites),
    has_preferred_contact: selection(filters.contact),
    is_vip: selection(filters.vip),
    sort_by: filters.sort,
    sort_direction: filters.direction,
    record_state: recordState,
    page,
    page_size: PAGE_SIZE,
  });
  const mutations = useCustomerMutations();

  const attempt = useIntakeAttempt();
  const saveIntake = (command: CustomerIntakeInput) => mutations.create.mutate(command, {
    onSuccess: result => {
      attempt.clear();
      setIsCreating(false);
      navigate(customerDetailPath(result.customer.id), { state: { rosterKey: location.key } });
    },
    onError: attempt.reject,
  });

  const checkIntake = (input: CustomerIntakeInput, submit: boolean) => {
    if (mutations.create.isPending || mutations.duplicateCheck.isPending) return;
    const retry = attempt.retry(input);
    if (submit && retry) return saveIntake(retry);
    mutations.duplicateCheck.mutate(intakeMatch(input), {
      onSuccess: matches => {
        setDuplicateWarnings(matches);
        if (!submit || needsDuplicateReview(matches, duplicateWarnings)) return;
        saveIntake(attempt.prepare(input, matches));
      },
    });
  };

  const filtered = Boolean(status || customerType || recordState !== "current"
    || filters.location || filters.contact || filters.sites || filters.vip);
  const sorted = filters.sort !== defaults.sort || filters.direction !== defaults.direction;
  const appliedFilters = [
    status, customerType.replaceAll("_", " "),
    recordState === "archived" ? "archived only" : recordState === "all" && "including archived",
    filters.location && `location “${filters.location}”`,
    filters.contact && (filters.contact === "yes" ? "preferred contact assigned" : "no preferred contact assigned"),
    filters.sites && (filters.sites === "yes" ? "with active service location" : "no active service locations"),
    filters.vip && (filters.vip === "yes" ? "VIP" : "non-VIP"),
    sorted && `sorted by ${sortLabels[filters.sort].toLowerCase()} ${filters.direction === "asc" ? "ascending" : "descending"}`,
  ].filter(Boolean).join(" · ");
  const changeFilters = (changes: Partial<DirectoryFilters>) => {
    setFilters(current => ({ ...current, ...changes }));
    setPage(1);
  };
  const submitSearch = (event: FormEvent) => {
    event.preventDefault();
    setPage(1);
    setHistoryOffset(0);
    setSearch(searchInput.trim());
    changeFilters({ location: siteInput.trim() });
  };
  const clearFilters = () => {
    setHistoryOffset(0);
    setFilters(defaults); setSiteInput("");
    setSearchInput(""); setSearch(""); setStatus(""); setCustomerType(""); setRecordState("current"); setPage(1);
  };

  return <div className="space-y-6">
    <section className="flex flex-col items-stretch gap-4 sm:flex-row sm:items-end sm:justify-between">
      <div className="min-w-0"><p className="text-sm font-medium text-action-primary">CRM</p><h2 className="mt-1 text-2xl font-bold tracking-tight sm:text-3xl">Customers</h2><p className="mt-2 text-content-muted">Search the complete customer directory and open any customer’s service history.</p></div>
      {canManage && <Button disabled={isCreating} type="button" onClick={() => { setDuplicateWarnings([]); setIsCreating(true); }} leadingIcon={<Plus size={18} />}>New Customer</Button>}
    </section>

    {canManage && isCreating && <Card className="p-ui-4 sm:p-ui-6"><h3 className="text-xl font-semibold">Create customer</h3><p className="mt-1 text-sm text-content-muted">Add the first service location now or save the customer and add locations later.</p><div className="mt-6"><CustomerForm rosterKey={location.key} duplicateWarnings={duplicateWarnings} isSaving={mutations.create.isPending} isCheckingDuplicates={mutations.duplicateCheck.isPending} error={mutations.create.error ?? mutations.duplicateCheck.error} onCancel={() => { attempt.clear(); setIsCreating(false); }} onIdentityChange={() => setDuplicateWarnings([])}
      onCheckDuplicates={(input) => checkIntake(input, false)}
      onSubmit={(input) => checkIntake(input, true)} /></div></Card>}

    <CustomerServiceSearch key={jobLookup} focusSearch={jobLookup > 0} state={serviceSearch} change={setServiceSearch} rosterKey={location.key} scope={scope} />
    <CustomerFileSearch state={fileSearch} change={setFileSearch} rosterKey={location.key} scope={scope}
      findJobs={({ customer, location, siteMode, siteId }) => {
        setServiceSearch({
          source: "imported", term: "", page: 1, customer, location,
          ...(siteMode === "exact" && { siteId }), ...(siteMode === "missing" && { missingSite: true }),
        });
        setJobLookup(previous => previous + 1);
      }} />
    <Card>
      <div className="border-b border-stroke p-ui-4 sm:p-ui-5">
        <form onSubmit={submitSearch} className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,0.8fr)_auto]">
          <label className="relative min-w-0"><span className="sr-only">Search customers and history</span><Search size={18} className="pointer-events-none absolute left-3 top-3 text-content-muted" /><Input aria-label="Search customers" maxLength={300} value={searchInput} onChange={(event) => setSearchInput(event.target.value)} placeholder="Name, number, contact, phone, email, or address" className="pl-10" /></label>
          <Input aria-label="Narrow customers by service location" placeholder="Service address, nickname or location ID" maxLength={300}
            value={siteInput} onChange={event => setSiteInput(event.target.value)} />
          <Button type="submit" variant="primary">Search</Button>
        </form>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <span className="text-xs text-content-muted">Search by name in either order, phone, email, contact role, street and city, location nickname, imported customer tag, or customer number. You can also paste a saved customer, contact or location ID.</span>
          <details className="w-full">
            <summary className="cursor-pointer text-xs font-semibold text-action-primary">More filters</summary>
            <div className="mt-2 grid gap-2 rounded-lg border border-stroke bg-surface p-3 sm:grid-cols-2 lg:grid-cols-4">
              <select aria-label="Customer status" className="min-h-10 rounded-lg border border-stroke-strong bg-surface px-3 text-sm" value={status} onChange={(event) => { setStatus(event.target.value); setPage(1); }}><option value="">All statuses</option><option value="prospect">Prospect</option><option value="active">Active</option><option value="inactive">Inactive</option></select>
              <select aria-label="Customer type" className="min-h-10 rounded-lg border border-stroke-strong bg-surface px-3 text-sm" value={customerType} onChange={(event) => { setCustomerType(event.target.value); setPage(1); }}><option value="">All types</option><option value="residential">Residential</option><option value="commercial">Commercial</option><option value="municipal">Municipal</option><option value="hoa">HOA</option><option value="property_management">Property management</option></select>
              <select aria-label="Customer record state" className="min-h-10 rounded-lg border border-stroke-strong bg-surface px-3 text-sm" value={recordState} onChange={(event) => { setRecordState(event.target.value as "current" | "archived" | "all"); setPage(1); }}><option value="current">Current records</option><option value="archived">Archived records</option><option value="all">Current and archived</option></select>
              <select aria-label="Preferred contact assignment" className="min-h-10 rounded-lg border border-stroke-strong bg-surface px-3 text-sm"
                value={filters.contact} onChange={event => changeFilters({ contact: event.target.value })}>
                <option value="">Any preferred contact status</option>
                <option value="yes">Preferred contact assigned</option>
                <option value="no">No preferred contact assigned</option>
              </select>
              <select aria-label="Active service locations" className="min-h-10 rounded-lg border border-stroke-strong bg-surface px-3 text-sm"
                value={filters.sites} onChange={event => changeFilters({ sites: event.target.value })}>
                <option value="">Any service location status</option>
                <option value="yes">With active service location</option>
                <option value="no">No active service locations</option>
              </select>
              <select aria-label="VIP status" className="min-h-10 rounded-lg border border-stroke-strong bg-surface px-3 text-sm"
                value={filters.vip} onChange={event => changeFilters({ vip: event.target.value })}>
                <option value="">Any VIP status</option><option value="yes">VIP customers</option><option value="no">Non-VIP customers</option>
              </select>
              <select aria-label="Sort customers by" className="min-h-10 rounded-lg border border-stroke-strong bg-surface px-3 text-sm"
                value={filters.sort} onChange={event => changeFilters({ sort: event.target.value as DirectoryFilters["sort"] })}>
                {Object.entries(sortLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
              </select>
              <select aria-label="Customer sort direction" className="min-h-10 rounded-lg border border-stroke-strong bg-surface px-3 text-sm"
                value={filters.direction} onChange={event => changeFilters({ direction: event.target.value as DirectoryFilters["direction"] })}>
                <option value="asc">Ascending</option><option value="desc">Descending</option>
              </select>
            </div>
          </details>
          {(filtered || sorted) && <p className="break-words text-xs text-content-muted">
            Saved customers · {appliedFilters}. Imported history uses the search and service location fields. Enter a service address or an exact HCP location ID.
          </p>}
          {(search || filtered || sorted) && <Button type="button" variant="ghost" onClick={clearFilters}>Clear filters</Button>}
        </div>
      </div>

      {customers.isLoading && <div className="flex justify-center p-ui-8"><Spinner label="Loading customers" /></div>}
      {customers.isError && (() => { const error = getOperatorApiError(customers.error, "Customer roster"); return <div className="p-ui-4"><Alert variant="danger" title={error.title} action={error.retryable ? <Button variant="outline" onClick={() => void customers.refetch()}>Retry</Button> : undefined}>{error.message}</Alert></div>; })()}
      {!!customers.data?.withheld && <SearchWarning label="Customer search" count={customers.data.withheld}
        empty={!customers.data.items.length} retry={() => void customers.refetch()} />}
      {customers.data && !customers.data.withheld && customers.data.items.length === 0 && customers.data.total_count > 0 && <EmptyState title="This roster page is no longer available." description="The authoritative result set changed. Return to the first page and refresh the current roster." primaryAction={<Button type="button" variant="outline" onClick={() => setPage(1)}>Return to first page</Button>} />}
      {customers.data && !customers.data.withheld && customers.data.items.length === 0 && customers.data.total_count === 0 && <EmptyState title={search || filtered ? "No Customers match these filters." : "No Customer records are available."} description={search || filtered ? "Change the search or filters." : "Customer history may still be importing or reconciling."} />}
      {customers.data && customers.data.items.length > 0 && <div className="divide-y divide-stroke"><div className="hidden grid-cols-[minmax(14rem,1.5fr)_minmax(14rem,1.4fr)_minmax(8rem,1fr)_minmax(12rem,1.2fr)_auto] gap-3 bg-surface-subtle px-ui-4 py-ui-2 text-overline uppercase tracking-wide text-content-muted sm:grid"><span>Customer</span><span>Primary location</span><span>Phone</span><span>Email</span><span>Status</span></div>{customers.data.items.map((customer) => customer.archived_at
        ? <ArchivedCustomerRow rosterKey={location.key} key={customer.id} customer={customer} />
        : <div key={customer.id}><Link state={{ rosterKey: location.key }} to={customerDetailPath(customer.id)} className="grid min-h-11 w-full min-w-0 gap-2 p-ui-3 text-left transition hover:bg-surface-subtle focus-visible:outline focus-visible:outline-2 focus-visible:outline-focus sm:grid-cols-[minmax(14rem,1.5fr)_minmax(14rem,1.4fr)_minmax(8rem,1fr)_minmax(12rem,1.2fr)_auto] sm:items-center sm:gap-3">
      <div className="min-w-0"><div className="flex min-w-0 items-center gap-2"><p className="truncate font-semibold text-content">{customer.display_name || customer.business_name || `${customer.first_name ?? ""} ${customer.last_name ?? ""}`.trim() || "Name unavailable"}</p>{customer.is_vip && <Star size={15} className="shrink-0 fill-amber-400 text-amber-400" />}</div><p className="mt-1 truncate text-xs text-content-muted">{customer.customer_number || "Number unavailable"} · {customer.customer_type}</p>
        {contactMatchText("customer", customer.matching_channels) && <p className="text-xs text-content-secondary">
          Matched · {contactMatchText("customer", customer.matching_channels)}
        </p>}
      </div>
        <p className="truncate text-sm text-content-secondary">{customer.primary_location ? `${[customer.primary_location.address_line_1, customer.primary_location.address_line_2].filter(Boolean).join(", ")}, ${customer.primary_location.city}, ${customer.primary_location.state} ${customer.primary_location.postal_code}` : "Location unavailable"}</p><p className="truncate text-sm text-content-secondary">{customer.primary_phone || "No phone"}</p><p className="truncate text-sm text-content-muted">{customer.email ?? "No email"}</p><span className={`w-fit rounded-full px-2.5 py-1 text-xs ${customer.archived_at || customer.status === "inactive" ? "bg-status-warning/15 text-status-warning" : "bg-status-success/15 text-status-success"}`}>{customer.archived_at ? "archived" : customer.status.replaceAll("_", " ")}</span>
      </Link>
      {customer.withheld_children && <p className="text-sm">Some contact or location records are unavailable pending review.</p>}
    {customer.preferred_contact_withheld && <p className="px-3 text-sm">Preferred contact unavailable pending review.</p>}
      {!!customer.matching_contacts?.length && (
        <ul aria-label="Matching contacts" className="mx-3 mb-3 divide-y divide-stroke rounded-lg bg-surface-subtle">
          {customer.matching_contacts.map(contact => (
            <li key={contact.id}>
              <Link to={customerContactPath(customer.id, contact.id)} state={{ rosterKey: location.key }}
                className="block min-h-11 break-words px-3 py-3 text-sm text-action-primary underline">
                {contact.active === false ? "Inactive contact" : "Matching contact"} · {[
                  [contact.first_name, contact.last_name].filter(Boolean).join(" "), contact.title, contact.relationship_or_role,
                  contactMatchText("contact", contact.matching_channels),
                ].filter(Boolean).join(" · ")}
              </Link>
            </li>
          ))}
        </ul>
      )}
      {!!customer.matching_locations?.length && (
        <ul aria-label="Matching service locations" className="mx-3 mb-3 divide-y divide-stroke rounded-lg bg-surface-subtle">
          {customer.matching_locations.map(site => (
            <li key={site.id}>
              <Link to={customerLocationPath(customer.id, site.id)} state={{ rosterKey: location.key }}
                className="block min-h-11 break-words px-3 py-3 text-sm text-action-primary underline">
                {site.active === false ? "Inactive location" : "Matching location"} · {serviceLocationLabel(site)}
              </Link>
            </li>
          ))}
        </ul>
      )}
      </div>)}</div>}
      {customers.data && (customers.data.items.length > 0 || !!customers.data.withheld) && customers.data.total_count > 0 && <div className="flex flex-col gap-3 border-t border-stroke p-ui-4 text-sm text-content-muted sm:flex-row sm:items-center sm:justify-between"><span>{customers.data.withheld ? "Result positions" : "Showing"} {(customers.data.page - 1) * customers.data.page_size + 1}–{Math.min(customers.data.page * customers.data.page_size, customers.data.total_count)} of {customers.data.total_count} Customers · page {customers.data.page} of {customers.data.total_pages}</span><div className="flex gap-2"><Button type="button" variant="outline" disabled={page === 1} onClick={() => setPage((value) => Math.max(1, value - 1))} leadingIcon={<ChevronLeft size={16} />}>Previous</Button><Button type="button" variant="outline" disabled={page >= customers.data.total_pages} onClick={() => setPage((value) => value + 1)} trailingIcon={<ChevronRight size={16} />}>Next</Button></div></div>}
      {!(reviewCustomer && search === reviewId) && <HistoricalCustomerSearch rosterKey={location.key} pagination={{ offset: historyOffset, onChange: setHistoryOffset }} query={search} locationQuery={filters.location} nativeItems={customers.data?.items ?? []} />}
    </Card>
  </div>;
}
