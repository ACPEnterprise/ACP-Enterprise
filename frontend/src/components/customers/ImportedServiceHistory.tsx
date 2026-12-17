import { historicalFileName, historicalFileText, pendingMediaUrl } from "./recoveredMedia";
import { HistoricalSiteFilter, HeldLocationNotice, JobLocationIdentity } from "./HistoricalSiteFilter";
import { historicalLabels, historicalSearchText, matchesHistoricalSite, matchesVisit } from "./historicalSearchText";
import { useQuery } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { apiClient } from "../../api/client";
import { useAuth, useHasPermission } from "../../auth";
import { useCustomerScope } from "../../hooks/useCustomerScope";
import type { HcpCustomerSourceHistory } from "../../types/hcpSourceHistory";
import { Alert, Button, Input, Spinner } from "../../ui";
import { CustomerJobFiles, HeldJobNotice, ImportedJobFiles } from "./HcpHistoryDetails";
import { serviceTime } from "./serviceTime";
import { HistoryBoundary } from "./HistoryBoundary";

type Location = {
  source_id: string | null;
  street: string | null;
  unit: string | null;
  city: string | null;
  state: string | null;
  postal_code: string | null;
};
type EarlierService = {
  address?: Location | null;
  number?: string | null;
  cutoff: string;
  description: string | null;
  status: string | null;
  notes: string[];
  address_changed: boolean;
  number_changed: boolean;
  service_times: NonNullable<HcpCustomerSourceHistory["jobs"][number]["service_times"]>;
};
type EarlierVisit = {
  source_id: string;
  cutoff: string;
  prior_only: boolean;
  start: string | null;
  end: string | null;
};
type ServiceJob = {
  earlier_appointments?: EarlierVisit[];
  earlier_lookup_failure?: { cutoff: string; retry_failed: boolean };
  incomplete_earlier_visits?: boolean;
  incompleteEarlier?: boolean;
  invalidRevision?: boolean;
  earlierOnly?: boolean;
  earlier_only?: boolean;
  earlier?: EarlierService;
  tags?: string[];
  assigned_employee_names?: string[];
  source_id: string;
  number: string | null;
  description: string | null;
  status: string | null;
  created_at: string | null;
  deleted_at: string | null;
  canceled_at: string | null;
  address: Location | null;
  notes: string[];
  service_times?: HcpCustomerSourceHistory["jobs"][number]["service_times"];
  scheduled_start?: string | null;
  scheduled_end?: string | null;
  appointments?: { service_start?: string | null; service_end?: string | null; source_id: string; start: string | null; end: string | null }[];
  appointment_evidence?: string | null;
  filesMissing?: boolean;
  attachments: HcpCustomerSourceHistory["jobs"][number]["attachments"];
};
type JobFile = ServiceJob["attachments"][number];
type ServiceHistory = {
  partialRecords?: boolean;
  customer_evidence_disposition?: string;
  customer_tags?: string[];
  contract: "hcp-service-history/v1";
  mutation_authority: "none";
  source_customer_id: string;
  source_manifest_sha256: string;
  native_customer_id?: string;
  native_job_id?: string;
  native_appointment_id?: string;
  native_job_number?: string;
  native_location_id?: string;
  source_job_id?: string;
  source_location_id?: string;
  branch_id: string;
  locations: Location[];
  jobs: ServiceJob[];
  attachment_index_unavailable: boolean;
  unlinked_earlier_lookup_count?: number;
  unlinked_job_count?: number;
  missing_location_id?: boolean;
  held_job_count?: number;
  incomplete_job_count?: number;
  held_location_count?: number;
};
type FileTarget = {
  id: string; filename: string; unavailable?: boolean; verificationKey?: string; sha256?: string;
  locationId?: string | null;
};

function selectedFile(job: ServiceJob, target: FileTarget) {
  if (target.locationId !== undefined && (job.address?.source_id ?? null) !== target.locationId) return;
  const candidates = job.attachments.filter(file => file?.source_id === target.id);
  if (candidates.length !== 1) return;
  const file = candidates[0];
  if (target.filename !== historicalFileName(file)) return;
  if (target.unavailable) {
    return file.status === "UNRESOLVED" && !file.body_available && !file.verification_key && !file.view_url
      ? file : undefined;
  }
  return pendingMediaUrl(file) && file.verification_key === target.verificationKey
    && file.content_sha256 === target.sha256 ? file : undefined;
}

export type SavedJob = { id: string; number: string; site: string; appointmentId?: string };
type Selection = { savedLocationId?: string; savedJob?: SavedJob; customerId: string; sourceId?: never; manifest?: never } |
  { sourceId: string; manifest: string; jobId?: string; jobSite?: string | null; earlierCutoff?: string; earlierVisitId?: string; fileTarget?: FileTarget; customerId?: never; locationId?: string };
