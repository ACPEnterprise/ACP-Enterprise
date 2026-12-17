import { JobLocationIdentity } from "./HistoricalSiteFilter";
import { EstimateOptions } from "./EstimateOptions";
import { type EstimateOption, validEstimateOptions } from "./validateEstimateOptions";
import { SearchWarning } from "./SearchWarning";
import { searchRows } from "../../api/searchRows";
import { appointmentKeys } from "../../hooks/useScheduling";
import { AppointmentMatch } from "./AppointmentHistory";
import { searchAppointments, type Visit } from "./appointmentSearch";
import { historicalLabels } from "./historicalSearchText";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";

import { apiClient } from "../../api/client";
import { useAuth, useHasPermission } from "../../auth";
import { customerDetailPath, customerLocationPath, jobDetailPath } from "../../routing/paths";
import { Alert, Button, Card, Input, Spinner } from "../../ui";
import { NativeCustomerLink } from "./NativeCustomerLink";
import type { NativeBinding } from "./nativeCustomerTarget";
import { ImportedServiceHistory } from "./ImportedServiceHistory";

const sources = {
  notes: "Customer notes",
  jobs: "Saved jobs",
  appointments: "Saved appointments",
  imported: "Imported jobs",
  estimates: "Imported estimates",
  earlierEstimates: "Earlier estimate versions",
  archiveNotes: "Imported customer notes",
};
type Source = keyof typeof sources;
export type ServiceSearchState = { source: Source; term: string; customer: string; location: string; siteId?: string; missingSite?: boolean; page: number };
type Props = {
  focusSearch?: boolean;
  state: ServiceSearchState | null;
  change: (state: ServiceSearchState | null) => void;
  rosterKey: string;
  scope: string;
};
const noteLabels = {
  note: "Note", context: "Internal context", location: "Property notes", contact: "Contact notes",
};
const importedEstimatesUrl = "/api/v1/migration/source-history/estimates/search";
const importedNotesUrl = "/api/v1/migration/source-history/notes/search";

type Match = NativeBinding & {
  earlier_cutoff?: string;
  earlier_visit_id?: string;
  estimate_number?: string | null; status?: string | null; source_location_id?: string | null;
  options?: EstimateOption[];
  visit?: Visit;
  kind?: keyof typeof noteLabels; content?: string;
  id: string; customer_id: string; display_name: string;
  customer_number?: string; created_at?: string; job_number?: string | null;
  site?: string; address?: string;
  matching_tags?: string[]; matching_technicians?: string[];
  service_address?: string | null; completed_date?: string | null; scheduled_date?: string | null;
};
type Results = { items: Match[]; has_more: boolean; source_manifest_sha256?: string; branch_id?: string };

const nativeId = (value: unknown) => typeof value === "string" && /^[a-zA-Z0-9_-]+$/.test(value);
const nonempty = (value: unknown) => typeof value === "string" && value.trim().length > 0;

function notePath(row: Match) {
  const path = customerDetailPath(row.customer_id);
  switch (row.kind) {
    case "location": return customerLocationPath(row.customer_id, row.id);
    case "context": return path + "#internal-context";
    case "contact": return path + "#contact-" + row.id;
    default: return path + "#note-" + row.id;
  }
}

