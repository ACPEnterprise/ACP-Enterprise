import { ImportedEstimateHistory } from "./ImportedEstimateHistory";
import { ImportedServiceHistory } from "./ImportedServiceHistory";
import { AppointmentHistory } from "./AppointmentHistory";
import { useState } from "react";
import { Link, useLocation } from "react-router";

import { useHasPermission } from "../../auth";
import { useCustomerHistoryView } from "../../hooks/useCustomerHistoryView";
import { useCustomerScope } from "../../hooks/useCustomerScope";
import { useEstimates } from "../../hooks/useEstimates";
import { useJobs } from "../../hooks/useJobs";
import { useAppointments } from "../../hooks/useScheduling";
import { customerLocationPath } from "../../routing/paths";
import { Alert, Button } from "../../ui";

type Site = { customerId: string; locationId: string };
type Domain = "Jobs" | "Appointments" | "Estimates";
type LocationView = { domain: Domain; page: number; start: string };
const pageSize = 10;

function dayOffset(day: string, days: number) {
  const date = new Date(day + "T00:00:00Z");
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

export function LocationWorkHistory(props: Site) {
  const jobs = useHasPermission("COMPANY_JOB_READ");
  const visits = useHasPermission("COMPANY_SCHEDULING_READ");
  const estimates = useHasPermission("COMPANY_ESTIMATE_READ");

  const domains: Domain[] = [];
  if (jobs) domains.push("Jobs");
  if (visits) domains.push("Appointments");
  if (estimates) domains.push("Estimates");
  if (!domains.length) return null;
  return <LocationPanel {...props} domains={domains} />;
}

type PanelProps = Site & { domains: Domain[] };

function LocationPanel(props: PanelProps) {
  const scope = useCustomerScope();
  const { key } = useLocation();
  return <LocationSession key={JSON.stringify([scope, key, props])} {...props} />;
}

function LocationSession({ customerId, locationId, domains }: PanelProps) {
  const { initial, save, navigation } = useCustomerHistoryView<LocationView>("location", customerId, locationId);
  const [view, setView] = useState(initial && domains.includes(initial.domain) ? initial : null);
  const change = (next: LocationView | null) => {
    setView(next);
    save(next);
  };
  return <div className="mt-3">
    <Button type="button" variant="outline" aria-expanded={Boolean(view)} onClick={() => change(view ? null : {
      domain: domains[0], page: 1, start: dayOffset(new Date().toISOString().slice(0, 10), -45),
    })}>
      {view ? "Hide location history" : "Show location history"}
    </Button>
    {view && <LocationPages customerId={customerId} locationId={locationId} domains={domains}
      view={view} change={change} roster={navigation} />}
    {view && domains.includes("Jobs") &&
      <ImportedServiceHistory customerId={customerId} savedLocationId={locationId} />}
    {view && domains.includes("Estimates") &&
      <ImportedEstimateHistory customerId={customerId} savedLocationId={locationId} />}
  </div>;
}

function LocationPages({ customerId, locationId, domains, view, change, roster }: PanelProps & {
  view: LocationView; change: (next: LocationView) => void; roster: { historyKey: string; rosterKey?: string };
}) {
  const { domain, page, start } = view;
  const range = (day: string) => {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(day) || day < "0001-01-01" || day > "9999-10-01") return;
    change({ ...view, start: day, page: 1 });
  };
  const params = { customerId, serviceLocationId: locationId, page, pageSize };
  const jobs = useJobs({ ...params, sortField: "updated_at", sortDirection: "desc" }, domain === "Jobs");
  const visits = useAppointments({
    ...params, startAt: start + "T00:00:00.000Z", endAt: dayOffset(start, 91) + "T00:00:00.000Z",
    includeUnscheduled: true,
  }, domain === "Appointments");
  const estimates = useEstimates(undefined, customerId, domain === "Estimates", pageSize, (page - 1) * pageSize, locationId);
  const active = { Jobs: jobs, Appointments: visits, Estimates: estimates }[domain];
  const total = domain === "Estimates" ? estimates.data?.total
    : domain === "Jobs" ? jobs.data?.total_count : visits.data?.total_count;
  const back = encodeURIComponent(customerLocationPath(customerId, locationId));
  const mismatch = active.data?.items.some(row =>
    row.customer_id !== customerId || row.service_location_id !== locationId);
  const failed = active.isError || mismatch;
  return <section aria-label="Work at this location" className="mt-3 space-y-3 text-sm">
    <div className="flex flex-wrap gap-2">{domains.map(name =>
      <Button key={name} type="button" aria-pressed={domain === name} variant={domain === name ? "primary" : "outline"}
        onClick={() => change({ ...view, domain: name, page: 1 })}>{name}</Button>)}</div>
    {domain === "Appointments" && <>
      <AppointmentHistory customerId={customerId} locationId={locationId} />
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" variant="ghost" disabled={start < "0001-04-02"}
          onClick={() => range(dayOffset(start, -91))}>Earlier dates</Button>
        <input type="date" aria-label="Location appointment start" min="0001-01-01" max="9999-10-01"
          value={start} onChange={event => range(event.target.value)} />
        <Button type="button" variant="ghost" disabled={start > "9999-07-02"}
          onClick={() => range(dayOffset(start, 91))}>Later dates</Button>
      </div>
      <p>{start} through {dayOffset(start, 90)} UTC, plus unscheduled appointments.</p>
    </>}
    {failed ? <Alert variant="warning" action={<Button type="button" onClick={() => void active.refetch()}>Retry location history</Button>}>
      {domain} unavailable for this location.
    </Alert> : !active.data ? <p role="status">Loading location history…</p> : <>
      <p role="status">{total} {domain.toLowerCase()} at this location · Page {page}</p>
      <ul className="divide-y divide-stroke">
        {domain === "Jobs" && jobs.data?.items.map(job => <li key={job.id}>
          <Link className="block py-3 text-action-primary" state={roster} to={`/jobs/${job.id}?returnTo=${back}`}>
            {job.job_number} · {job.status.replaceAll("_", " ")} · {new Date(job.updated_at).toLocaleDateString()}
          </Link></li>)}
        {domain === "Appointments" && visits.data?.items.map(visit => <li key={visit.id}>
          <Link className="block py-3 text-action-primary" state={roster} to={`/appointments/${visit.id}?returnTo=${back}`}>
            {visit.appointment_number} · {visit.arrival_window_start_at ? new Date(visit.arrival_window_start_at).toLocaleString() : "Unscheduled"} · {visit.status}
          </Link></li>)}
        {domain === "Estimates" && estimates.data?.items.map(item => <li key={item.id}>
          <Link className="block break-words py-3 text-action-primary" state={roster} to={`/estimates?id=${item.id}&returnTo=${back}`}>
            {item.estimate_number} · {item.proposal_title} · {item.status}
          </Link></li>)}
      </ul>
    </>}
    {(page > 1 || (!failed && (total ?? 0) > pageSize)) && <div className="flex flex-wrap gap-2">
      <Button type="button" variant="outline" disabled={page <= 1} onClick={() => change({ ...view, page: page - 1 })}>Previous location records</Button>
      <Button type="button" variant="outline" disabled={failed || page * pageSize >= (total ?? 0)}
        onClick={() => change({ ...view, page: page + 1 })}>More location records</Button>
    </div>}
  </section>;
}