type Unlinked = { contract: "hcp-customer-history-unlinked/v1"; native_customer_id: string; mutation_authority: "none" };

function address(location: Location | null) {
  return location && [location.street, location.unit, location.city, location.state, location.postal_code]
    .filter(Boolean).join(", ") || "Address unavailable";
}

function date(value?: string | null) {
  if (!value || !Number.isFinite(Date.parse(value))) return "Date unavailable";
  return /^\d{4}-\d{2}-\d{2}$/.test(value) ? value : new Date(value).toLocaleString();
}

function textFields(values: unknown[]) {
  return values.every(value => value == null || typeof value === "string");
}

function readableSite(site: Location) {
  return !!site && typeof site === "object" && !Array.isArray(site)
    && textFields([site.source_id, site.street, site.unit, site.city, site.state, site.postal_code])
    && (site.source_id == null || (!!site.source_id && site.source_id.trim() === site.source_id));
}

// Count every claim before checking details. A malformed duplicate still makes
// the other claim ambiguous for an exact job, location, visit or file link.
function uniqueClaims<T extends { source_id: string | null }>(rows: T[], allowMissing = false) {
  const counts = new Map<string, number>();
  for (const row of rows) {
    if (typeof row?.source_id === "string") counts.set(row.source_id, (counts.get(row.source_id) ?? 0) + 1);
  }
  return rows.filter(row => row && (row.source_id == null ? allowMissing
    : typeof row.source_id === "string" && !!row.source_id && row.source_id.trim() === row.source_id
      && counts.get(row.source_id) === 1));
}

function readableHistory(data: ServiceHistory, scheduling: boolean): ServiceHistory {
  const locations = uniqueClaims(data.locations, true).filter(readableSite);
  const valid = uniqueClaims(data.jobs).filter(job =>
    textFields([job.number, job.description, job.status, job.created_at, job.deleted_at, job.canceled_at])
    && (job.address == null || readableSite(job.address)));
  let partialRecords = locations.length !== data.locations.length || valid.length !== data.jobs.length;
  const jobs = valid.map(job => {
    const notes = historicalLabels(job.notes);
    const attachments = Array.isArray(job.attachments) ? uniqueClaims(job.attachments, true).filter(file =>
      textFields([file.source_id, file.file_name, file.file_type, file.status, file.conflict_reason, file.view_url])) : [];
    const appointments = scheduling && Array.isArray(job.appointments) ? uniqueClaims(job.appointments).filter(visit =>
      textFields([visit.start, visit.end, visit.service_start, visit.service_end])) : [];
    const scheduleValid = textFields([job.scheduled_start, job.scheduled_end, job.appointment_evidence]);
    const serviceTimes = job.service_times;
    const timesValid = !serviceTimes || (typeof serviceTimes === "object" && !Array.isArray(serviceTimes)
      && textFields(Object.values(serviceTimes)));
    if (!Array.isArray(job.notes) || notes.length !== job.notes.length || !timesValid || (scheduling && !scheduleValid)
      || (scheduling && job.appointments != null && (!Array.isArray(job.appointments)
        || appointments.length !== job.appointments.length))) partialRecords = true;
    return readableRevision({
      ...job, notes, attachments, appointments, service_times: timesValid ? serviceTimes : undefined,
      appointment_evidence: typeof job.appointment_evidence === "string" ? job.appointment_evidence : undefined,
      scheduled_start: typeof job.scheduled_start === "string" ? job.scheduled_start : undefined,
      scheduled_end: typeof job.scheduled_end === "string" ? job.scheduled_end : undefined,
      filesMissing: !Array.isArray(job.attachments) || attachments.length !== job.attachments.length,
    }, scheduling);
  });
  return { ...data, locations, jobs, partialRecords };
}