function ImportedNote({ row, state, pin, branch, scope }: {
  row: Match; state: ServiceSearchState; pin: string; branch: string; scope: string;
}) {
  const note = useQuery({
    queryKey: ["imported-customer-note", scope, pin, row.id, state],
    retry: false,
    gcTime: 0,
    queryFn: async ({ signal }) => {
      const { data } = await apiClient.post<Results>(importedNotesUrl, {
        ...criteria(state), selected: row.id, expected_pin: pin,
      }, { signal, timeout: 90000 });
      const selected = data.items?.[0];
      if (data.branch_id !== branch || data.source_manifest_sha256 !== pin || data.items.length !== 1
        || selected.id !== row.id || selected.customer_id !== row.customer_id || !nonempty(selected.content)) {
        throw new Error("Unexpected imported customer note");
      }
      return selected.content!;
    },
  });
  if (note.isFetching) return <Spinner label="Opening imported note" />;
  if (note.isError || !note.data) return <Alert variant="warning" title="Imported note unavailable"
    action={<Button onClick={() => void note.refetch()}>Retry imported note</Button>}>
    Run the search again if the source changed.
  </Alert>;
  return <div className="rounded border border-stroke p-3">
    <p className="text-xs text-content-muted">Read-only Housecall Pro note · Customer {row.id}</p>
    <p className="whitespace-pre-wrap break-words">{note.data}</p>
  </div>;
}

function ImportedEstimate({ row, state, pin, branch, scope }: {
  row: Match; state: ServiceSearchState; pin: string; branch: string; scope: string;
}) {
  const detail = useQuery({
    queryKey: ["imported-estimate", scope, pin, row.customer_id, row.id, row.earlier_cutoff, state],
    retry: false,
    gcTime: 0,
    queryFn: async ({ signal }) => {
      const { data } = await apiClient.post<Results>(importedEstimatesUrl, {
        ...criteria(state), selected: row.id, selected_customer: row.customer_id, expected_pin: pin,
        ...(row.earlier_cutoff && { expected_cutoff: row.earlier_cutoff }),
      }, { signal, timeout: 90000 });
      const selected = data.items?.[0];
      if (data.branch_id !== branch || data.source_manifest_sha256 !== pin || data.items?.length !== 1
        || selected?.id !== row.id || selected.customer_id !== row.customer_id
        || selected.estimate_number !== row.estimate_number || selected.source_location_id !== row.source_location_id
        || selected.earlier_cutoff !== row.earlier_cutoff || selected.service_address !== row.service_address
        || !validEstimateOptions(selected.options)) {
        throw new Error("Unexpected imported estimate");
      }
      return selected.options;
    },
  });
  if (detail.isFetching) return <Spinner label="Opening imported estimate" />;
  if (detail.isError || !detail.data) return <Alert variant="warning" title="Imported estimate unavailable"
    action={<Button onClick={() => void detail.refetch()}>Retry imported estimate</Button>}>
    Run the search again if the source changed.
  </Alert>;
  return <section aria-label="Imported estimate details" className="space-y-2 rounded border border-stroke p-3">
    <p className="text-sm">Read-only Housecall Pro estimate · {row.id} · Customer {row.customer_id}</p>
    {row.source_location_id && <p>Source location · {row.source_location_id}</p>}
    <EstimateOptions options={detail.data} />
  </section>;
}

function criteria({ term, page, customer, location, source, siteId, missingSite }: ServiceSearchState) {
  return { term, page, ...(siteId && { location_id: siteId }), ...(missingSite && { missing_location_id: true }),
    ...(source === "earlierEstimates" && { earlier_only: true }), ...(customer && { customer_query: customer }), ...(location && { location_query: location }) };
}

