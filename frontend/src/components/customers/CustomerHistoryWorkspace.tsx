import { useCustomerRosterState } from "../../hooks/useCustomerRosterState";
import { hasRecoveredMedia, pendingMediaUrl } from "./recoveredMedia";
import { Link, useLocation } from "react-router";

import { serviceLocationLabel, type CustomerProperty } from "../../types/customers";
import type { EstimateSummary } from "../../types/estimates";
import type { InvoiceWorkspaceItem, CustomerEvidenceClassification } from "../../types/invoices";
import type { JobListItem } from "../../types/jobs";
import type { PaymentReceipt } from "../../types/payments";
import type { AppointmentDetail } from "../../types/scheduling";
import type { CustomerTimelineEntry } from "../../types/customers";
import type { HcpCustomerSourceHistory } from "../../types/hcpSourceHistory";
import { Badge } from "../../ui";
import { buildCustomerHistoryItems, historyTime } from "./customerHistory";

type CompletenessState = "COMPLETE" | "PARTIAL" | "SOURCE_BACKED" | "NOT_ADMITTED" | "UNAVAILABLE";

interface CustomerHistoryWorkspaceProps {
  readonly customerId: string;
  readonly partialLocations?: boolean;
  readonly locations: readonly CustomerProperty[];
  readonly canReadJobs: boolean;
  readonly partialJobs?: boolean;
  readonly currentJobs: readonly JobListItem[];
  readonly historicalJobs: readonly JobListItem[];
  readonly appointments: readonly AppointmentDetail[];
  readonly estimates: readonly EstimateSummary[];
  readonly invoices: readonly InvoiceWorkspaceItem[];
  readonly payments: readonly PaymentReceipt[];
  readonly evidence: readonly CustomerEvidenceClassification[];
  readonly serviceView?: boolean;
  readonly sourceHistory?: HcpCustomerSourceHistory;
  readonly appointmentWindow?: string;
  readonly loadingDomains?: readonly string[];
  readonly unavailableDomains: readonly string[];
  readonly timelineFilter?: string;
  readonly onTimelineFilter?: (filter: string) => void;
  readonly timelineEntries?: readonly CustomerTimelineEntry[];
  readonly timelinePage?: number;
  readonly timelineTotalCount?: number;
  readonly timelineTotalPages?: number;
  readonly timelineLoading?: boolean;
  readonly timelineUnavailable?: boolean;
  readonly timelineFetching?: boolean;
  readonly onRetryTimeline?: () => void;
  readonly onPreviousTimelinePage?: () => void;
  readonly onNextTimelinePage?: () => void;
}

const terminalJobs = new Set(["completed", "cancelled"]);

function completeness(
  label: string,
  state: CompletenessState,
  explanation: string,
) {
  const variant = state === "COMPLETE" ? "success" : state === "UNAVAILABLE" ? "danger" : state === "SOURCE_BACKED" ? "information" : "warning";
  return <div className="rounded-lg border border-stroke p-3" key={label}><div className="flex flex-wrap items-center justify-between gap-2"><span className="font-medium">{label}</span><Badge variant={variant}>{state.replaceAll("_", " ")}</Badge></div><p className="mt-1 text-xs text-content-muted">{explanation}</p></div>;
}

function displayTime(value: string) {
  const time = historyTime(value);
  return Number.isFinite(time) ? new Date(time).toLocaleString() : "Date unavailable";
}