function readableRevision(job: ServiceJob, scheduling: boolean): ServiceJob {
  const prior = job.earlier;
  const validPrior = !prior || (typeof prior.cutoff === "string" && Number.isFinite(Date.parse(prior.cutoff))
    && Array.isArray(prior.notes) && prior.notes.every(note => typeof note === "string")
    && (prior.address == null || (typeof prior.address === "object" && !Array.isArray(prior.address)
      && Object.values(prior.address).every(value => value == null || typeof value === "string")))
    && [prior.description, prior.status, prior.number].every(value => value == null || typeof value === "string")
    && prior.service_times && typeof prior.service_times === "object"
    && Object.values(prior.service_times).every(value => value == null || typeof value === "string"));
  const failure = scheduling ? job.earlier_lookup_failure : undefined;
  const validFailure = failure && typeof failure.cutoff === "string" && Number.isFinite(Date.parse(failure.cutoff))
    && typeof failure.retry_failed === "boolean" ? failure : undefined;
  const earlier = scheduling ? job.earlier_appointments : undefined;
  const visits = Array.isArray(earlier) ? uniqueClaims(earlier).filter(visit =>
    typeof visit.prior_only === "boolean"
    && typeof visit.cutoff === "string" && Number.isFinite(Date.parse(visit.cutoff))
    && [visit.start, visit.end].every(value => value === null || (typeof value === "string" && Number.isFinite(Date.parse(value))))) : [];
  return { ...job, earlier: validPrior ? prior : undefined, earlier_appointments: visits,
    earlier_lookup_failure: validFailure,
    invalidRevision: !validPrior,
    incompleteEarlier: !validPrior || failure !== validFailure || (scheduling && job.incomplete_earlier_visits === true) || (earlier !== undefined && (!Array.isArray(earlier) || visits.length !== earlier.length)) };
}

function scopedJob(job: ServiceJob, selection: string, version?: "current" | "earlier"): ServiceJob[] {
  if (!selection) return [job];
  const prior = job.earlier;
  const currentMatches = matchesHistoricalSite(selection, job.address?.source_id);
  if (job.invalidRevision) {
    // Without a readable revision the earlier visit cannot be assigned to this site.
    return currentMatches ? [{ ...job, earlier_lookup_failure: undefined, earlier_appointments: [] }] : [];
  }
  if (!prior?.address_changed) return currentMatches ? [job] : [];
  const previousMatches = prior.address !== undefined && matchesHistoricalSite(selection, prior.address?.source_id);
  // Two missing IDs do not establish that a changed address is the same site.
  const separate = selection === "missing" && previousMatches && currentMatches && version;
  if (currentMatches && separate !== "earlier") return previousMatches && !separate ? [job]
    : [{ ...job, earlier: undefined, earlier_lookup_failure: undefined, earlier_appointments: [], incompleteEarlier: true }];
  if (!previousMatches) return [];
  // A moved job's current files, visits and notes have no proven link to the old site.
  return [{
    source_id: job.source_id, number: prior.number_changed ? prior.number ?? null : job.number,
    address: prior.address ?? null, description: null, status: null, notes: [], attachments: [],
    created_at: null, deleted_at: null, canceled_at: null, earlierOnly: true, earlier: prior,
    earlier_lookup_failure: job.earlier_lookup_failure?.cutoff === prior.cutoff ? job.earlier_lookup_failure : undefined,
    earlier_appointments: job.earlier_appointments?.filter(visit => visit.cutoff === prior.cutoff),
  }];
}

export function ImportedServiceHistory(props: Selection) {
  const scope = useCustomerScope();
  const jobs = useHasPermission("COMPANY_JOB_READ");
  const customers = useHasPermission("COMPANY_CUSTOMER_READ");
  const scheduling = useHasPermission("COMPANY_SCHEDULING_READ");
  const [showSite, setShowSite] = useState(false);
  if (!jobs || !customers || (props.customerId && props.savedJob?.appointmentId && !scheduling)) return null;
  return <HistoryBoundary key={JSON.stringify([scope, props, scheduling])}>
    {props.customerId && props.savedLocationId && <Button type="button" variant="outline"
      aria-expanded={showSite} onClick={() => setShowSite(!showSite)}>
      {showSite ? "Hide" : "View"} imported history for this location
    </Button>}
    {(!props.customerId || !props.savedLocationId || showSite) &&
      <ServiceRecords selection={props} scope={scope} scheduling={scheduling} />}
  </HistoryBoundary>;
}