async function search(state: ServiceSearchState, branch: string | undefined, signal: AbortSignal, scheduling: boolean) {
  const { source } = state;
  const estimateSearch = source === "estimates" || source === "earlierEstimates";
  const body = criteria(state);
  let results: Results;
  let withheld = 0;
  if (source === "appointments") {
    const data = await searchAppointments({ ...body, branch_id: branch }, signal);
    withheld = data.withheld;
    results = { items: data.items.map(visit => ({ ...visit, visit })), has_more: data.has_more };
  } else if (source === "jobs") {
    results = (await apiClient.post<Results>("/api/v1/customers/jobs/search", { ...body, branch_id: branch }, { signal })).data;
    if (results.branch_id !== branch) throw new Error("Unexpected job branch");
  } else {
    const url = estimateSearch ? importedEstimatesUrl : source === "archiveNotes" ? importedNotesUrl : source === "notes" ? "/api/v1/customers/notes/search" : "/api/v1/migration/source-history/service/search";
    results = (await apiClient.post<Results>(url, body, { signal, timeout: 90000 })).data;
    if (source !== "notes" && (results.branch_id !== branch || typeof results.source_manifest_sha256 !== "string"
      || !/^[a-f0-9]{64}$/.test(results.source_manifest_sha256))) {
      throw new Error("Unexpected source");
    }
  }
  const validId = estimateSearch || source === "imported" || source === "archiveNotes" ? nonempty : nativeId;
  if (!Array.isArray(results.items) || results.items.length > 20 || typeof results.has_more !== "boolean"
  ) throw new Error("Unexpected service results");
  const checked = searchRows(results.items, row => !(
      !validId(row.id) || !validId(row.customer_id) || !nonempty(row.display_name)
      || (source === "jobs" && (!nativeId(row.site) || !nonempty(row.job_number) || typeof row.address !== "string"))
      || (state.siteId && row.source_location_id !== state.siteId)
      || (state.missingSite && row.source_location_id !== null)
      || (source === "imported" && row.source_location_id != null && !nonempty(row.source_location_id))
      || (state.location && (source === "notes" && row.kind !== "location"
        || !nonempty(source === "imported" || estimateSearch ? row.service_address : row.address)))
      || (estimateSearch && (row.options !== undefined
        || (source === "earlierEstimates" && !row.earlier_cutoff)
        || (row.earlier_cutoff !== undefined && (!nonempty(row.earlier_cutoff) || !Number.isFinite(Date.parse(row.earlier_cutoff))))
        || [row.status, row.created_at, row.source_location_id, row.service_address, row.estimate_number]
          .some(value => value != null && !nonempty(value))))
      || (source === "archiveNotes" && (row.customer_id !== row.id || row.content !== undefined))
      || (source === "notes" && ((row.kind !== undefined && (typeof row.kind !== "string" || !Object.hasOwn(noteLabels, row.kind)))
        || (row.kind === "location" && row.address != null && typeof row.address !== "string")
        || !nonempty(row.customer_number) || typeof row.created_at !== "string" || !Number.isFinite(Date.parse(row.created_at))))
      || (row.earlier_visit_id !== undefined && (source !== "imported" || !scheduling
        || !nonempty(row.earlier_visit_id) || !row.earlier_cutoff))
      || (source === "imported" && row.earlier_cutoff !== undefined
        && (!nonempty(row.earlier_cutoff) || !Number.isFinite(Date.parse(row.earlier_cutoff))))
      || (source === "imported" && row.job_number != null && !nonempty(row.job_number))),
    row => source === "notes" ? JSON.stringify([row.kind ?? "note", row.id]) : row.id);
  return { ...results, items: checked.items, withheld: checked.withheld + withheld };
}

