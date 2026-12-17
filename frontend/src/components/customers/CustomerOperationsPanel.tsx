import { ImportedEstimateHistory } from "./ImportedEstimateHistory";
import { AppointmentHistory } from "./AppointmentHistory";
import { ImportedServiceHistory } from "./ImportedServiceHistory";
import { useCustomerRosterState } from "../../hooks/useCustomerRosterState";
import { useState } from "react";
import { Link } from "react-router";

import { useHasPermission } from "../../auth";
import { useEstimates } from "../../hooks/useEstimates";
import { useCustomerBalance, useInvoiceWorkspace } from "../../hooks/useInvoices";
import { useJobs } from "../../hooks/useJobs";
import { usePayments } from "../../hooks/usePayments";
import { useHcpCustomerSourceHistory } from "../../hooks/useHcpSourceHistory";
import { useAppointments } from "../../hooks/useScheduling";
import { humanizeCommercialState } from "../../presentation/commercialLabels";
import type { CustomerProperty } from "../../types/customers";
import type { CustomerTimelineEntry } from "../../types/customers";
import type { JobListItem } from "../../types/jobs";
import { Alert, Badge, Button, Card, Spinner } from "../../ui";
import { CustomerPaymentActivity } from "./CustomerPaymentActivity";
import { CustomerHistoryWorkspace } from "./CustomerHistoryWorkspace";
import { HistoryBoundary } from "./HistoryBoundary";
import { HcpHistoryDetails } from "./HcpHistoryDetails";

// Scheduling's overlap endpoint accepts at most 93 days. Anchor queries to
// whole UTC days so rerenders reuse the same cache key.
const appointmentDays = 91;
function shiftDay(day: string, days: number) {
  const value = new Date(day + "T00:00:00Z");
  value.setUTCDate(value.getUTCDate() + days);
  return value.toISOString().slice(0, 10);
}

const firstPages = { current: 1, historical: 1, estimates: 1, invoices: 1, payments: 1 };
const receiptPageSize = 100;

function PageControls({ label, page, more, change }: {
  label: string;
  page: number;
  more: boolean;
  change: (page: number) => void;
}) {
  if (page === 1 && !more) return null;
  return (
    <nav aria-label={label + " pages"} className="mt-2 flex flex-wrap items-center gap-3 text-sm">
      <button type="button" className="min-h-11 disabled:opacity-50" disabled={page === 1} onClick={() => change(page - 1)}>Previous {label}</button>
      <span>Page {page}</span>
      <button type="button" className="min-h-11 disabled:opacity-50" disabled={!more} onClick={() => change(page + 1)}>More {label}</button>
    </nav>
  );
}

const terminalJobStates = new Set(["completed", "cancelled"]);
const evidenceLabel = { CURRENT_AUTHORITATIVE: "Current ACP evidence", HISTORICAL_SOURCE_EVIDENCE: "Historical source evidence", STALE: "Source evidence is stale", CONFLICTING: "Evidence conflicts", PARTIAL: "Evidence is partial", UNAVAILABLE: "Evidence unavailable" } as const;

function JobList({ jobs, empty, customerId }: { readonly jobs: readonly JobListItem[]; readonly empty: string; readonly customerId: string }) {
  const rosterState = useCustomerRosterState();
  if (jobs.length === 0) return !empty ? null : <p className="text-sm text-content-muted">{empty}</p>;
  const returnTo = encodeURIComponent(`/customers/${customerId}`);
  return jobs.map((job) => (
    <div key={job.id} className="rounded-lg bg-surface-subtle p-3 text-sm">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <Link state={rosterState} to={`/jobs/${job.id}?returnTo=${returnTo}`} className="font-medium text-action-primary hover:underline">{job.job_number}</Link>
        <Badge variant="neutral">{job.status.replaceAll("_", " ")}</Badge>
      </div>
      <p className="mt-1 break-words text-content-muted">{job.service_location_label}</p>
      {!terminalJobStates.has(job.status) && <Link state={rosterState} to={`/jobs/${job.id}?returnTo=${returnTo}`} className="mt-2 inline-block text-xs text-action-primary">Open Job{job.appointment_count === 0 ? " to schedule" : ""}</Link>}
    </div>
  ));
}