function ServiceRecords({ selection, scope, scheduling }: { selection: Selection; scope: string; scheduling: boolean }) {
  const { activeCompany } = useAuth();
  const branch = activeCompany?.default_branch_id ?? activeCompany?.branches?.[0]?.id;
  const [filter, setFilter] = useState({ query: "", page: 0, site: "", manifest: "" });
  const saved = selection.customerId ? selection.savedJob : undefined;
  const savedSite = selection.customerId ? selection.savedLocationId : undefined;
  const [unlinked, setUnlinked] = useState<{ owner: string; location: string; manifest: string }>();
  const [open, setOpen] = useState(Boolean(selection.sourceId || saved || savedSite));
  const history = useQuery({
    queryKey: ["hcp-service-history", scope, selection, scheduling, branch, unlinked],
    enabled: open && Boolean(branch),
    ...((saved || savedSite) && { refetchOnMount: "always" as const, gcTime: 0 }),
    retry: false,
    queryFn: async ({ signal }) => {
      const service = "/api/v1/migration/source-history/service";
      const { data } = await apiClient.get<ServiceHistory | Unlinked>(saved ? service + "/jobs/" + encodeURIComponent(saved.id)
        : savedSite ? service + "/locations/" + encodeURIComponent(savedSite) : service, {
        params: saved ? { customer_id: selection.customerId, location_id: saved.site, job_number: saved.number,
          ...(saved.appointmentId && { appointment_id: saved.appointmentId }) }
          : savedSite ? { customer_id: selection.customerId, ...(unlinked && { missing_location_id: true }) } : { defer_files: true, ...(selection.customerId
          ? { customer_id: selection.customerId } : { source_customer_id: selection.sourceId }) },
        timeout: 90000, signal,
      });
      if (data?.mutation_authority !== "none" || data.native_customer_id !== selection.customerId) {
        throw new Error("Unexpected customer history");
      }
      if (!savedSite && !saved && data.contract === "hcp-customer-history-unlinked/v1" && selection.customerId) return null;
      if (data.contract !== "hcp-service-history/v1" || data.branch_id !== branch
        || !data.source_customer_id || !/^[a-f0-9]{64}$/.test(data.source_manifest_sha256)
        || (selection.sourceId && (data.source_customer_id !== selection.sourceId || data.source_manifest_sha256 !== selection.manifest))
        || !Array.isArray(data.locations) || !Array.isArray(data.jobs)) {
        throw new Error("Unexpected service history");
      }
      const history = readableHistory(data, scheduling);
      const records = history.jobs;
      if (savedSite) {
        const source = data.source_location_id;
        if (data.native_location_id !== savedSite || typeof source !== "string" || !source || source !== source.trim()) {
          throw new Error("Imported location unavailable");
        }
        if ((data.missing_location_id ?? false) !== !!unlinked || (unlinked && (
          source !== unlinked.location || data.source_customer_id !== unlinked.owner
          || data.source_manifest_sha256 !== unlinked.manifest))) {
          throw new Error("Imported property context changed");
        }
        const jobs = records.flatMap(job => {
          if (!unlinked) return scopedJob(job, "id:" + source);
          if (job.earlier_only && (!job.earlier?.address_changed || job.earlier.address === undefined
            || job.earlier.address?.source_id != null)) return [];
          return scopedJob(job, "missing", job.earlier_only ? "earlier" : undefined);
        });
        return { ...history, locations: [], jobs, partialRecords: history.partialRecords || jobs.length !== records.length };
      }
      if (saved) {
        if (data.native_appointment_id !== saved.appointmentId
          || data.native_job_id !== saved.id || data.native_job_number !== saved.number
          || data.native_location_id !== saved.site || data.jobs.length !== 1 || records.length !== 1
          || data.source_job_id !== records[0].source_id || typeof data.source_location_id !== "string"
          || !data.source_location_id.trim() || data.source_location_id !== records[0].address?.source_id) {
          throw new Error("Unexpected saved job binding");
        }
        return { ...history, locations: [], jobs: scopedJob(records[0], "id:" + data.source_location_id, "current") };
      }
      if (selection.sourceId && selection.locationId !== undefined) {
        const locations = history.locations.filter(location => location?.source_id === selection.locationId);
        if (!selection.locationId || locations.length !== 1) throw new Error("Imported location unavailable");
        // Retain unlinked work only for the separate customer-level view.
        const jobs = records.filter(job => job && (job.address?.source_id == null
          || job.address.source_id === selection.locationId || (job.earlier?.address_changed
            && job.earlier.address !== undefined && (job.earlier.address?.source_id == null
              || job.earlier.address.source_id === selection.locationId))));
        return { ...history, locations, jobs };
      }
      if (selection.sourceId && selection.jobId) {
        // A search can match an earlier site on a job that has since moved.
        // Scope the version before accepting a visit or showing any current files.
        const site = selection.jobSite === null ? "missing" : selection.jobSite ? "id:" + selection.jobSite : "";
        const matching = records.filter(job => job.source_id === selection.jobId)
          .flatMap(job => scopedJob(job, site, selection.earlierCutoff ? "earlier" : "current"));
        if (matching.length !== 1 || (matching[0].earlierOnly && !selection.earlierCutoff)) throw new Error("Imported job unavailable");
        if (selection.earlierVisitId) {
          const visits = matching[0].earlier_appointments?.filter(visit => visit.source_id === selection.earlierVisitId);
          if (!scheduling || visits?.length !== 1 || visits[0].cutoff !== selection.earlierCutoff) {
            throw new Error("Imported appointment unavailable");
          }
        } else if (selection.earlierCutoff && matching[0].earlier?.cutoff !== selection.earlierCutoff) {
          throw new Error("Imported job version unavailable");
        }
        return { ...history, jobs: matching, locations: site ? [] : history.locations };
      }
      return history;
    },
  });
  if (!branch) return <p>Select a branch to view imported service history.</p>;
  const property = savedSite && !history.isFetching && !history.isError && history.data;
  const count = property ? property.unlinked_job_count : undefined;
  const location = property && property.source_location_id;
  function switchView(target?: typeof unlinked) {
    setFilter({ query: "", page: 0, site: "", manifest: "" });
    setUnlinked(target);
  }
  return <section className="my-4 space-y-3 rounded-xl border border-stroke p-4" aria-label="Imported service history">
    {unlinked ? <>
      <p role="status">Customer jobs without location IDs. The source does not establish which property these jobs belong to.</p>
      <Button type="button" variant="outline" onClick={() => switchView()}>Return to saved location history</Button>
    </> : property && location && Number.isSafeInteger(count) && (count ?? 0) > 0 &&
      <Button type="button" variant="outline" onClick={() => switchView({
        owner: property.source_customer_id, location, manifest: property.source_manifest_sha256,
      })}>View customer jobs without location IDs ({count})</Button>}
    {selection.customerId && !saved && !savedSite && <Button type="button" variant="outline" aria-expanded={open} onClick={() => setOpen(!open)}>
      {open ? "Hide" : "View"} imported service history
    </Button>}
    {open && (history.isFetching ? <Spinner label="Loading imported service history" />
      : history.isError || history.data === undefined ?
        <Alert variant="warning" title="Imported service history unavailable"
          action={<Button onClick={() => void history.refetch()}>Retry service history</Button>}>
          {savedSite ? "The imported location link or history could not be verified. Saved records remain available."
            : saved ? "The import or exact job link could not be verified. The saved job remains available."
            : "Check the selected customer and refresh the directory if the source changed."}
        </Alert>
      : history.data === null ? <p>No Housecall Pro history is linked to this customer in this branch.</p>
      : <ServiceList key={history.data.source_manifest_sha256} history={history.data}
          locationId={selection.sourceId ? selection.locationId : undefined}
          singleJob={Boolean(saved || (selection.sourceId && selection.jobId))}
          target={selection.sourceId && selection.jobId ? selection.fileTarget : undefined}
          filter={filter} setFilter={setFilter} scheduling={scheduling} refresh={() => void history.refetch()} />)}
  </section>;
}