export function CustomerHistoryWorkspace(props: CustomerHistoryWorkspaceProps) {
  const rosterState = useCustomerRosterState();
  const route = useLocation();
  const timelinePages = props.timelineTotalPages ?? 0;
  const source = props.sourceHistory;
  const references = source?.jobs
    .filter(job => job?.source_customer_id && job.source_customer_id === source.source_customer_id)
    .flatMap(job => job.attachments ?? []) ?? [];
  const available = references.filter(file => file && (hasRecoveredMedia(file) || pendingMediaUrl(file))).length;
  const allJobs = [...props.currentJobs, ...props.historicalJobs];
  const activityFilter = props.timelineFilter ?? "";
  const selected = /^(contact|customer_file|customer_note):(.+)$/.exec(activityFilter);
  const history = buildCustomerHistoryItems(props).filter(item => !activityFilter || item.kind === "activity");
  const ownedSites = props.locations.filter(item => item.customer_id === props.customerId);
  const latestJob = [...allJobs].sort((left, right) => historyTime(right.updated_at) - historyTime(left.updated_at))[0];
  const sourceEvidence = props.evidence.filter((item) => item.source_system !== "acp_native");
  const unavailable = new Set(props.unavailableDomains);
  const loading = new Set(props.loadingDomains);
  const visibleCount = (label: string, count: number) =>
    unavailable.has(label) ? "Unavailable" : loading.has(label) ? "Loading…" : count;
  const domainState = (domain: string): CompletenessState => unavailable.has(domain) ? "UNAVAILABLE" : "PARTIAL";
  const invoiceState: CompletenessState = sourceEvidence.some((item) => ["STALE", "CONFLICTING", "PARTIAL"].includes(item.classification))
    ? "PARTIAL"
    : domainState("Invoices");

  return <div className="mt-5 space-y-4">
    <section aria-label="Customer history overview" className="rounded-xl border border-stroke p-4">
      <h4 className="font-semibold">Customer history overview</h4>
      <p className="mt-1 text-xs text-content-muted">Counts reflect the pages shown below. Use the page and date controls to review more history.</p>
      <dl className="mt-3 grid grid-cols-2 gap-3 text-sm sm:grid-cols-4 lg:grid-cols-7">
        <div><dt className="text-content-muted">Locations</dt><dd className="text-lg font-semibold">{props.partialLocations ? `${ownedSites.length} shown · partial` : ownedSites.length}</dd></div>
        <div><dt className="text-content-muted">Jobs</dt><dd className="text-lg font-semibold">{props.partialJobs ? `${allJobs.length} shown · partial` : visibleCount("Jobs", allJobs.length)}</dd></div>
        <div><dt className="text-content-muted">Appointments</dt><dd className="text-lg font-semibold">{visibleCount("Appointments", props.appointments.length)}</dd></div>
        <div><dt className="text-content-muted">Estimates</dt><dd className="text-lg font-semibold">{visibleCount("Estimates", props.estimates.length)}</dd></div>
        <div><dt className="text-content-muted">Invoices</dt><dd className="text-lg font-semibold">{visibleCount("Invoices", props.invoices.length)}</dd></div>
        <div><dt className="text-content-muted">Payments</dt><dd className="text-lg font-semibold">{visibleCount("Payments", props.payments.length)}</dd></div>
      </dl>
      <p className="mt-3 text-sm text-content-muted">{latestJob ? <>Most recent job on these pages · <Link className="font-medium text-action-primary" state={rosterState} to={`/jobs/${latestJob.id}?returnTo=${encodeURIComponent(`/customers/${props.customerId}`)}`}>{latestJob.job_number}</Link> · {displayTime(latestJob.updated_at)}</> : "No job is displayed on these pages."}</p>
    </section>

    <section aria-label="History completeness" className="rounded-xl border border-stroke p-4">
      <h4 className="font-semibold">History completeness</h4>
      <p className="mt-1 text-xs text-content-muted">This view brings older imported history and newer TwelveHats activity together. Record details remain available for review.</p>
      <div className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        {completeness("Customer", "COMPLETE", "The Customer record is available.")}
        {completeness("Locations", domainState("Locations"), props.partialLocations ? "Some service locations are unavailable pending review." : unavailable.has("Locations") ? "Location evidence could not be loaded." : "Customer locations are available in the unified record.")}
        {completeness("Jobs", domainState("Jobs"), props.partialJobs ? "Only some job records loaded. Retry the missing history below." : unavailable.has("Jobs") ? "Job evidence could not be loaded." : "Migrated and TwelveHats Jobs are shown together.")}
        {completeness("Appointments", domainState("Appointments"), unavailable.has("Appointments") ? "Appointment history could not be loaded." : props.appointmentWindow ? `Selected dates · ${props.appointmentWindow}. Unscheduled visits are included.` : "Appointments for the selected dates.")}
        {completeness("Estimates", domainState("Estimates"), unavailable.has("Estimates") ? "Estimate evidence could not be loaded." : "Customer-linked Estimates are shown in the same workflow.")}
        {completeness("Invoices", invoiceState, "Use invoice paging to review earlier invoices.")}
        {completeness("Payments", domainState("Payments"), unavailable.has("Payments") ? "Payment history could not be loaded." : "Use payment paging to review earlier receipts.")}
        {props.serviceView ? <div className="rounded-lg border border-stroke p-3">
          <span className="font-medium">Imported photos &amp; attachments</span>
          <p className="mt-1 text-xs text-content-muted">Open imported service history below to check each job’s files.</p>
        </div> : completeness(
          "Imported photos & attachments",
          !available ? "UNAVAILABLE" : available < references.length ? "PARTIAL" : "SOURCE_BACKED",
          references.length
            ? `${available} of ${references.length} imported files can be checked. Files are verified when opened.`
            : "Imported photos and attachments are unavailable for this selection.",
        )}
      </div>
      {sourceEvidence.some((item) => item.classification === "UNAVAILABLE") && <p className="mt-3 text-sm text-content-muted">Some history could not be loaded. A missing item does not mean there was no activity.</p>}
    </section>

    <section aria-label="Service Location history" className="rounded-xl border border-stroke p-4">
      <h4 className="font-semibold">Service Location history</h4>
      <p className="mt-1 text-sm text-content-muted">Counts cover the pages and dates shown. Open a location to browse its jobs, appointments and estimates by page.</p>
      <div className="mt-3 grid gap-3 lg:grid-cols-2">
        {ownedSites.map((location) => {
          const locationJobs = allJobs.filter((item) => item.service_location_id === location.id);
          const open = locationJobs.filter((item) => !terminalJobs.has(item.status));
          const historical = locationJobs.filter((item) => terminalJobs.has(item.status));
          const locationAppointments = props.appointments.filter((item) => item.service_location_id === location.id);
          const latest = [...locationJobs].sort((left, right) => historyTime(right.updated_at) - historyTime(left.updated_at))[0];
          return <article className="rounded-lg bg-surface-subtle p-4" key={location.id}>
            <h5 className="font-medium">{location.address_line_1}</h5>
            <p className="text-sm text-content-muted">{location.address_line_2 ? `${location.address_line_2}, ` : ""}{location.city}, {location.state} {location.postal_code}</p>
            <p className="mt-2 text-sm">{props.partialJobs ? `${locationJobs.length} jobs shown · partial` : unavailable.has("Jobs") ? "Jobs unavailable" : loading.has("Jobs") ? "Loading jobs…" : `${open.length} open · ${historical.length} closed`} · {unavailable.has("Appointments") ? "Appointments unavailable" : loading.has("Appointments") ? "Loading appointments…" : `${locationAppointments.length} Appointments`}</p>
            <p className="mt-1 text-xs text-content-muted">{latest ? `Most recent job shown ${displayTime(latest.updated_at)}.` : "No jobs shown on these pages."}</p>
            <Link className="mr-4 mt-3 inline-flex min-h-11 items-center text-sm font-medium text-action-primary"
              state={route.state} to={{ search: route.search, hash: `#service-location-${location.id}` }}>Open location</Link>
            {props.canReadJobs && <Link className="mt-3 inline-flex min-h-11 items-center text-sm font-medium text-action-primary" state={rosterState} to={`/jobs?customerId=${encodeURIComponent(props.customerId)}&locationId=${encodeURIComponent(location.id)}`}>View Location Jobs</Link>}
          </article>;
        })}
        {ownedSites.length === 0 && !props.partialLocations && <p className="text-sm text-content-muted">No Service Locations are available in this customer record.</p>}
      </div>
    </section>

    <section aria-label="Activity timeline" className="rounded-xl border border-stroke p-4">
      <h4 className="font-semibold">Activity timeline</h4>
      {props.onTimelineFilter && <label className="my-2 block text-sm font-medium">
        Activity type
        <select data-customer-activity aria-label="Activity type" value={activityFilter} onChange={event => props.onTimelineFilter?.(event.target.value)}
          className="mt-1 block min-h-11 w-full max-w-full rounded border border-stroke bg-surface p-2">
          <option value="">All activity</option>
          <option value="customer">Customer record changes</option>
          <option value="contact">Contact changes</option>
          <option value="customer_file">Photos and documents</option>
          <option value="customer_note">Internal notes</option>
          <option value="service_location">All service location changes</option>
          {selected && <option value={activityFilter}>
            Selected {selected[1] === "contact" ? "contact" : selected[1] === "customer_file" ? "file" : "note"} · {selected[2].slice(0, 8)}
          </option>}
          {ownedSites.map(site => <option key={site.id} value={"site:" + site.id}>
            {serviceLocationLabel(site)}{site.active === false || site.archived_at ? " (inactive)" : ""}
          </option>)}
        </select>
      </label>}
      {activityFilter ? <p role="status" className="text-sm text-content-muted">
        {props.timelineUnavailable ? "Filtered activity unavailable." : props.timelineLoading ? "Finding activity…" :
          `${props.timelineTotalCount ?? history.length} matching customer events. Select All activity to include related work.`}
      </p> : <p className="mt-1 text-xs text-content-muted">Showing the selected pages of related work and customer activity, newest first. Activity paging changes customer events only.</p>}
      {(activityFilter === "customer_file" || selected?.[1] === "customer_file") && <p className="text-sm text-content-muted">
        File activity starts when tracking was enabled. Check Photos &amp; attachments for earlier files.
      </p>}
      <ol className="mt-3 space-y-2">
        {history.map((item) => <li className="rounded-lg bg-surface-subtle p-3 text-sm" id={item.kind === "activity" ? item.href.slice(1) : undefined} key={item.id}><div className="flex flex-wrap items-start justify-between gap-2">{item.target
          ? <Link className="font-medium text-action-primary underline" state={route.state}
              to={{ search: route.search, hash: item.target }}>{item.title}</Link>
          : item.kind === "activity" ? <span className="font-medium text-content">{item.title}</span>
          : <Link className="font-medium text-action-primary" state={rosterState} to={item.href}>{item.title}</Link>}{Number.isFinite(historyTime(item.occurredAt))
          ? <time className="text-xs text-content-muted" dateTime={item.occurredAt}>{new Date(item.occurredAt).toLocaleString()}</time>
          : <span className="text-xs text-content-muted">Date unavailable</span>}</div><p className="mt-1 text-content-muted">{item.detail}</p></li>)}
        {history.length === 0 && !activityFilter && !props.timelineLoading && !loading.size && !props.timelineUnavailable && (
          <li className="text-sm text-content-muted">
            {unavailable.size ? "Some activity could not be loaded." : "No activity on the selected pages."}
          </li>
        )}
      </ol>
      {props.timelineUnavailable && (
        <div className="mt-3 space-y-2">
          <p role="status">Customer events are unavailable. Related work is shown separately.</p>
          {props.onRetryTimeline && (
            <button type="button" className="min-h-11 rounded-lg border border-stroke-strong px-3"
              disabled={props.timelineFetching} onClick={props.onRetryTimeline}>Retry customer activity</button>
          )}
          {timelinePages <= 1 && (props.timelinePage ?? 1) > 1 && (
            <button type="button" className="min-h-11 rounded-lg border border-stroke-strong px-3"
              disabled={props.timelineFetching} onClick={props.onPreviousTimelinePage}>Previous activity</button>
          )}
        </div>
      )}
      {props.timelineLoading && <p className="mt-3 text-sm text-content-muted">Loading customer activity…</p>}
      {timelinePages > 1 && <div className="mt-4 flex flex-col gap-3 border-t border-stroke pt-4 text-sm sm:flex-row sm:items-center sm:justify-between"><span className="text-content-muted">Activity page {props.timelinePage ?? 1} of {timelinePages}</span><div className="grid grid-cols-2 gap-2"><button type="button" className="min-h-11 rounded-lg border border-stroke-strong px-3 font-medium" disabled={(props.timelinePage ?? 1) <= 1 || props.timelineFetching} onClick={props.onPreviousTimelinePage}>Previous activity</button><button type="button" className="min-h-11 rounded-lg border border-stroke-strong px-3 font-medium" disabled={(props.timelinePage ?? 1) >= timelinePages || props.timelineFetching} onClick={props.onNextTimelinePage}>Next activity</button></div></div>}
    </section>
  </div>;
}