export function CustomerServiceSearch({ state, change, scope, rosterKey, focusSearch }: Props) {
  const sourceSelect = useRef<HTMLSelectElement>(null);
  useEffect(() => {
    if (focusSearch) sourceSelect.current?.focus();
  }, [focusSearch]);
  const { activeCompany } = useAuth();
  const branch = activeCompany?.default_branch_id ?? activeCompany?.branches?.[0]?.id;
  const customers = useHasPermission("COMPANY_CUSTOMER_READ");
  const jobs = useHasPermission("COMPANY_JOB_READ");
  const scheduling = useHasPermission("COMPANY_SCHEDULING_READ");
  const estimates = useHasPermission("COMPANY_ESTIMATE_READ");
  const invoices = useHasPermission("COMPANY_INVOICE_READ");
  const payments = useHasPermission("COMPANY_PAYMENT_READ");
  const history = estimates && invoices && payments;
  const [draft, setDraft] = useState(state?.term ?? "");
  const [siteInput, setSiteInput] = useState(state?.siteId ?? "");
  const [missingInput, setMissingInput] = useState(state?.missingSite ?? false);
  const [locationInput, setLocationInput] = useState(state?.location ?? "");
  const [customerInput, setCustomerInput] = useState(state?.customer ?? "");
  const [selected, setSelected] = useState("");
  const source = state?.source ?? "notes";
  const estimateSearch = source === "estimates" || source === "earlierEstimates";
  const readable = { notes: true, archiveNotes: history, estimates, earlierEstimates: estimates, jobs, imported: jobs, appointments: scheduling };
  const allowed = customers && readable[source] && (source === "notes" || Boolean(branch));
  const location = source === "archiveNotes" ? "" : locationInput.trim();
  const customer = customerInput.trim();
  const term = draft.trim();
  const importedSite = source === "imported" || estimateSearch;
  const missingSite = importedSite && missingInput;
  const siteId = importedSite && !missingSite ? siteInput.trim() : "";
  const searchable = allowed && Boolean(customer || term || location || siteId || missingSite)
    && [customer, term, location].every(value => !value || !!value.replaceAll(",", "").trim());
  const submitted = Boolean(state?.term || state?.customer || state?.location || state?.siteId || state?.missingSite);
  const results = useQuery({
    queryKey: source === "appointments"
      ? [...appointmentKeys.lists(), "customer-service-search", scope, state]
      : ["customer-service-search", scope, state, scheduling],
    enabled: allowed && submitted,
    queryFn: ({ signal }) => search(state!, branch, signal, scheduling),
    retry: false,
    gcTime: 0,
  });
  if (!customers) return null;
  const reset = (next: ServiceSearchState | null) => {
    setSelected("");
    setDraft(next?.term ?? "");
    setCustomerInput(next?.customer ?? "");
    setSiteInput(next?.siteId ?? "");
    setMissingInput(next?.missingSite ?? false);
    setLocationInput(next?.location ?? "");
    change(next);
  };
  const kinds = [jobs && "job", scheduling && branch && "appointment", estimates && branch && "estimate"].filter(Boolean);
  const searchKinds = kinds.length ? kinds.join(", ") + " or note" : "note";
  return <Card className="space-y-3 p-ui-4">
    <Button variant="outline" aria-expanded={Boolean(state)}
      onClick={() => reset(state ? null : { source: jobs && branch ? "jobs" : scheduling && branch ? "appointments" : "notes", term: "", customer: "", location: "", page: 1 })}>
      {state ? "Close service search" : "Find a customer by " + searchKinds}
    </Button>
    {state && <>
      <form className="flex flex-wrap items-center gap-2" onSubmit={event => {
        event.preventDefault();
        if (searchable) {
          if (state.page === 1 && state.term === term && state.customer === customer && state.location === location
            && (state.siteId ?? "") === siteId && Boolean(state.missingSite) === missingSite) void results.refetch();
          reset({ source, term, customer, location, siteId, missingSite, page: 1 });
        }
      }}>
        <select ref={sourceSelect} aria-label="Search records" value={source} className="rounded border border-stroke bg-surface p-2"
          onChange={event => {
            setSelected("");
            setSiteInput("");
            setMissingInput(false);
            change({ source: event.target.value as Source, term: "", customer: "", location: "", page: 1 });
          }}>
          {Object.entries(sources).map(([value, label]) => readable[value as Source]
            && <option key={value} value={value}>{label}</option>)}
        </select>
        <Input type="search" aria-label="Service customer" value={customerInput} maxLength={300}
          placeholder="Customer name, phone, email or ID" onChange={event => setCustomerInput(event.target.value)} />
        {source !== "archiveNotes" && <Input type="search" aria-label="Service record location" value={locationInput}
          maxLength={300} placeholder={estimateSearch ? "Original estimate address" : source === "imported" ? "Original job address" : "Service address, nickname or location ID"}
          onChange={event => setLocationInput(event.target.value)} />}
        {importedSite && <>
          <Input type="search" aria-label="Exact HCP location ID" placeholder="Exact HCP location ID"
            value={siteInput} maxLength={300} disabled={missingInput} onChange={event => setSiteInput(event.target.value)} />
          <label><input type="checkbox" checked={missingInput} onChange={event => setMissingInput(event.target.checked)} /> No HCP location ID</label>
        </>}
        <Input type="search" aria-label={estimateSearch ? "Estimate search" : source === "appointments" ? "Appointment search" : "Job or note text"} value={draft} maxLength={200}
          placeholder={estimateSearch ? "Estimate number, option, note, date or ID" : source === "appointments" ? "Appointment number, customer or address" : source === "notes" || source === "archiveNotes" ? "Text in a customer note" : source === "jobs" ? "Job, appointment, problem or description" : scheduling ? "Job, appointment ID, address, date, note, tag or technician" : "Job, address, date, note or tag"}
          onChange={event => setDraft(event.target.value)} />
        <Button type="submit" disabled={!searchable}>Find records</Button>
      </form>
      {estimateSearch && <p className="text-xs text-content-muted">{source === "earlierEstimates"
        ? "Search changed versions from the earlier import. Estimates that changed customers are withheld."
        : "Search current and earlier versions. Choose Earlier estimate versions to limit results to the earlier import."}</p>}
      {source === "notes" && location && <p className="text-xs text-content-muted">An address limits results to property notes.</p>}
      {source === "archiveNotes" && <p className="text-xs text-content-muted">Imported customer notes apply to the whole customer. Search imported jobs for notes at a specific address.</p>}
      {!allowed ? <p>Select a branch to search these records.</p> : submitted && <>
        <p className="break-words text-sm">{sources[source]}{state.customer && ` for “${state.customer}”`}{state.location && ` at “${state.location}”`}{state.siteId && ` · HCP location ${state.siteId}`}{state.missingSite && " · No HCP location ID"}{state.term && ` matching “${state.term}”`} · Page {state.page}</p>
        {results.isFetching ? <Spinner label="Finding service records" />
          : results.isError || !results.data ? <Alert variant="warning" title="Service search unavailable"
            action={<Button onClick={() => void results.refetch()}>Retry service search</Button>}>Other searches remain available.</Alert>
          : <>
            <SearchWarning count={results.data.withheld} label="Service search" empty={!results.data.items.length}
              retry={() => void results.refetch()} />
            {!results.data.withheld && !results.data.items.length && <p>No matching records on this page.</p>}
            <ul>{results.data.items.map(row => {
              const site = source === "jobs" ? customerLocationPath(row.customer_id, row.site!) : "";
              return <li key={JSON.stringify([row.kind, row.id])} className="space-y-2 break-words border-t border-stroke py-3">
                {source === "appointments" && row.visit ? <AppointmentMatch directory visit={row.visit} roster={{ rosterKey }} />
                  : source === "notes" ? <Link className="underline" state={{ rosterKey }} to={notePath(row)}>
                  {row.display_name} · {row.customer_number} · {noteLabels[row.kind ?? "note"]}{row.kind === "location" && row.address && ` · ${row.address}`} · {new Date(row.created_at!).toLocaleString()}
                </Link> : source === "archiveNotes" ? <>
                  <div className="flex flex-wrap items-center gap-3">
                    <Button variant="outline" aria-expanded={selected === row.id}
                      onClick={() => setSelected(selected === row.id ? "" : row.id)}>
                      {row.display_name} · Imported note · {row.id}
                    </Button>
                    <NativeCustomerLink match={row} rosterKey={rosterKey} />
                  </div>
                  {selected === row.id && <ImportedNote row={row} state={state} pin={results.data.source_manifest_sha256!}
                    branch={branch!} scope={scope} />}
                </> : estimateSearch ? <>
                  <div className="flex flex-wrap items-center gap-3">
                    <Button variant="outline" aria-expanded={selected === row.id}
                      onClick={() => setSelected(selected === row.id ? "" : row.id)}>
                      {row.display_name} · Imported estimate {row.estimate_number || row.id}
                    </Button>
                    <NativeCustomerLink match={row} rosterKey={rosterKey} />
                  </div>
                  {row.source_location_id !== undefined && <JobLocationIdentity id={row.source_location_id} />}
                  {row.earlier_cutoff && <p className="text-sm text-status-warning">
                    Earlier estimate version · Source cutoff {row.earlier_cutoff}
                  </p>}
                  <p className="text-sm text-content-muted">{[row.service_address, row.status,
                    row.created_at?.slice(0, 10)].filter(Boolean).join(" · ")}</p>
                  {selected === row.id && <ImportedEstimate row={row} state={state} pin={results.data.source_manifest_sha256!}
                    branch={branch!} scope={scope} />}
                </> : source === "jobs" ? <>
                  <div className="flex flex-wrap gap-3">
                    <Link className="underline" state={{ rosterKey }} to={site}>{row.display_name} · {row.address}</Link>
                    <Link className="underline" state={{ rosterKey }} to={jobDetailPath(row.id) + "?returnTo=" + encodeURIComponent(site)}>{row.job_number}</Link>
                    <Button type="button" variant="outline" aria-expanded={selected === row.id}
                      onClick={() => setSelected(selected === row.id ? "" : row.id)}>
                      {selected === row.id ? "Hide" : "View"} imported history for {row.job_number}
                    </Button>
                  </div>
                  {selected === row.id && <ImportedServiceHistory customerId={row.customer_id}
                    savedJob={{ id: row.id, number: row.job_number!, site: row.site! }} />}
                </> : <>
                  <div className="flex flex-wrap items-center gap-3">
                    <Button variant="outline" aria-expanded={selected === row.id} onClick={() => setSelected(selected === row.id ? "" : row.id)}>
                      {row.display_name} · Imported job {row.job_number || row.id}
                    </Button>
                    <NativeCustomerLink match={row} rosterKey={rosterKey} />
                  </div>
                  {row.source_location_id !== undefined && <JobLocationIdentity id={row.source_location_id} />}
                  {row.earlier_cutoff && <p className="text-sm text-status-warning">{row.earlier_visit_id ? "Matched earlier appointment " + row.earlier_visit_id : "Matched earlier job version"} · {row.earlier_cutoff}</p>}
                  <p className="text-sm text-content-muted">{[
                    typeof row.service_address === "string" && row.service_address,
                    scheduling && typeof row.scheduled_date === "string" && `Scheduled ${row.scheduled_date}`,
                    typeof row.completed_date === "string" && `Completed ${row.completed_date}`,
                  ].filter(Boolean).join(" · ")}</p>
                  {!!historicalLabels(row.matching_tags).length && <p>Job tags · {historicalLabels(row.matching_tags).join(", ")}</p>}
                  {scheduling && !!historicalLabels(row.matching_technicians).length && <p>Technicians · {historicalLabels(row.matching_technicians).join(", ")}</p>}
                  {selected === row.id && <ImportedServiceHistory sourceId={row.customer_id} jobId={row.id}
                    jobSite={state.missingSite || state.siteId || state.location ? row.source_location_id : undefined}
                    earlierCutoff={row.earlier_cutoff} earlierVisitId={row.earlier_visit_id} manifest={results.data.source_manifest_sha256!} />}
                </>}
              </li>;
            })}</ul>
            <div className="flex gap-2">
              {state.page > 1 && <Button onClick={() => reset({ ...state, page: state.page - 1 })}>Previous records</Button>}
              {results.data.has_more && <Button onClick={() => reset({ ...state, page: state.page + 1 })}>More records</Button>}
            </div>
          </>}
      </>}
    </>}
  </Card>;
}