type Filter = { query: string; page: number; site: string; manifest: string };
function ServiceList({ locationId, history, scheduling, refresh, filter, setFilter, target, singleJob }: {
  singleJob: boolean;
  target?: FileTarget;
  locationId?: string;
  history: ServiceHistory; scheduling: boolean; refresh: () => void;
  filter: Filter; setFilter: (next: Filter) => void;
}) {
  const [browseFiles, setBrowseFiles] = useState(false);
  const [choice, setChoice] = useState<{ job: ServiceJob; file: JobFile }>();
  const focusJob = useRef<ServiceJob | null>(null);
  const { query } = filter;
  const manifest = history.source_manifest_sha256;
  const site = filter.manifest === manifest ? filter.site : "";
  const unlinked = locationId ? history.jobs.flatMap(job => scopedJob(job, "missing")) : [];
  const reviewingUnlinked = !!locationId && site === "missing";
  const selection = locationId && !reviewingUnlinked ? "id:" + locationId : site;
  const sites = history.jobs.flatMap(job => {
    const previous = job.earlier?.address;
    return [job.address, ...(previous === undefined ? [] : [previous])]
      .map(value => ({ id: value?.source_id, label: address(value) }));
  });
  const terms = historicalSearchText(query).split(/\s+/).filter(Boolean);
  const jobDate = (job: ServiceJob) => (scheduling && (job.service_times?.scheduled_start || job.scheduled_start))
    || job.service_times?.completed_at || job.service_times?.started_at || job.created_at || "";
  const siteJobs = history.jobs.flatMap(job => scopedJob(job, selection))
    .sort((a, b) => (Date.parse(jobDate(b)) || 0) - (Date.parse(jobDate(a)) || 0) || a.source_id.localeCompare(b.source_id));
  const partialFiles = siteJobs.some(job => job.filesMissing);
  const listedFiles = siteJobs.some(job => job.attachments.length);
  const hasFiles = !singleJob && listedFiles;
  const matches = siteJobs.filter(job => {
    const text = historicalSearchText([
      ...historicalLabels(job.tags), ...(scheduling ? historicalLabels(job.assigned_employee_names) : []),
      job.source_id, job.number, job.description, job.status, job.created_at, job.address?.source_id, address(job.address), ...job.notes,
      job.service_times?.on_my_way_at, job.service_times?.started_at, job.service_times?.completed_at,
      ...job.attachments.map(historicalFileText),
      ...(scheduling ? [job.service_times?.scheduled_start ?? job.scheduled_start, job.service_times?.scheduled_end ?? job.scheduled_end] : []),
    ].join(" "));
    const missing = terms.filter(term => !text.includes(term));
    if (!missing.length || (scheduling && job.appointments?.some(visit => {
      const visitText = historicalSearchText([visit.source_id, visit.service_start ?? visit.start, visit.service_end ?? visit.end].join(" "));
      return matchesVisit(terms, missing, visitText);
    }))) return true;
    const prior = job.earlier;
    const oldSite = prior?.address_changed ? prior.address : job.address;
    const shared = [job.source_id, prior?.number_changed ? prior.number : job.number,
      oldSite?.source_id, oldSite && address(oldSite)];
    if (scheduling && job.earlier_appointments?.some(visit => {
      const visitText = historicalSearchText([...shared, visit.source_id, visit.start, visit.end].join(" "));
      return terms.every(term => visitText.includes(term));
    })) return true;
    if (!prior) return false;
    const times = prior.service_times;
    const previous = historicalSearchText([
      ...shared,
      prior.description, prior.status, ...prior.notes,
      times.on_my_way_at, times.started_at, times.completed_at,
      ...(scheduling ? [times.scheduled_start, times.scheduled_end] : []),
    ].join(" "));
    return terms.every(term => previous.includes(term));
  });
  const page = Math.min(filter.page, Math.max(0, Math.ceil(matches.length / 10) - 1));
  const start = page * 10;
  return <>
    <h4 className="font-semibold">Imported service history · HCP ID {history.source_customer_id}</h4>
    <p className="text-sm text-content-muted">Read-only jobs and locations from Housecall Pro. Some historical records may be missing.</p>
    {!!historicalLabels(history.customer_tags).length && <p>Customer tags · {historicalLabels(history.customer_tags).join(", ")}</p>}
    {history.customer_evidence_disposition === "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE" &&
      <Alert variant="warning" title="Current customer profile missing from the import">
        These jobs reference this Housecall Pro customer ID. Confirm contact and location details before using them for new work.
      </Alert>}
    {history.partialRecords && <Alert variant="warning" title="Some imported service records are unavailable"
      action={<Button onClick={refresh}>Retry service records</Button>}>
      Some records were incomplete or had duplicate IDs. Search covers the available records.
    </Alert>}
    {scheduling && !selection && !singleJob && Number.isSafeInteger(history.unlinked_earlier_lookup_count)
      && (history.unlinked_earlier_lookup_count ?? 0) > 0 &&
      <Alert variant="warning" title="Earlier appointment history is incomplete">
        Failed lookups without a verified current job for this customer · {history.unlinked_earlier_lookup_count}
      </Alert>}
    <HeldJobNotice count={history.held_job_count} incomplete={history.incomplete_job_count} />
    <HeldLocationNotice count={history.held_location_count} />
    {history.missing_location_id ? null : history.native_location_id && !singleJob ? <p>Housecall Pro location · {history.source_location_id}</p>
    : locationId ? <div className="space-y-1">
      {reviewingUnlinked
        ? <p role="status">Customer jobs without location IDs. The source does not establish which property these jobs belong to.</p>
        : <p className="font-medium">Matched location · {locationId} · {address(history.locations[0])}</p>}
      {(unlinked.length > 0 || reviewingUnlinked) && <Button type="button" variant="outline"
        onClick={() => setFilter({ query: "", page: 0, site: reviewingUnlinked ? "" : "missing", manifest })}>
        {reviewingUnlinked ? "Return to matched location · " + locationId
          : "View customer jobs without location IDs (" + unlinked.length + ")"}
      </Button>}
    </div> : <HistoricalSiteFilter sites={sites} selection={site}
      select={value => setFilter({ query, page: 0, site: value, manifest })} />}
    {!locationId && history.locations.length > 0 && <details>
      <summary className="cursor-pointer">Imported locations ({history.locations.length})</summary>
      <ul>{history.locations.map((site, i) => <li key={i}>{address(site)}</li>)}</ul>
    </details>}
    {hasFiles && <Button type="button" variant="outline" aria-expanded={browseFiles}
      onClick={() => setBrowseFiles(!browseFiles)}>
      {browseFiles ? "Show files with each job" : "Browse files across jobs"}
    </Button>}
    {browseFiles && hasFiles && <CustomerJobFiles key={site} jobs={siteJobs} history={history}
      describe={job => ({ location: address(job.address), siteId: job.address?.source_id, date: jobDate(job) })}
      showJob={(job, file) => {
        const keepQuery = matches.includes(job);
        const index = (keepQuery ? matches : siteJobs).indexOf(job);
        if (index < 0) return;
        setChoice(file?.source_id ? { job, file } : undefined);
        focusJob.current = job;
        setFilter({ query: keepQuery ? query : "", site, manifest, page: Math.floor(index / 10) });
        setBrowseFiles(false);
      }} />}
    {!partialFiles && !history.attachment_index_unavailable && listedFiles &&
      <Button type="button" variant="ghost" onClick={refresh}>Refresh imported file list</Button>}
    {(history.attachment_index_unavailable || partialFiles) && <Alert variant="warning"
      title={history.attachment_index_unavailable && !listedFiles ? "Imported file list unavailable" : "Some imported file lists are unavailable"}
      action={<Button onClick={refresh}>Retry imported files</Button>}>
      Service records are still available. {listedFiles && "The file search covers only the references shown."}
    </Alert>}
    <Input type="search" aria-label="Find an imported service job" placeholder={scheduling ? "Job, address, date, note, file, tag or technician" : "Job, address, date, note, file or tag"}
      value={query} onChange={event => setFilter({ query: event.target.value, page: 0, site, manifest })} />
    <div className="flex flex-wrap items-center gap-2">
      <span role="status">{matches.length ? `${start + 1}–${Math.min(start + 10, matches.length)} of ${matches.length} imported jobs`
        : terms.length || site ? "No imported jobs match."
        : history.missing_location_id ? "No verified jobs without location IDs."
        : locationId || (history.native_location_id && !singleJob) ? "No verified imported jobs reference this location ID."
        : history.held_job_count || history.partialRecords ? "No verified jobs to display." : "No jobs in this source record."}</span>
      {(query || (site && !locationId)) && <Button type="button" variant="ghost"
        onClick={() => setFilter({ query: "", site: reviewingUnlinked ? "missing" : "", page: 0, manifest })}>Clear imported job filters</Button>}
      {page > 0 && <Button onClick={() => setFilter({ query, site, manifest, page: page - 1 })}>Previous imported jobs</Button>}
      {start + 10 < matches.length && <Button onClick={() => setFilter({ query, site, manifest, page: page + 1 })}>More imported jobs</Button>}
    </div>
    {matches.slice(start, start + 10).map(job => <article key={job.source_id} tabIndex={-1} ref={node => {
      if (node && focusJob.current === job) {
        focusJob.current = null;
        node.focus();
      }
    }} className="space-y-2 break-words border-t border-stroke py-3">
      {job.earlierOnly ? <h5 className="font-medium">Earlier job {job.number || job.source_id}</h5> : <>
      <h5 className="font-medium">Job {job.number || job.source_id} · {job.status || "Status unavailable"}</h5>
      <p>{address(job.address)}</p>
      <JobLocationIdentity id={job.address?.source_id} />
      <p className="text-sm">Created {date(job.created_at)}{job.canceled_at && " · Canceled " + date(job.canceled_at)}
        {job.deleted_at && " · Deleted in source " + date(job.deleted_at)}</p>
      {job.service_times?.on_my_way_at && <p>On my way · {serviceTime(job.service_times.on_my_way_at)}</p>}
      {job.service_times?.started_at && <p>Work started · {serviceTime(job.service_times.started_at)}</p>}
      {job.service_times?.completed_at && <p>Work completed · {serviceTime(job.service_times.completed_at)}</p>}
      {!!historicalLabels(job.tags).length && <p>Job tags · {historicalLabels(job.tags).join(", ")}</p>}
      {scheduling && !!historicalLabels(job.assigned_employee_names).length && <p>Technicians · {historicalLabels(job.assigned_employee_names).join(", ")}</p>}
      {job.description && <p className="whitespace-pre-wrap">{job.description}</p>}
      {job.notes.map((note, i) => <p key={i} className="whitespace-pre-wrap">Job note · {note}</p>)}
      </>}
      {job.incompleteEarlier && <p role="status">Some earlier details are unavailable in this view.</p>}
      {job.earlier && <EarlierServiceRecord prior={job.earlier} scheduling={scheduling} />}
      {scheduling && <>
        {job.scheduled_start && <p>Scheduled {job.service_times?.scheduled_start ? serviceTime(job.service_times.scheduled_start) : date(job.scheduled_start)}
          {job.scheduled_end && " – " + (job.service_times?.scheduled_end ? serviceTime(job.service_times.scheduled_end) : date(job.scheduled_end))}</p>}
        {job.appointments?.map(visit => <p key={visit.source_id}>Appointment {visit.source_id} · {visit.service_start ? serviceTime(visit.service_start) : date(visit.start)}
          {visit.end && " – " + (visit.service_end ? serviceTime(visit.service_end) : date(visit.end))}</p>)}
        {!job.earlierOnly && <CurrentAppointmentNotice job={job} />}
        {job.earlier_lookup_failure && <p role="status" className="text-sm">
          Earlier appointment lookup failed{job.earlier_lookup_failure.retry_failed ? " after a retry" : ""}.
          An appointment may still have existed. Import cutoff {job.earlier_lookup_failure.cutoff}
        </p>}
        {job.earlier_appointments?.map(visit => <div key={visit.source_id} className="border-l-2 border-stroke pl-3 text-sm">
          <p>Earlier appointment {visit.source_id} · {visit.prior_only ? "Earlier import only" : "Earlier version"}</p>
          <p>{visit.start ? serviceTime(visit.start) : "Start unavailable"}{visit.end && " – " + serviceTime(visit.end)}</p>
          <p>Source cutoff {visit.cutoff}</p>
        </div>)}
      </>}
      {!job.earlierOnly && (!browseFiles || !hasFiles) && <ServiceFiles job={job} target={target} terms={terms} history={history}
        choice={choice?.job === job ? choice.file : undefined} />}
    </article>)}
  </>;
}