export function CustomerOperationsPanel({
  customerId,
  locations,
  partialLocations,
  timelineFilter, onTimelineFilter,
  timelineEntries = [],
  timelinePage = 1,
  timelineTotalCount,
  timelineTotalPages,
  timelineLoading = false,
  timelineUnavailable = false,
  timelineFetching = false,
  onRetryTimeline,
  onPreviousTimelinePage,
  onNextTimelinePage,
}: {
  customerId: string;
  locations: readonly CustomerProperty[];
  partialLocations?: boolean;
  timelineFilter?: string;
  onTimelineFilter?: (filter: string) => void;
  timelineEntries?: readonly CustomerTimelineEntry[];
  timelinePage?: number;
  timelineTotalCount?: number;
  timelineTotalPages?: number;
  timelineLoading?: boolean;
  timelineUnavailable?: boolean;
  timelineFetching?: boolean;
  onRetryTimeline?: () => void;
  onPreviousTimelinePage?: () => void;
  onNextTimelinePage?: () => void;
}) {
  const rosterState = useCustomerRosterState();
  const canManageJobs = useHasPermission("COMPANY_JOB_MANAGE");
  const canReadJobs = useHasPermission("COMPANY_JOB_READ");
  const canReadScheduling = useHasPermission("COMPANY_SCHEDULING_READ");
  const canReadEstimates = useHasPermission("COMPANY_ESTIMATE_READ");
  const canManageEstimates = useHasPermission("COMPANY_ESTIMATE_MANAGE");
  const canReadInvoices = useHasPermission("COMPANY_INVOICE_READ");
  const canReadPayments = useHasPermission("COMPANY_PAYMENT_READ");
  const asOf = new Date().toISOString().slice(0, 10);
  const [paging, setPaging] = useState({ customerId, pages: firstPages });
  const pages = paging.customerId === customerId ? paging.pages : firstPages;
  const changePage = (section: keyof typeof firstPages) => (page: number) => {
    setPaging({ customerId, pages: { ...pages, [section]: page } });
  };
  const currentJobs = useJobs({ customerId, status: ["draft", "ready", "in_progress", "paused"], page: pages.current, pageSize: 25, sortField: "updated_at", sortDirection: "desc" }, canReadJobs);
  const historicalJobs = useJobs({ customerId, status: ["completed", "cancelled"], page: pages.historical, pageSize: 25, sortField: "updated_at", sortDirection: "desc" }, canReadJobs);
  const [calendar, setCalendar] = useState({ customerId, start: "", page: 1 });
  const start = calendar.customerId === customerId && calendar.start ? calendar.start : shiftDay(asOf, -45);
  const appointmentPage = calendar.customerId === customerId ? calendar.page : 1;
  const openWindow = (day: string, page = 1) => {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(day) || day < "0001-01-01" || day > "9999-10-01") return;
    setCalendar({ customerId, start: day, page });
  };
  const appointments = useAppointments(
    {
      startAt: start + "T00:00:00.000Z",
      endAt: shiftDay(start, appointmentDays) + "T00:00:00.000Z",
      customerId, page: appointmentPage, pageSize: 100, includeUnscheduled: true,
    },
    canReadScheduling,
  );
  const estimates = useEstimates(undefined, customerId, canReadEstimates, 25, (pages.estimates - 1) * 25);
  // These two list APIs have no total. Keep the lookahead row off the current page.
  const invoices = useInvoiceWorkspace({
    asOf, state: "all", customerId, limit: receiptPageSize + 1, offset: (pages.invoices - 1) * receiptPageSize,
  }, canReadInvoices);
  const balance = useCustomerBalance(customerId, asOf, canReadInvoices);
  const payments = usePayments(canReadPayments, customerId, {
    limit: receiptPageSize + 1, offset: (pages.payments - 1) * receiptPageSize,
  });
  const listedInvoices = canReadInvoices ? invoices.data?.slice(0, receiptPageSize) ?? [] : [];
  const listedPayments = canReadPayments ? payments.data?.slice(0, receiptPageSize) ?? [] : [];
  const canReadHistory = canReadEstimates && canReadInvoices && canReadPayments;
  const sourceHistory = useHcpCustomerSourceHistory(customerId, canReadHistory);
  const source = canReadHistory && !sourceHistory.isError ? sourceHistory.data : undefined;
  const visibleHistory = source?.native_customer_id === customerId && source.counts && Array.isArray(source.jobs) ? source : undefined;
  const historyUnavailable = canReadHistory && (sourceHistory.isError || (source != null && !visibleHistory));
  // HCP history is optional source evidence.  It must not gate the native
  // Customer-to-cash workspace when that provider projection is unavailable.
  const queries = [currentJobs, historicalJobs, appointments, estimates, invoices, balance, payments];
  const evidence = canReadInvoices ? balance.data?.evidence_classifications ?? [] : [];
  const nativeEvidence = evidence.find((item) => item.source_system === "acp_native");
  const sourceEvidence = evidence.filter((item) => item.source_system !== "acp_native");
  const nativeAvailable = nativeEvidence && nativeEvidence.classification !== "UNAVAILABLE";
  const currentPage = canReadJobs && !currentJobs.isError ? currentJobs.data : undefined;
  const historyPage = canReadJobs && !historicalJobs.isError ? historicalJobs.data : undefined;
  const appointmentResults = canReadScheduling && !appointments.isError ? appointments.data : undefined;
  const estimateResults = canReadEstimates && !estimates.isError ? estimates.data : undefined;
  const canonicalHistoryCount = (currentPage?.items.length ?? 0)
    + (historyPage?.items.length ?? 0)
    + (appointmentResults?.items.length ?? 0)
    + (estimateResults?.items.length ?? 0)
    + (invoices.data?.length ?? 0)
    + (payments.data?.length ?? 0);
  const historyNeedsReconciliation = !queries.some((query) => query.isLoading)
    && canReadHistory && canonicalHistoryCount === 0
    && (historyUnavailable || (visibleHistory?.counts.estimates ?? 0) + (visibleHistory?.counts.invoices ?? 0) > 0);
  const partialJobs = Boolean((currentPage && historicalJobs.isError) || (historyPage && currentJobs.isError));
  const unavailableDomains = [
    ...(!canReadJobs || (!partialJobs && (currentJobs.isError || historicalJobs.isError)) ? ["Jobs"] : []),
    ...(!canReadScheduling || appointments.isError ? ["Appointments"] : []),
    ...(!canReadEstimates || estimates.isError ? ["Estimates"] : []),
    ...(!canReadInvoices || invoices.isError ? ["Invoices"] : []),
    ...(!canReadPayments || payments.isError ? ["Payments"] : []),
  ];

  return (
    <Card className="p-ui-4 sm:p-ui-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <p className="text-sm text-action-primary">Customer-to-cash</p>
          <h3 className="mt-1 text-xl font-semibold">Operational workspace</h3>
          <p className="mt-2 text-sm text-content-muted">Jobs, appointments, estimates, invoices, payments, and activity are shown together from their canonical records.</p>
        </div>
        <div className="flex flex-wrap gap-2">
          {canManageEstimates && <Link className="inline-flex min-h-11 items-center justify-center rounded-md border border-stroke-strong px-ui-4 text-sm font-semibold text-action-primary hover:bg-surface-subtle" state={rosterState} to={`/estimates?customerId=${encodeURIComponent(customerId)}&returnTo=${encodeURIComponent(`/customers/${customerId}`)}`}>Create Estimate</Link>}
          {canManageJobs && <Link className="inline-flex min-h-11 items-center justify-center rounded-md bg-action-primary px-ui-4 text-sm font-semibold text-content-inverse hover:bg-action-primary-hover" state={rosterState} to={`/jobs?create=1&customerId=${encodeURIComponent(customerId)}`}>Create Job</Link>}
        </div>
      </div>
      {queries.some((query) => query.isLoading) && <div className="mt-4"><Spinner label="Loading related work" /></div>}
      {queries.some((query) => query.isError) && <Alert className="mt-4" variant="warning" title="Related work is partial">One or more owning domains are unavailable. Customer identity remains usable, but do not treat missing sections or amounts as complete.</Alert>}
      {historyNeedsReconciliation && <Alert className="mt-4" variant="information" title="Historical activity is not ready">Historical data is still being imported/reconciled.</Alert>}
      <CustomerHistoryWorkspace
        canReadJobs={canReadJobs}
        appointmentWindow={`${start} through ${shiftDay(start, appointmentDays - 1)} UTC`}
        loadingDomains={[
          ...(canReadJobs && (currentJobs.isLoading || historicalJobs.isLoading) ? ["Jobs"] : []),
          ...(canReadScheduling && appointments.isLoading ? ["Appointments"] : []),
          ...(canReadEstimates && estimates.isLoading ? ["Estimates"] : []),
          ...(canReadInvoices && invoices.isLoading ? ["Invoices"] : []),
          ...(canReadPayments && payments.isLoading ? ["Payments"] : []),
        ]}
        customerId={customerId}
        locations={locations}
        partialLocations={partialLocations}
        partialJobs={partialJobs}
        currentJobs={currentPage?.items ?? []}
        historicalJobs={historyPage?.items ?? []}
        appointments={appointmentResults?.items ?? []}
        estimates={estimateResults?.items ?? []}
        invoices={listedInvoices}
        payments={listedPayments}
        evidence={evidence}
        sourceHistory={visibleHistory}
        serviceView={canReadJobs && (!canReadHistory || historyUnavailable)}
        unavailableDomains={unavailableDomains}
        timelineFilter={timelineFilter}
        onTimelineFilter={onTimelineFilter}
        timelineEntries={timelineEntries}
        timelinePage={timelinePage}
        timelineTotalCount={timelineTotalCount}
        timelineTotalPages={timelineTotalPages}
        timelineLoading={timelineLoading}
        timelineUnavailable={timelineUnavailable}
        timelineFetching={timelineFetching}
        onRetryTimeline={onRetryTimeline}
        onPreviousTimelinePage={onPreviousTimelinePage}
        onNextTimelinePage={onNextTimelinePage}
      />
      {canReadHistory && sourceHistory.isLoading && <Spinner label="Loading historical records" />}
      {source === null && <p className="text-sm text-content-muted">No Housecall Pro history is linked to this customer in this branch.</p>}
      {historyUnavailable && (
        <Alert variant="warning" title="Older customer records unavailable" action={<Button onClick={() => void sourceHistory.refetch()}>Retry customer history</Button>}>The historical source could not be verified. Current customer records are still available.</Alert>
      )}
      {canReadEstimates && source !== null && <ImportedEstimateHistory customerId={customerId} propertySearch={!!visibleHistory} />}
      {canReadJobs && (!canReadHistory || historyUnavailable) && <ImportedServiceHistory customerId={customerId} />}
      {visibleHistory && (
        <HistoryBoundary key={JSON.stringify([customerId, visibleHistory.source_customer_id, visibleHistory.source_manifest_sha256])}>
          <HcpHistoryDetails history={visibleHistory} refreshing={sourceHistory.isFetching}
            retryFiles={() => void sourceHistory.refetch()} />
        </HistoryBoundary>
      )}
      <div className="mt-5 grid gap-4 lg:grid-cols-2">
        {canReadJobs && <section className="rounded-xl border border-stroke p-4"><div className="flex flex-wrap items-center justify-between gap-2"><h4 className="font-semibold">Jobs</h4><Link state={rosterState} to={`/jobs?customerId=${encodeURIComponent(customerId)}`} className="text-xs text-action-primary">View all related Jobs</Link></div>
          {currentJobs.isError && <Alert variant="warning" title="Current jobs unavailable"
            action={<Button onClick={() => void currentJobs.refetch()}>Retry current jobs</Button>} />}
          {historicalJobs.isError && <Alert variant="warning" title="Job history unavailable"
            action={<Button onClick={() => void historicalJobs.refetch()}>Retry job history</Button>} />}
          {currentPage && historyPage && <p className="mt-1 text-xs text-content-muted">Showing {currentPage.items.length + historyPage.items.length} of {currentPage.total_count + historyPage.total_count} related Jobs.</p>}<div className="mt-3 space-y-2"><JobList customerId={customerId} jobs={[...(currentPage?.items ?? []), ...(historyPage?.items ?? [])]} empty={!currentPage || !historyPage ? "" : pages.current > 1 || pages.historical > 1 ? "This page is empty." : "No Jobs are linked to this Customer."} /></div>
          <PageControls label="current jobs" page={pages.current} more={(currentPage?.total_count ?? 0) > pages.current * 25} change={changePage("current")} />
          <PageControls label="historical jobs" page={pages.historical} more={(historyPage?.total_count ?? 0) > pages.historical * 25} change={changePage("historical")} />
        </section>}
        {canReadScheduling && <section className="rounded-xl border border-stroke p-4"><div className="flex flex-wrap items-center justify-between gap-2"><h4 className="font-semibold">Appointments</h4><Link to="/scheduling" className="text-xs text-action-primary">Open Scheduling</Link></div>
          <AppointmentHistory customerId={customerId} />
          <div className="mt-3 flex flex-wrap items-center gap-2 text-sm">
            <button type="button" className="min-h-11 text-action-primary" disabled={start < "0001-04-02"} onClick={() => openWindow(shiftDay(start, -appointmentDays))}>Earlier dates</button>
            <label>Start date <input type="date" min="0001-01-01" max="9999-10-01" className="min-h-11 rounded border border-stroke px-2" value={start}
              onChange={(event) => { if (event.target.value) openWindow(event.target.value); }} /></label>
            <button type="button" className="min-h-11 text-action-primary" onClick={() => openWindow(shiftDay(asOf, -45))}>Today</button>
            <button type="button" className="min-h-11 text-action-primary" disabled={start > "9999-07-02"} onClick={() => openWindow(shiftDay(start, appointmentDays))}>Later dates</button>
          </div>
          <p className="mt-1 text-xs text-content-muted">{start} through {shiftDay(start, appointmentDays - 1)} UTC, plus unscheduled appointments.</p>
          <div className="mt-3 space-y-2">
            {appointments.isError && <Alert variant="warning" title="Appointments unavailable"
              action={<Button onClick={() => void appointments.refetch()}>Retry appointments</Button>} />}
            {(appointmentResults?.items ?? []).map((item) => (
              <Link key={item.id} state={rosterState} to={`/appointments/${item.id}?returnTo=${encodeURIComponent(`/customers/${customerId}`)}`} className="flex flex-wrap justify-between gap-3 rounded-lg bg-surface-subtle p-3 text-sm">
                <span>{item.appointment_number} · {item.arrival_window_start_at ? new Date(item.arrival_window_start_at).toLocaleString() : "Unscheduled"}</span>
                <Badge variant="neutral">{item.status}</Badge>
              </Link>
            ))}
            {appointments.isSuccess && appointmentResults?.items.length === 0 && (
              <p className="text-sm text-content-muted">{appointmentPage > 1 ? "This appointment page is empty." : "No Appointments are linked to this Customer in the displayed window."}</p>
            )}
          </div>
          {(appointmentPage > 1 || (appointmentResults?.total_count ?? 0) > 100) && (
            <nav aria-label="Customer appointment pages" className="mt-3 flex flex-wrap items-center gap-3 text-sm">
              <button type="button" disabled={appointmentPage === 1} onClick={() => openWindow(start, appointmentPage - 1)}>Previous appointments</button>
              <span>Page {appointmentPage}</span>
              <button type="button" disabled={appointmentPage * 100 >= (appointmentResults?.total_count ?? 0)} onClick={() => openWindow(start, appointmentPage + 1)}>More appointments</button>
            </nav>
          )}
        </section>}
        {canReadEstimates && <section className="rounded-xl border border-stroke p-4"><h4 className="font-semibold">Estimates</h4><div className="mt-3 space-y-2">
            {estimates.isError && <Alert variant="warning" title="Estimates unavailable"
              action={<Button onClick={() => void estimates.refetch()}>Retry estimates</Button>} />}
            {(estimateResults?.items ?? []).map((item) => <Link key={item.id} state={rosterState} to={`/estimates?id=${item.id}&returnTo=${encodeURIComponent(`/customers/${customerId}`)}`} className="flex flex-wrap justify-between gap-3 rounded-lg bg-surface-subtle p-3 text-sm"><span>{item.estimate_number} · {item.proposal_title}</span><Badge variant="neutral">{humanizeCommercialState(item.status)}</Badge></Link>)}{estimates.isSuccess && estimateResults?.items.length === 0 && <p className="text-sm text-content-muted">{pages.estimates > 1 ? "This page is empty." : "No Estimates are linked to this Customer."}</p>}</div>
          <PageControls label="estimates" page={pages.estimates} more={(estimateResults?.total ?? 0) > pages.estimates * 25} change={changePage("estimates")} />
        </section>}
        {canReadInvoices && <section className="rounded-xl border border-stroke p-4"><h4 className="font-semibold">Invoices</h4><p className="mt-1 text-xs text-content-muted">Customer invoices as of {asOf}, including open and closed records.</p><div className="mt-3 space-y-2">{listedInvoices.map((item) => <Link key={item.id} to={`/invoices/${item.id}`} className="flex flex-wrap justify-between gap-3 rounded-lg bg-surface-subtle p-3 text-sm"><span>{item.invoice_number} · {item.currency} {Number(item.open_amount) > 0 ? `${item.open_amount} open` : `${item.total_amount} total`}</span><Badge variant="neutral">{item.status}</Badge></Link>)}{invoices.isSuccess && invoices.data.length === 0 && <p className="text-sm text-content-muted">{pages.invoices > 1 ? "This page is empty." : "No Invoices are linked to this Customer."}</p>}</div>
          <PageControls label="invoices" page={pages.invoices} more={(invoices.data?.length ?? 0) > receiptPageSize} change={changePage("invoices")} />
        </section>}
        {canReadPayments && <section className="rounded-xl border border-stroke p-4 lg:col-span-2"><h4 className="font-semibold">Payments</h4><p className="mt-1 text-xs text-content-muted">Captured receipts, newest first.</p>
          <CustomerPaymentActivity key={customerId} customerId={customerId} canReadInvoices={canReadInvoices} />
          <div className="mt-3 grid gap-2 sm:grid-cols-2">{listedPayments.map((item) => <Link key={item.id} to={`/payments/${item.id}`} className="rounded-lg bg-surface-subtle p-3 text-sm"><div className="flex flex-wrap justify-between gap-2"><span className="font-medium">{item.currency} {item.captured_amount}</span><Badge variant="neutral">{item.status.replaceAll("_", " ")}</Badge></div><p className="mt-1 text-xs text-content-muted">Captured {new Date(item.captured_at).toLocaleDateString()} · {item.currency} {item.applied_amount} applied · {item.currency} {item.available_amount} unapplied{item.refunded_amount && ` · ${item.currency} ${item.refunded_amount} refunded`}{Number(item.disputed_amount) > 0 && ` · ${item.currency} ${item.disputed_amount} disputed`}</p></Link>)}{payments.isSuccess && payments.data.length === 0 && <p className="text-sm text-content-muted">{pages.payments > 1 ? "This page is empty." : "No captured receipts found."}</p>}</div>
          <PageControls label="payments" page={pages.payments} more={(payments.data?.length ?? 0) > receiptPageSize} change={changePage("payments")} />
        </section>}
      {canReadInvoices && <section className="rounded-xl border border-stroke p-4 lg:col-span-2"><div className="flex flex-wrap items-center justify-between gap-2"><h4 className="font-semibold">Accounts receivable</h4><Link to={`/invoices?customerId=${encodeURIComponent(customerId)}`} className="text-xs text-action-primary">Open Invoice / AR workspace</Link></div>{balance.data && <>{nativeAvailable ? <><div className="mt-3 flex flex-wrap gap-2"><Badge variant={nativeEvidence.classification === "CURRENT_AUTHORITATIVE" ? "success" : nativeEvidence.classification === "CONFLICTING" ? "danger" : "warning"}>{nativeEvidence.classification === "CURRENT_AUTHORITATIVE" ? "Current record" : "Review evidence"}</Badge></div><p className="mt-2 text-xs text-content-muted">Canonical invoice and receipt authority as of {balance.data.as_of}.</p><dl className="mt-3 grid grid-cols-2 gap-3 text-sm md:grid-cols-4"><div><dt className="text-content-muted">Open balance</dt><dd className="font-semibold">{balance.data.currency} {balance.data.open_balance}</dd></div><div><dt className="text-content-muted">Invoices</dt><dd className="font-semibold">{balance.data.native_invoice_count}</dd></div><div><dt className="text-content-muted">Applied payments</dt><dd>{balance.data.currency} {balance.data.applied_payment_total}</dd></div><div><dt className="text-content-muted">Unapplied receipts</dt><dd>{balance.data.currency} {balance.data.unapplied_receipt_total}</dd></div></dl><p className="mt-3 text-xs text-content-muted">Applied payments reduce specific Invoice obligations. Unapplied receipts remain separate Customer credit evidence and are not presented as Invoice payments.</p></> : <p className="mt-3 text-sm text-content-muted">No Customer balance evidence is available. No zero balance is inferred.</p>}</>}{balance.isError && <Alert className="mt-3" variant="warning" title="Balance evidence unavailable">The Customer balance could not be loaded. No zero balance is inferred.</Alert>}{balance.isSuccess && !balance.data && <p className="mt-3 text-sm text-content-muted">Balance evidence unavailable; no zero balance is inferred.</p>}</section>}
      {canReadEstimates && canReadInvoices && canReadPayments && <details className="rounded-xl border border-stroke p-4 lg:col-span-2"><summary className="cursor-pointer font-semibold">Audit &amp; evidence</summary><p className="mt-2 text-sm text-content-muted">Source provenance and reconciliation evidence are secondary details; normal customer work uses the unified records above.</p><div className="mt-4 space-y-3" aria-label="Customer financial source evidence">{sourceEvidence.length ? sourceEvidence.map((item) => <div key={`${item.source_system}:${item.source_record_identity ?? "unavailable"}`} className="rounded-lg border border-stroke p-3 text-sm"><div className="flex flex-wrap justify-between gap-2"><span className="font-medium">{item.source_system.replaceAll("_", " ").toUpperCase()}</span><Badge variant={item.classification === "HISTORICAL_SOURCE_EVIDENCE" ? "information" : item.classification === "CONFLICTING" ? "danger" : "warning"}>{evidenceLabel[item.classification]}</Badge></div><p className="mt-1 text-xs text-content-muted">{item.as_of ? `Source as of ${item.as_of}` : "Source as-of date unavailable"} · {item.acquired_at ? `acquired ${new Date(item.acquired_at).toLocaleDateString()}` : "acquisition time unavailable"} · {item.completeness}</p></div>) : <p className="text-sm text-content-muted">No classified source evidence is available.</p>}{visibleHistory ? <div className="rounded-lg border border-stroke p-3"><div className="flex flex-wrap items-center gap-2"><span className="font-medium">Source record counts</span><Badge variant="information">Read-only</Badge></div><dl className="mt-3 grid grid-cols-2 gap-3 text-sm md:grid-cols-4"><div><dt className="text-content-muted">Estimates</dt><dd className="font-semibold">{visibleHistory.counts.estimates}</dd></div><div><dt className="text-content-muted">Invoices</dt><dd className="font-semibold">{visibleHistory.counts.invoices}</dd></div><div><dt className="text-content-muted">Payment assertions</dt><dd className="font-semibold">{visibleHistory.counts.payments}</dd></div><div><dt className="text-content-muted">Refund assertions</dt><dd className="font-semibold">{visibleHistory.counts.refunds}</dd></div></dl></div> : null}</div></details>}
      </div>
    </Card>
  );
}