function CurrentAppointmentNotice({ job }: { job: ServiceJob }) {
  const hasVisits = !!job.appointments?.length;
  switch (job.appointment_evidence) {
    case "RETRY_EXHAUSTED":
      return <p role="status">The current appointment lookup failed after a retry. The schedule may be incomplete.</p>;
    case "RETRIEVAL_FAILED":
      return <p role="status">The current appointment lookup failed. The schedule may be incomplete.</p>;
    case "HELD_INVALID_EVIDENCE":
      return <p role="status">Some current appointment records could not be verified. The schedule may be incomplete.</p>;
    case "EMPTY_SUCCESS":
      if (!hasVisits) return <p>The current lookup returned no appointments.</p>;
      return <p role="status">The appointment list conflicts with the lookup result.</p>;
    default:
      return hasVisits ? null : <p>Current appointment details are unavailable. The schedule is unconfirmed.</p>;
  }
}

function ServiceFiles({ job, target, terms, history, choice }: {
  choice?: JobFile;
  job: ServiceJob; target?: FileTarget; terms: string[]; history: ServiceHistory;
}) {
  const selected = target ? (!history.attachment_index_unavailable ? selectedFile(job, target) : undefined) : choice;
  const changed = target && !selected;
  const files = changed ? job.attachments.filter(file => file?.source_id !== target.id) : job.attachments;
  return <>
    {changed && <p role="status" className="text-sm">The selected file changed or is no longer listed. Refresh the file search to check again.</p>}
    {files.length > 0 && <details open={!!selected}>
      <summary className="cursor-pointer">Job photos and documents ({files.length})</summary>
      <ImportedJobFiles files={files} selected={selected}
        scope={JSON.stringify([history.source_manifest_sha256, history.source_customer_id, job.source_id])}
        terms={terms} jobLabel={job.number || job.source_id} />
    </details>}
  </>;
}

function EarlierServiceRecord({ prior, scheduling }: { prior: EarlierService; scheduling: boolean }) {
  const times = prior.service_times;
  return <section className="space-y-1 border-l-2 border-stroke pl-3 text-sm" aria-label="Earlier job version">
    <h6 className="font-semibold">Earlier job version · Source cutoff {prior.cutoff}</h6>
    {prior.address_changed && <>
      <p>Earlier service address · {address(prior.address ?? null)}</p>
      {prior.address !== undefined && <JobLocationIdentity id={prior.address?.source_id} />}
    </>}
    {prior.number_changed && <p>Earlier job number · {prior.number || "Unavailable"}</p>}
    {prior.status && <p>Earlier status · {prior.status}</p>}
    {prior.description && <p className="whitespace-pre-wrap">{prior.description}</p>}
    {prior.notes.map((note, i) => <p key={i} className="whitespace-pre-wrap">Earlier job note · {note}</p>)}
    {times.on_my_way_at && <p>On my way · {serviceTime(times.on_my_way_at)}</p>}
    {times.started_at && <p>Work started · {serviceTime(times.started_at)}</p>}
    {times.completed_at && <p>Work completed · {serviceTime(times.completed_at)}</p>}
    {scheduling && times.scheduled_start && <p>Scheduled start · {serviceTime(times.scheduled_start)}</p>}
    {scheduling && times.scheduled_end && <p>Scheduled end · {serviceTime(times.scheduled_end)}</p>}
  </section>;
}
