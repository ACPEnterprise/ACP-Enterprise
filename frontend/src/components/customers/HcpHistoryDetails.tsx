import { repeatedPhoneDigits } from "../../types/customers";
import { HistoricalSiteFilter, HeldLocationNotice, JobLocationIdentity } from "./HistoricalSiteFilter";
import { historicalLabels, historicalSearchText, matchesHistoricalSite, matchesVisit } from "./historicalSearchText";
import { serviceTime } from "./serviceTime";
import { hasRecoveredMedia, historicalFileName, historicalFileText, pendingMediaUrl, verifiedDownloadName } from "./recoveredMedia";
import { useEffect, useRef, useState } from "react";
import { apiClient } from "../../api/client";
import type { HcpCustomerSourceHistory } from "../../types/hcpSourceHistory";
import { Alert, Badge, Button, Input } from "../../ui";

function money(cents: number | null | undefined) {
  return typeof cents === "number" && Number.isSafeInteger(cents)
    ? new Intl.NumberFormat(undefined, { style: "currency", currency: "USD" }).format(cents / 100)
    : "Amount unavailable in source evidence";
}

function dateValue(value: string | null | undefined) {
  if (!value) return "Date unavailable in source evidence";
  const dateOnly = value.match(/^\d{4}-\d{2}-\d{2}/)?.[0];
  const date = dateOnly ? new Date(`${dateOnly}T12:00:00`) : new Date(value);
  return Number.isNaN(date.getTime())
    ? "Date unavailable in source evidence"
    : date.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

function appointmentTimestamp(value: string | null | undefined) {
  if (!value) return "Timestamp unavailable in source evidence";
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "Timestamp unavailable in source evidence"
    : new Intl.DateTimeFormat("en-US", {
      timeZone: "UTC",
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
      timeZoneName: "short",
    }).format(date);
}

type EarlierVisit = NonNullable<HcpCustomerSourceHistory["earlier_appointment_versions"]>[number];

function visitSearchText(visit: EarlierVisit | HcpCustomerSourceHistory["appointments"][number]) {
  return historicalSearchText([visit.source_id, visit.service_start ?? visit.scheduled_start,
    visit.service_end ?? visit.scheduled_end].join(" "));
}

function EarlierAppointmentVersion({ appointment }: {
  appointment: EarlierVisit;
}) {
  const disposition = appointment.version_disposition === "EARLIER_CHANGED_VERSION"
    ? "Changed earlier version"
    : "Earlier prior-only appointment";
  return <li>
    <strong>{disposition}</strong> · {appointment.service_start ? serviceTime(appointment.service_start)
      : appointmentTimestamp(appointment.scheduled_start)}
    {appointment.scheduled_end && <> – {appointment.service_end ? serviceTime(appointment.service_end)
      : appointmentTimestamp(appointment.scheduled_end)}</>}
    <span className="block">Source job · {appointment.source_job_id}</span>
    <span className="block">Assigned source employees: {appointment.assigned_employee_source_ids.length ? appointment.assigned_employee_source_ids.join(", ") : "unavailable"}</span>
    <span className="block text-xs text-content-muted">Earlier source cutoff: {appointmentTimestamp(appointment.source_cutoff)} · This separately sealed version is not a current appointment.</span>
    <span className="block break-all text-xs text-content-muted">Original source ID: {appointment.source_id} · Earlier source manifest: {appointment.source_manifest_sha256} · Original source manifest: {appointment.original_source_manifest_sha256} · Response: {appointment.source_response_sha256} · {appointment.authority}</span>
  </li>;
}

type EarlierJob = NonNullable<HcpCustomerSourceHistory["earlier_job_versions"]>[number];

function EarlierJobVersion({ job }: { readonly job: EarlierJob }) {
  const scheduleStart = job.schedule?.scheduled_start ?? job.schedule?.start_time;
  const scheduleEnd = job.schedule?.scheduled_end ?? job.schedule?.end_time;
  const workActivity = [
    ["On my way", job.work_timestamps?.on_my_way_at],
    ["Work started", job.work_timestamps?.started_at],
    ["Work completed", job.work_timestamps?.completed_at],
  ].filter((item): item is [string, string] => typeof item[1] === "string" && item[1].length > 0);
  const lifecycle = [
    ["Job canceled", job.canceled_at],
    ["Job deleted", job.deleted_at],
  ].filter((item): item is [string, string] => typeof item[1] === "string" && item[1].length > 0);
  return (
    <section aria-label={`Earlier source-backed Job version ${job.source_id}`} className="mt-4 rounded-lg border border-stroke bg-surface-subtle p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h6 className="font-medium">{job.version_disposition === "EARLIER_CHANGED_VERSION" ? "Changed earlier Job version" : "Earlier prior-only Job"}</h6>
          <p className="mt-1 text-xs text-content-muted">Earlier source cutoff: {appointmentTimestamp(job.source_cutoff)} · Separately sealed history; not the current Job.</p>
        </div>
        <Badge variant="neutral">{job.status ?? "Earlier status unavailable"}</Badge>
      </div>
      <dl className="mt-3 grid gap-2 text-sm sm:grid-cols-2">
        {job.number !== undefined && <div><dt>Earlier job number</dt><dd>{job.number || "Unavailable"}</dd></div>}
        {job.source_location !== undefined && <div><dt>Earlier service address</dt><dd>
          {embeddedLocationLabel(job.source_location)}
          <JobLocationIdentity id={job.source_location?.source_id} />
        </dd></div>}
        <div><dt className="text-content-muted">Earlier schedule</dt><dd>{scheduleStart ? appointmentTimestamp(scheduleStart) : "Schedule unavailable in earlier source evidence"}{scheduleEnd ? ` – ${appointmentTimestamp(scheduleEnd)}` : ""}</dd></div>
        <div><dt className="text-content-muted">Earlier assigned source employees</dt><dd>{job.assigned_employee_source_ids.length ? job.assigned_employee_source_ids.join(", ") : "Assignment unavailable in earlier source evidence"}</dd></div>
      </dl>
      <p className="mt-3 whitespace-pre-wrap text-sm">{job.description || "Description unavailable in earlier source evidence"}</p>
      {job.notes.length > 0 ? <div className="mt-3"><p className="text-xs font-semibold uppercase tracking-wide text-content-muted">Earlier notes</p><ul className="mt-1 space-y-1 text-sm">{job.notes.map((note, index) => <li key={`${job.source_id}:${note.source_id ?? index}`}>{note.content ?? "Note content unavailable in earlier source evidence"}</li>)}</ul></div> : <p className="mt-3 text-sm text-content-muted">No notes are present in this earlier source version.</p>}
      {workActivity.length > 0 ? <div className="mt-3"><p className="text-xs font-semibold uppercase tracking-wide text-content-muted">Earlier work activity</p><ul className="mt-1 space-y-1 text-sm">{workActivity.map(([label, value]) => <li key={label}><strong>{label}</strong> · {timestampValue(value)} · Earlier HCP source timestamp</li>)}</ul></div> : <p className="mt-3 text-sm text-content-muted">No work activity timestamps are present in this earlier source version.</p>}
      {lifecycle.length > 0 && <div className="mt-3"><p className="text-xs font-semibold uppercase tracking-wide text-content-muted">Earlier source lifecycle</p><ul className="mt-1 space-y-1 text-sm">{lifecycle.map(([label, value]) => <li key={label}><strong>{label}</strong> · {timestampValue(value)} · Earlier HCP source lifecycle timestamp</li>)}</ul></div>}
      <p className="mt-3 break-all text-xs text-content-muted">Original source Job ID: {job.source_id} · Earlier source manifest: {job.source_manifest_sha256} · Original source manifest: {job.original_source_manifest_sha256} · Source body: {job.source_body_sha256} · {job.authority}</p>
    </section>
  );
}

function timestampValue(value: string) {
  const timestamp = new Date(value);
  return Number.isNaN(timestamp.getTime())
    ? `Unparseable source timestamp: ${value}`
    : timestamp.toLocaleString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
}

function jobDate(job: HcpCustomerSourceHistory["jobs"][number]) {
  return job.service_times?.scheduled_start ?? job.service_date ?? job.scheduled_start
    ?? job.service_times?.completed_at ?? job.service_times?.started_at ?? job.created_at ?? "";
}

function locationLabel(
  history: HcpCustomerSourceHistory,
  sourceLocationId: string | null,
) {
  if (!sourceLocationId) return "Held relationship: source Location unavailable";
  const matches = history.locations.filter(item => item.source_id === sourceLocationId);
  const location = matches.length === 1 ? matches[0] : null;
  if (!location) return "Held relationship: source Location unavailable";
  return [location.address, location.address_line_2, location.city, location.state, location.postal_code]
    .filter(Boolean)
    .join(", ");
}

function embeddedLocationLabel(location: {
  source_id: string | null;
  address: string | null;
  address_line_2: string | null;
  city: string | null;
  state: string | null;
  postal_code: string | null;
  authority: "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY";
} | null) {
  return location
    ? [location.address, location.address_line_2, location.city, location.state, location.postal_code]
      .filter(Boolean)
      .join(", ") || "Address unavailable in source evidence"
    : "Held relationship: source Location unavailable";
}

function sourceLocationLabel(
  history: HcpCustomerSourceHistory,
  sourceLocationId: string | null,
  embedded: HcpCustomerSourceHistory["jobs"][number]["source_location"],
) {
  const listed = locationLabel(history, sourceLocationId);
  const snapshot = embeddedLocationLabel(embedded);
  if (
    listed !== "Held relationship: source Location unavailable"
    && snapshot !== "Held relationship: source Location unavailable"
    && listed !== snapshot
  ) {
    return `Held conflicting source locations — Customer location: ${listed}; record snapshot: ${snapshot}`;
  }
  return listed !== "Held relationship: source Location unavailable" ? listed : snapshot;
}

function appointmentRetrievalLabel(
  retrieval: HcpCustomerSourceHistory["jobs"][number]["appointment_retrieval"],
) {
  if (!retrieval) {
    return "No appointment retrieval request is present in source evidence; appointment absence is not confirmed.";
  }
  const requestEvidence = retrieval.request_timestamp
    ? `Request recorded ${timestampValue(retrieval.request_timestamp)}.`
    : "Request timestamp unavailable in source evidence.";
  const responseEvidence = retrieval.response_sha256
    ? "Response evidence digest verified."
    : "Response body evidence unavailable in source evidence.";
  switch (retrieval.disposition) {
    case "AVAILABLE":
      return `Appointment retrieval succeeded; linked source records are shown. ${requestEvidence} ${responseEvidence}`;
    case "EMPTY_SUCCESS":
      return `Appointment retrieval succeeded with zero returned records. ${requestEvidence} ${responseEvidence}`;
    case "RETRIEVAL_FAILED":
      return `Appointment retrieval failed${retrieval.http_status ? ` with HTTP ${retrieval.http_status}` : ""}; appointment absence is not confirmed. ${requestEvidence} ${responseEvidence}`;
    case "RETRY_EXHAUSTED":
      return `Appointment retrieval retry was exhausted${retrieval.http_status ? ` with HTTP ${retrieval.http_status}` : ""}; appointment absence is not confirmed. ${requestEvidence} ${responseEvidence}`;
    case "HELD_INVALID_EVIDENCE":
      return "Appointment retrieval evidence is missing or conflicting and is held; appointment absence is not confirmed.";
    case "NOT_REQUESTED":
      return "No appointment retrieval request is present in source evidence; appointment absence is not confirmed.";
  }
}

function invoiceStatus(
  invoice: HcpCustomerSourceHistory["invoices"][number] | undefined,
) {
  if (!invoice) return "Payment status unavailable in source evidence";
  const sourceStatus = invoice.status?.trim().toLowerCase().replaceAll("_", " ");
  const sourceStatusLabel = invoice.status?.trim()
    ? `Source status: ${invoice.status.trim()}`
    : "Source status unavailable";
  if (sourceStatus === "canceled" || sourceStatus === "cancelled") {
    return "Source status: Canceled";
  }
  if (sourceStatus === "void" || sourceStatus === "voided") {
    return "Source status: Void";
  }
  const succeededPayments = invoice.payments.filter(
    (payment) => payment.status?.trim().toLowerCase() === "succeeded",
  );
  const succeededRefunds = invoice.refunds.filter(
    (refund) => refund.status?.trim().toLowerCase() === "succeeded",
  );
  if (invoice.balance_cents === 0) {
    if (succeededPayments.length === 0) {
      return `${sourceStatusLabel}; no successful payment transaction in source evidence`;
    }
    if (succeededPayments.some((payment) =>
      payment.overlap_disposition !== "HCP_ONLY_SOURCE_EVIDENCE"
      || !Number.isSafeInteger(payment.amount_cents) || payment.amount_cents < 0
    ) || succeededRefunds.some((refund) =>
      !refund.source_id || refund.identity_disposition !== "EXACT_PROVIDER_REFUND_ID"
      || !Number.isSafeInteger(refund.amount_cents) || refund.amount_cents < 0
    )) {
      return `${sourceStatusLabel} · Payment and refund totals require reconciliation`;
    }
    const succeededAmount = succeededPayments.reduce((sum, row) => sum + row.amount_cents, 0);
    const refundedAmount = succeededRefunds.reduce((sum, row) => sum + row.amount_cents, 0);
    if (!Number.isSafeInteger(succeededAmount) || !Number.isSafeInteger(refundedAmount)
      || refundedAmount > succeededAmount) {
      return `${sourceStatusLabel} · Payment and refund totals require reconciliation`;
    }
    if (succeededAmount > 0 && refundedAmount === succeededAmount) {
      return `${sourceStatusLabel}; successful payment evidence is fully refunded`;
    }
    return `${sourceStatusLabel}; successful payment evidence is present`;
  }
  if (typeof invoice.balance_cents === "number" && invoice.balance_cents > 0) {
    return `${sourceStatusLabel}; partially paid or unpaid`;
  }
  return sourceStatusLabel;
}

function collectibleBalance(
  invoice: HcpCustomerSourceHistory["invoices"][number],
) {
  const sourceStatus = invoice.status?.trim().toLowerCase().replaceAll("_", " ");
  if (sourceStatus === "canceled" || sourceStatus === "cancelled") {
    return "Not collectible — canceled in source evidence";
  }
  if (sourceStatus === "void" || sourceStatus === "voided") {
    return "Not collectible — void in source evidence";
  }
  return "Not established by historical source evidence";
}

function paymentNoteDisclosure(
  notes: Array<{ content: string | null }>,
  invoices: HcpCustomerSourceHistory["invoices"],
) {
  // Notes remain source narrative, never transaction evidence.  If any linked
  // Invoice carries a Payment row (including failed or QBO-overlap evidence),
  // claiming that the source contains no Payment record would be contradictory.
  if (invoices.some((invoice) => invoice.payments.length > 0)) return null;
  const note = notes.find((item) => /\b(?:paid|payment|ach|check|card)\b/i.test(item.content ?? ""));
  return note?.content ?? null;
}

type SourceEstimate = HcpCustomerSourceHistory["estimates"][number];

function estimateRelationships(history: HcpCustomerSourceHistory) {
  const optionToEstimate = new Map<string, SourceEstimate>();
  const ambiguousOptionIds = new Set<string>();
  for (const estimate of history.estimates) {
    if (estimate.source_customer_id !== history.source_customer_id) continue;
    for (const option of estimate.options) {
      if (!option.source_id || ambiguousOptionIds.has(option.source_id)) continue;
      if (optionToEstimate.has(option.source_id)) {
        optionToEstimate.delete(option.source_id);
        ambiguousOptionIds.add(option.source_id);
      } else {
        optionToEstimate.set(option.source_id, estimate);
      }
    }
  }

  const byJob = new Map<string, SourceEstimate[]>();
  const heldJobs = new Set<string>();
  const linkedEstimateIds = new Set<string>();
  for (const job of history.jobs) {
    const originalEstimateIds = job.original_estimate_ids ?? [];
    const rawIds = originalEstimateIds.length > 0
      ? originalEstimateIds
      : job.original_estimate_id ? [job.original_estimate_id] : [];
    const optionIds = [...new Set(rawIds.filter(Boolean))];
    const resolved = new Map<string, SourceEstimate>();
    for (const optionId of optionIds) {
      const estimate = optionToEstimate.get(optionId);
      if (
        !estimate ||
        ambiguousOptionIds.has(optionId) ||
        job.source_customer_id !== history.source_customer_id ||
        estimate.source_customer_id !== job.source_customer_id
      ) {
        heldJobs.add(job.source_id);
        continue;
      }
      resolved.set(estimate.source_id, estimate);
      linkedEstimateIds.add(estimate.source_id);
    }
    byJob.set(job.source_id, [...resolved.values()]);
  }
  return { byJob, heldJobs, linkedEstimateIds };
}

function EstimateDetails({ estimate, history, provenance }: { readonly estimate: SourceEstimate; readonly history: HcpCustomerSourceHistory; readonly provenance: string }) {
  const estimateLocation = sourceLocationLabel(
    history,
    estimate.source_location_id,
    estimate.source_location,
  );
  return (
    <div className="mt-2" data-source-estimate-id={estimate.source_id}>
      <p className="text-sm"><strong>{estimate.number ? `Estimate ${estimate.number}` : "Estimate number unavailable"}</strong> · {estimate.status ?? "Status unavailable"}</p>
      <p className="mt-1 text-xs text-content-muted">{provenance} · Original source ID: {estimate.source_id}</p>
      <p className="mt-1 text-sm">Service location: {estimateLocation}</p>
      {estimate.options.length > 0 ? <ul className="mt-1 space-y-2 text-sm">{estimate.options.map((option) => <li key={option.source_id}>{option.name ?? "Line item description unavailable"} · {money(option.amount_cents)}
        {option.status && <span className="block">Option status {option.status}</span>}
        {option.approval_status && <span className="block">Approval {option.approval_status}{option.approval_status_updated_at && <> · {dateValue(option.approval_status_updated_at)}</>}</span>}
        {(option.notes ?? []).length > 0 && <ul className="ml-4 mt-1 space-y-1">{(option.notes ?? []).map((note, index) => <li key={`${estimate.source_id}:${option.source_id}:${note.source_id ?? index}`}><span className="font-medium">Source-backed option note:</span> {note.content}<span className="block break-all text-xs text-content-muted">Estimate {estimate.source_id} · Option {option.source_id} · Note {note.source_id ?? "source identity unavailable"} · {note.authority}</span></li>)}</ul>}</li>)}</ul> : <p className="mt-1 text-sm text-content-muted">No estimate options are present in source evidence.</p>}
    </div>
  );
}

export function RecoveredAttachment({
  attachment,
  scopeIdentity,
}: {
  readonly attachment: HcpCustomerSourceHistory["jobs"][number]["attachments"][number];
  readonly scopeIdentity: string;
}) {
  const host = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(() => typeof IntersectionObserver === "undefined");
  const [loaded, setLoaded] = useState<{ version: string; objectUrl: string; downloadName: string } | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [failedPreview, setFailedPreview] = useState<string>();
  const [failedVersion, setFailedVersion] = useState<string | null>(null);
  const pending = pendingMediaUrl(attachment);
  const requestUrl = pending || attachment.view_url;
  const verificationKey = attachment.verification_key;
  const version = JSON.stringify({
    verificationKey,
    scopeIdentity,
    attempt,
    sourceId: attachment.source_id,
    viewUrl: attachment.view_url,
    fileType: attachment.file_type,
    fileName: attachment.file_name,
    contentSha256: attachment.content_sha256,
    sizeBytes: attachment.size_bytes,
    status: attachment.status,
    bodyAvailable: attachment.body_available,
    conflictReason: attachment.conflict_reason,
  });
  const expectedDigest = attachment.content_sha256;
  const expectedSize = attachment.size_bytes;
  const validEvidence = !!pending || hasRecoveredMedia(attachment);
  const mediaType = typeof attachment.file_type === "string" ? attachment.file_type.trim().toLowerCase() : "";
  const image = ["image/jpeg", "image/png", "image/gif", "image/webp"].includes(mediaType);
  const preview = image || mediaType === "application/pdf";
  const fileName = historicalFileName(attachment);
  const objectUrl = validEvidence && loaded?.version === version ? loaded.objectUrl : null;
  const error = !validEvidence || failedVersion === version;

  useEffect(() => {
    const node = host.current;
    if (!node || !requestUrl) return;
    if (typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(([entry]) => {
      setVisible(entry.isIntersecting);
      if (!entry.isIntersecting) setLoaded(null);
    }, { rootMargin: "240px" });
    observer.observe(node);
    return () => observer.disconnect();
  }, [requestUrl]);

  useEffect(() => {
    if (!visible || !requestUrl || (pending && !attempt)) return;
    if (!validEvidence || typeof expectedDigest !== "string" || typeof expectedSize !== "number") return;
    const controller = new AbortController();
    let disposed = false;
    let createdObjectUrl: string | null = null;
    void apiClient.get<Blob>(requestUrl, {
      responseType: "blob", signal: controller.signal, timeout: 90000,
      ...(verificationKey ? { params: { verification_key: verificationKey } } : {}),
    })
      .then(async (response) => {
        if (disposed) return;
        const body = response.data;
        if (body.size !== expectedSize || !globalThis.crypto?.subtle) {
          throw new Error("Recovered media body does not match source evidence");
        }
        const buffer = await body.arrayBuffer();
        const digestBuffer = await globalThis.crypto.subtle.digest("SHA-256", buffer);
        const actualDigest = Array.from(new Uint8Array(digestBuffer))
          .map((value) => value.toString(16).padStart(2, "0"))
          .join("");
        if (actualDigest !== expectedDigest) {
          throw new Error("Recovered media body does not match source evidence");
        }
        if (disposed) return;
        const safeType = preview ? mediaType : "application/octet-stream";
        createdObjectUrl = URL.createObjectURL(
          body.type === safeType ? body : body.slice(0, body.size, safeType),
        );
        if (disposed) {
          URL.revokeObjectURL(createdObjectUrl);
          createdObjectUrl = null;
          return;
        }
        setLoaded({ version, objectUrl: createdObjectUrl, downloadName: verifiedDownloadName(fileName, mediaType, buffer) });
      })
      .catch(() => {
        if (!disposed) setFailedVersion(version);
      });
    return () => {
      disposed = true;
      controller.abort();
      if (createdObjectUrl) URL.revokeObjectURL(createdObjectUrl);
    };
  }, [
    requestUrl, pending, attempt, verificationKey,
    expectedDigest,
    expectedSize,
    mediaType,
    fileName,
    preview,
    validEvidence,
    version,
    visible,
  ]);

  const downloadName = loaded?.version === version ? loaded.downloadName : fileName;
  const download = () => {
    if (!objectUrl) return;
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = downloadName;
    link.click();
  };
  return (
    <div ref={host} className="min-w-0 rounded-lg border border-stroke bg-surface-subtle p-2">
      {pending && !attempt ? (
        <button type="button" className="min-h-11 break-all p-2 text-left text-action-primary underline"
          onClick={() => setAttempt(1)}>Verify and open {fileName}</button>
      ) : objectUrl ? (
        <>
          {image && failedPreview === objectUrl ? <p role="status">Preview unavailable. Download the verified photo below.</p> : preview && <a className="block text-action-primary underline" href={objectUrl} target="_blank" rel="noreferrer">
            {image ? <img onError={() => setFailedPreview(objectUrl)} className="aspect-[4/3] w-full rounded-md object-cover" src={objectUrl} alt={fileName} /> : <span className="block p-2">Open {fileName}</span>}
          </a>}
          <button type="button" onClick={download} className="mt-1 min-h-11 w-full truncate text-left text-sm text-action-primary underline">
            Download {downloadName}
          </button>
        </>
      ) : error ? (
        <>
          <p className="break-all p-2 text-sm text-status-danger">{fileName} could not be opened in this authenticated session.{pending && " Refresh the imported file list if the record changed."}</p>
          {validEvidence && <button type="button" className="min-h-11 break-all text-action-primary underline"
            onClick={() => setAttempt(value => value + 1)}>Retry {fileName}</button>}
        </>
      ) : (
        <div className={image ? "pb-11" : "min-h-20"}>
          <p className={`break-all p-2 text-sm text-content-muted ${image ? "aspect-[4/3]" : ""}`}>
            {fileName} · {visible ? "Loading recovered media…" : "Preview pending"}
          </p>
        </div>
      )}
      {attachment.conflict_reason && <span className="text-xs text-content-muted"> · {attachment.conflict_reason}</span>}
    </div>
  );
}

type JobFile = HcpCustomerSourceHistory["jobs"][number]["attachments"][number];
const filesPerPage = 8;

function HistoricalFile({ file, scope }: { file: JobFile; scope: string }) {
  if (file?.conflict_reason === "attachment_relationship_held") {
    return <p className="text-sm">File details withheld while the source records are reconciled.</p>;
  }
  if (!file?.source_id) return <p>File reference unavailable for this job.</p>;
  if (pendingMediaUrl(file) || (file.body_available && file.view_url)) {
    return <RecoveredAttachment key={JSON.stringify([scope, file.source_id, file.verification_key])} attachment={file} scopeIdentity={scope} />;
  }
  return <div className="min-w-0 rounded-lg border border-stroke bg-surface-subtle p-2">
    <span className="block break-all text-sm">{historicalFileName(file)} · {file.status ?? "Unavailable"}</span>
    {file.conflict_reason && <span className="text-xs text-content-muted"> · {file.conflict_reason}</span>}
  </div>;
}

type HistoryJob = HcpCustomerSourceHistory["jobs"][number];

export function CustomerJobFiles<T extends Pick<HistoryJob, "source_id" | "number" | "attachments">>({
  jobs, history, describe, showJob,
}: {
  jobs: T[];
  history: Pick<HcpCustomerSourceHistory, "source_manifest_sha256" | "source_customer_id">;
  describe: (job: T) => { location: string; siteId?: string | null; date: string };
  showJob: (job: T, file: JobFile) => void;
}) {
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState("all");
  const [page, setPage] = useState(0);
  const words = historicalSearchText(query).split(/\s+/).filter(Boolean);
  const matches = jobs.flatMap(job => {
    if (!job.attachments?.length) return [];
    const { location, siteId, date } = describe(job);
    return job.attachments.flatMap((file, index) => {
      const text = historicalSearchText([job.source_id, job.number, siteId, location, date, historicalFileText(file)].join(" "));
      if (!words.every(word => text.includes(word))) return [];
      const media = typeof file?.file_type === "string" ? file.file_type.split(";")[0].trim().toLowerCase() : "";
      const photo = media.startsWith("image/") || ((!media || media === "application/octet-stream")
        && /\.(jpe?g|png|gif|webp|heic|heif|tiff?)$/i.test(file?.source_id ? historicalFileName(file) : ""));
      if (!file?.source_id && (kind === "photos" || kind === "documents")) return [];
      if ((kind === "photos" && !photo) || (kind === "documents" && photo)) return [];
      const available = !!file && (hasRecoveredMedia(file) || !!pendingMediaUrl(file));
      if ((kind === "available" && !available) || (kind === "missing" && available)) return [];
      return [{ file, index, job, location, siteId, date }];
    });
  });
  const last = Math.max(0, Math.ceil(matches.length / filesPerPage) - 1);
  const current = Math.min(page, last);
  const start = current * filesPerPage;
  return <section className="mt-3 space-y-3" aria-label="Files across historical jobs">
    <div className="flex flex-wrap items-center gap-2">
      <Input type="search" aria-label="Search historical files" placeholder="File, job number, address, date or source ID"
        value={query} onChange={event => { setQuery(event.target.value); setPage(0); }} />
      <select aria-label="Historical file filter" className="min-h-11 rounded-lg border border-stroke bg-surface px-3"
        value={kind} onChange={event => { setKind(event.target.value); setPage(0); }}>
        <option value="all">All files</option>
        <option value="photos">Photos</option>
        <option value="documents">Documents and other files</option>
        <option value="available">Available for verification</option>
        <option value="missing">Unavailable or held</option>
      </select>
      {(query || kind !== "all") && <Button type="button" variant="ghost"
        onClick={() => { setQuery(""); setKind("all"); setPage(0); }}>Clear file filters</Button>}
    </div>
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <span role="status">{matches.length
        ? `${start + 1}–${Math.min(start + filesPerPage, matches.length)} of ${matches.length} historical files`
        : "No matching historical files"}</span>
      {last > 0 && <>
        <Button type="button" variant="outline" disabled={!current} onClick={() => setPage(current - 1)}>Previous historical files</Button>
        <Button type="button" variant="outline" disabled={current === last} onClick={() => setPage(current + 1)}>More historical files</Button>
      </>}
    </div>
    <div className="grid gap-3 sm:grid-cols-2">
      {matches.slice(start, start + filesPerPage).map(({ file, index, job, location, siteId, date }) => {
        const scope = JSON.stringify([history.source_manifest_sha256, history.source_customer_id, job.source_id]);
        return <div key={JSON.stringify([scope, file?.source_id, index])} className="min-w-0 space-y-1">
          <button type="button" className="min-h-11 text-sm font-medium text-action-primary underline"
            onClick={() => showJob(job, file)}>View job {job.number || job.source_id}</button>
          <p className="break-words text-sm text-content-muted">{dateValue(date)} · {location}</p>
          <JobLocationIdentity id={siteId} />
          <HistoricalFile file={file} scope={scope} />
        </div>;
      })}
    </div>
  </section>;
}

export function HeldJobNotice({ count, incomplete }: { count?: number; incomplete?: number }) {
  return <>
    {!!incomplete && Number.isSafeInteger(incomplete) && incomplete > 0 &&
      <p role="status">{incomplete === 1 ? "One imported job has" : incomplete + " imported jobs have"} incomplete notes or assignment records. Verified details remain available.</p>}
    <DisputedJobs count={count} />
  </>;
}

function DisputedJobs({ count }: { count?: number }) {
  if (!count || !Number.isSafeInteger(count) || count < 1) return null;
  return <Alert variant="warning" title="Imported jobs need reconciliation">
    {count === 1 ? "One job is" : `${count} jobs are`} withheld because the source records disagree or lack identifying information.
    Related visits and files are withheld too. Counts below cover available records.
  </Alert>;
}

export function ImportedJobFiles({ files, scope, jobLabel, terms, selected }: {
  selected?: JobFile;
  files: JobFile[];
  scope: string;
  jobLabel: string;
  terms: string[];
}) {
  const filter = JSON.stringify([scope, terms]);
  const [position, setPosition] = useState({ filter, query: "", page: 0 });
  // A new job search should reveal its matches even after a narrower file search.
  if (position.filter !== filter) setPosition({ filter, query: "", page: 0 });
  const { query } = position;
  const words = historicalSearchText(query).split(/\s+/).filter(Boolean);
  const matches = files.map((file, index) => {
    const text = historicalFileText(file);
    const score = selected && file === selected ? terms.length + 1 : terms.filter(term => text.includes(term)).length;
    return { file, index, text, score };
  }).filter(item => words.every(word => item.text.includes(word)))
    .sort((left, right) => right.score - left.score);
  const last = Math.max(0, Math.ceil(matches.length / filesPerPage) - 1);
  const page = Math.min(position.page, last);
  const start = page * filesPerPage;
  return <>
    {(files.length > filesPerPage || query) && <div className="mt-2 space-y-2">
      <Input type="search" aria-label={`Filter files for job ${jobLabel}`} placeholder="File name, type or source ID"
        value={query} onChange={event => setPosition({ filter, query: event.target.value, page: 0 })} />
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span role="status">{matches.length ? `${start + 1}–${Math.min(start + filesPerPage, matches.length)} of ${matches.length} files` : "No matching files"}</span>
        {last > 0 && <>
          <Button type="button" variant="outline" disabled={!page}
            onClick={() => setPosition({ filter, query, page: page - 1 })}>Previous job files</Button>
          <Button type="button" variant="outline" disabled={page === last}
            onClick={() => setPosition({ filter, query, page: page + 1 })}>More job files</Button>
        </>}
        {query && <Button type="button" variant="ghost" onClick={() => setPosition({ filter, query: "", page: 0 })}>Clear job file search</Button>}
      </div>
    </div>}
    <div className="mt-2 grid gap-3 sm:grid-cols-2">
      {matches.slice(start, start + filesPerPage).map(({ file, index }) => {
        const key = JSON.stringify([file?.source_id, index]);
        return selected && selected === file
          ? <div key={key} className="min-w-0 rounded-lg border-2 border-action-primary p-2">
            <p className="break-all text-sm font-medium">Selected file · {file.source_id}</p>
            <HistoricalFile file={file} scope={scope} />
          </div>
          : <HistoricalFile file={file} scope={scope} key={key} />;
      })}
    </div>
  </>;
}

function HistoricalInvoice({ invoice, archived = false }: {
  readonly invoice: HcpCustomerSourceHistory["invoices"][number];
  readonly archived?: boolean;
}) {
  return (
    <div className="mt-2 border-b border-stroke pb-2 last:border-b-0"><p className="text-sm"><strong>Invoice {invoice.number ?? "number unavailable"}</strong> · {dateValue(invoice.invoice_date)} · {invoiceStatus(invoice)}</p><p className="mt-1 text-sm">Invoice total {money(invoice.amount_cents)}</p><p className="mt-1 text-sm">Historical source due: {money(invoice.balance_cents)}</p>{!archived && <p className="mt-1 text-sm">Collectible balance: {collectibleBalance(invoice)}</p>}{(invoice.line_items ?? []).length > 0 && <ul className="mt-2 space-y-1 text-sm">{invoice.line_items.map((line) => <li key={line.source_evidence_identity}>{line.description ?? "Line item description unavailable"}<span className="block">Source item amount: {money(line.source_amount_cents)}</span><span className="block">Invoiced amount: {money(line.invoiced_amount_cents)}</span><span className="block">Source item total: {money(line.source_total_cents)}</span><span className="block break-all text-xs text-content-muted">Source item ID: {line.source_id ?? "source identity unavailable"} · Invoice {line.source_invoice_id} · Job {line.source_job_id}</span></li>)}</ul>}{invoice.payments.length > 0 ? <ul className="mt-2 space-y-1 text-sm">{invoice.payments.map((payment) => <li key={payment.source_id}>Payment {payment.source_id} · {dateValue(payment.date)} · {money(payment.amount_cents)} · Source status: {payment.status} · {payment.overlap_disposition} · {payment.authority}
                        {payment.payment_method && <span className="block">Method {payment.payment_method}</span>}
                        {payment.surcharge_cents != null && <span className="block">Payment surcharge {money(payment.surcharge_cents)}</span>}
                        {payment.source_note && <span className="block">Source-backed payment note: {payment.source_note.content} · {payment.source_note.authority} · This note is not transaction authority.</span>}</li>)}</ul> : <p className="mt-2 text-sm text-content-muted">No payment records in source evidence.</p>}{invoice.refunds.length > 0 ? <ul className="mt-2 space-y-1 text-sm">{invoice.refunds.map((refund, index) => <li key={refund.source_id ?? refund.source_evidence_identity ?? `${invoice.source_id}-refund-${index}`}>Refund {refund.source_id ?? "source identity unavailable"} · {dateValue(refund.date)} · {money(refund.amount_cents)} · Source status: {refund.status} · {refund.identity_disposition} · {refund.authority} · Historical refund evidence; not an accounting posting.
                        {refund.source_payment_id && <span className="block">Original payment {refund.source_payment_id}</span>}
                        {refund.payment_method && <span className="block">Method {refund.payment_method}</span>}
                        {refund.surcharge_cents != null && <span className="block">Refund surcharge {money(refund.surcharge_cents)}</span>}
                        {refund.tip_cents != null && <span className="block">Refund tip {money(refund.tip_cents)}</span>}
                      </li>)}</ul> : <p className="mt-2 text-sm text-content-muted">No refund records in source evidence.</p>}</div>
  );
}

function HistoryContact({ contact, sourceCustomerId, cutoff }: {
  readonly contact: NonNullable<HcpCustomerSourceHistory["historical_contact"]>;
  readonly sourceCustomerId: string;
  readonly cutoff?: string;
}) {
  const company = contact?.company ?? contact?.company_name;
  const phones = [contact.mobile_number, contact.home_number, contact.work_number, contact.phone];
  const person = [contact?.first_name, contact?.last_name].filter(Boolean).join(" ");
  return (
        <section aria-label={cutoff ? "Earlier contact details" : "Historical customer contact"} className="mt-4 rounded-lg border border-stroke bg-surface p-3">
          {cutoff && <p className="text-sm text-content-muted">Earlier contact details as of {cutoff}. For historical lookup only.</p>}
          <h5 className="font-medium">{contact.display_name}</h5>
          {!contact.email && !phones.some(Boolean) && <p className="text-sm text-status-warning">
            No phone or email appears in this customer snapshot.
          </p>}
          {phones.some(repeatedPhoneDigits) && <p className="text-sm text-status-warning">
            Confirm the repeated-digit phone number before use.
          </p>}
          <dl className="mt-2 grid gap-2 text-sm sm:grid-cols-2 lg:grid-cols-3">
            {[
              ["Contact", person !== contact.display_name && person],
              ["Company", company !== contact.display_name && company],
              ["Customer number", contact.customer_number],
              ["Email", contact.email],
              ["Mobile", contact.mobile_number],
              ["Home", contact.home_number],
              ["Work", contact.work_number],
              ["Phone", contact.phone],
              ["Source customer ID", sourceCustomerId],
            ].map(([label, value]) => value ? (
              <div key={String(label)} className="min-w-0">
                <dt className="text-xs text-content-muted">{label}</dt>
                <dd className="break-words">{value}</dd>
              </div>
            ) : null)}
          </dl>
        </section>
  );
}

export function HcpHistoryDetails({
  history,
  compact = false,
  retryFiles,
  refreshing = false,
}: {
  readonly history: HcpCustomerSourceHistory;
  readonly compact?: boolean;
  readonly retryFiles?: () => void;
  readonly refreshing?: boolean;
}) {
  const [filter, setFilter] = useState("");
  const [locationFilter, setLocationFilter] = useState("");
  const [browseFiles, setBrowseFiles] = useState(false);
  const focusJob = useRef<string | null>(null);
  const [galleryChoice, setGalleryChoice] = useState<{ job: HistoryJob; file: JobFile }>();
  const belongsToCustomer = (row: { source_customer_id: string }) =>
    Boolean(history.source_customer_id) && row.source_customer_id === history.source_customer_id;
  const jobs = history.jobs.filter(belongsToCustomer).sort((left, right) =>
    jobDate(right).localeCompare(jobDate(left)),
  );
  const heldAttempts = history.held_appointment_attempts?.filter(belongsToCustomer);
  const hasFiles = jobs.some(job => job.attachments?.length);
  const filesUnavailable = history.attachment_index_unavailable || jobs.some(job =>
    job.attachments?.some(file => !file?.source_id || (!hasRecoveredMedia(file) && !pendingMediaUrl(file))),
  );
  const priorJobs = (history.earlier_job_versions ?? []).filter(belongsToCustomer);
  const priorAppointments = (history.earlier_appointment_versions ?? []).filter(belongsToCustomer);
  const priorEstimates = history.earlier_estimate_versions?.filter(
    (version) => version.source_customer_id === history.source_customer_id,
  );
  const priorInvoices = history.earlier_invoice_versions?.filter(
    (version) => version.source_customer_id === history.source_customer_id,
  );
  const estimateLinks = estimateRelationships(history);
  const customerOnlyEstimates = history.estimates.filter(
    (estimate) => estimate.source_customer_id === history.source_customer_id
      && !estimateLinks.linkedEstimateIds.has(estimate.source_id),
  );
  const heldEstimates = history.estimates.filter(
    (estimate) => !estimate.source_customer_id
      || estimate.source_customer_id !== history.source_customer_id,
  );
  const invoicesByJob = new Map<string, typeof history.invoices>();
  for (const invoice of history.invoices) {
    const existing = invoicesByJob.get(invoice.source_job_id) ?? [];
    existing.push(invoice);
    invoicesByJob.set(invoice.source_job_id, existing);
  }

  // Resolve ownership and relationships against the full history before
  // filtering. A hidden job must never turn its children into orphan records.
  const terms = historicalSearchText(filter).split(/\s+/).filter(Boolean);
  // Historical addresses may be shared or corrected. Match the provider identity only.
  const sites = jobs.map(job => ({
    id: job.source_location_id,
    label: sourceLocationLabel(history, job.source_location_id, job.source_location),
  }));
  const currentById = new Map(jobs.map(job => [job.source_id, job]));
  const earlierAtSite = priorJobs.filter(prior => {
    const current = currentById.get(prior.source_id);
    const snapshot = prior.source_location === undefined ? current?.source_location : prior.source_location;
    const id = prior.source_location === undefined ? current?.source_location_id : snapshot?.source_id;
    if (prior.source_location !== undefined) sites.push({ id: id ?? null, label: embeddedLocationLabel(snapshot ?? null) });
    return matchesHistoricalSite(locationFilter, id);
  });
  const priorById = new Map(priorJobs.map(job => [job.source_id, job]));
  const pairedJob = (visit: EarlierVisit) => {
    const prior = priorById.get(visit.source_job_id);
    return prior && prior.source_cutoff === visit.source_cutoff
      && prior.original_source_manifest_sha256 === visit.original_source_manifest_sha256
      && prior.active_source_manifest_sha256 === visit.active_source_manifest_sha256 ? prior : undefined;
  };
  const visitMatches = priorAppointments.filter(visit => {
    const prior = pairedJob(visit);
    const current = currentById.get(visit.source_job_id);
    const unpaired = !prior && priorById.has(visit.source_job_id);
    const snapshot = prior?.source_location === undefined ? current?.source_location : prior.source_location;
    const id = prior?.source_location === undefined ? current?.source_location_id : snapshot?.source_id;
    if (locationFilter && (unpaired || (!prior && !current) || !matchesHistoricalSite(locationFilter, id))) return false;
    const identity = unpaired ? [] : [prior?.number === undefined ? current?.number : prior.number,
      id, snapshot && embeddedLocationLabel(snapshot)];
    const text = historicalSearchText([visit.source_job_id, ...identity, visitSearchText(visit)].join(" "));
    return terms.every(term => text.includes(term));
  });
  const earlierMatches = earlierAtSite.filter(prior => {
    const current = currentById.get(prior.source_id);
    const snapshot = prior.source_location === undefined ? current?.source_location : prior.source_location;
    const text = historicalSearchText([
      prior.source_id, prior.number === undefined ? current?.number : prior.number,
      snapshot?.source_id, snapshot && embeddedLocationLabel(snapshot), prior.status, prior.description,
      ...(prior.notes ?? []).map(note => note.content), ...Object.values(prior.work_timestamps ?? {}),
      ...Object.values(prior.schedule ?? {}),
    ].join(" "));
    return terms.every(term => text.includes(term)) || visitMatches.some(visit => pairedJob(visit) === prior);
  });
  const siteJobs = jobs.filter(job => matchesHistoricalSite(locationFilter, job.source_location_id));
  const matchingJobs = terms.length === 0 ? siteJobs : siteJobs.filter(job => {
    const text = historicalSearchText([
      ...historicalLabels(job.assigned_employee_names), ...historicalLabels(job.tags),
      job.number, job.source_id, job.source_location_id, jobDate(job), job.description, job.status,
      ...Object.values(job.service_times ?? {}),
      sourceLocationLabel(history, job.source_location_id, job.source_location),
      ...(job.notes ?? []).map(note => note.content),
      ...(job.attachments ?? []).map(historicalFileText),
      ...(invoicesByJob.get(job.source_id) ?? []).map(invoice => invoice.number),
      ...(estimateLinks.byJob.get(job.source_id) ?? []).map(estimate => estimate.number),
    ].join(" "));
    const missing = terms.filter(term => !text.includes(term));
    if (!missing.length) return true;
    return history.appointments.some(visit => {
      if (visit.source_job_id !== job.source_id) return false;
      const visitText = visitSearchText(visit);
      return matchesVisit(terms, missing, visitText);
    });
  });

  const visibleCurrent = new Set(matchingJobs.map(job => job.source_id));
  const earlierOnlyMatches = earlierMatches.filter(prior =>
    currentById.has(prior.source_id) && !visibleCurrent.has(prior.source_id));
  const standaloneVisits = visitMatches.filter(visit => currentById.has(visit.source_job_id)
    && !visibleCurrent.has(visit.source_job_id) && !pairedJob(visit));
  const currentJobButton = (id: string) => {
    const job = currentById.get(id);
    if (!job) return null;
    return <Button type="button" variant="outline" onClick={() => {
      focusJob.current = id;
      setLocationFilter("");
      setFilter(id);
      setBrowseFiles(false);
    }}>Show current job {job.number || id}</Button>;
  };
  const contact = history.customer_evidence_disposition === "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE"
    ? null : history.historical_contact;
  return (
    <section aria-label="Historical customer journey" className="mt-4 rounded-xl border-2 border-[#c01529] bg-surface-subtle p-4 sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h4 className="font-semibold">Service history</h4>
          <p className="mt-1 text-xs text-content-muted">
            Available source-backed history, newest service date first. Retrieval gaps and held evidence are shown per record. Historical records are read-only.
          </p>
        </div>
        <Badge variant="information">SOURCE BACKED</Badge>
      </div>

      {!!historicalLabels(history.customer_tags).length && <p>Customer tags · {historicalLabels(history.customer_tags).join(", ")}</p>}
      <HeldJobNotice count={history.held_job_count} incomplete={history.incomplete_job_count} />
      {Boolean(history.held_estimate_count) && <p role="status" className="text-sm">
        {history.held_estimate_count === 1 ? "One historical estimate is" : `${history.held_estimate_count} historical estimates are`} withheld for reconciliation. Other records remain available.
      </p>}
      <HeldLocationNotice count={history.held_location_count} />
      <HistoricalSiteFilter sites={sites} selection={locationFilter} select={setLocationFilter} />
      {hasFiles && <Button type="button" variant="outline" aria-expanded={browseFiles}
        onClick={() => setBrowseFiles(!browseFiles)}>
        {browseFiles ? "Show files with each job" : "Browse files across jobs"}
      </Button>}
      {browseFiles && hasFiles && <CustomerJobFiles jobs={siteJobs} history={history}
        describe={job => ({
          location: sourceLocationLabel(history, job.source_location_id, job.source_location),
          siteId: job.source_location_id, date: jobDate(job),
        })}
        key={JSON.stringify([history.source_customer_id, history.source_manifest_sha256, locationFilter])}
        showJob={(parent, file) => {
          const id = parent.source_id;
          setGalleryChoice(file?.source_id ? { job: parent, file } : undefined);
          focusJob.current = id;
          if (!matchingJobs.some(job => job.source_id === id)) setFilter("");
          setBrowseFiles(false);
        }} />}

      {hasFiles && !filesUnavailable && retryFiles && (
        <Button type="button" variant="ghost" disabled={refreshing} onClick={retryFiles}>
          {refreshing ? "Refreshing imported files…" : "Refresh imported file list"}
        </Button>
      )}
      {filesUnavailable && (
        <Alert variant="warning" title="Some imported files are unavailable" action={retryFiles && (
          <Button type="button" disabled={refreshing} onClick={retryFiles}>
            {refreshing ? "Checking historical files…" : history.attachment_index_unavailable ? "Retry imported files" : "Recheck file availability"}
          </Button>
        )}>
          {history.attachment_index_unavailable
            ? "The imported file list could not be verified. Service history remains available."
            : "Only verified files can be opened. Other service records remain available."}
        </Alert>
      )}

      {history.customer_evidence_disposition === "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE" && (
        <div className="mt-3 rounded-md bg-status-warning/10 p-3 text-sm text-status-warning">
          <p>Source evidence references this Customer through {(history.customer_reference_domains ?? []).join(" and ") || "child records"}, but the current Customer payload is unavailable. Earlier Customer details are not substituted as current truth.</p>
          {history.earlier_customer_snapshot && <p className="mt-2 text-content-muted">HCP source-backed earlier snapshot ({history.earlier_customer_snapshot.acquisition_cutoff}): {history.earlier_customer_snapshot.display_name}. This separately sealed historical metadata is shown for discovery only.</p>}
        </div>
      )}

      {contact && <HistoryContact contact={contact} sourceCustomerId={history.source_customer_id} />}
      {history.earlier_customer_snapshot && history.earlier_contact && (
        <HistoryContact contact={history.earlier_contact} sourceCustomerId={history.source_customer_id}
          cutoff={history.earlier_customer_snapshot.acquisition_cutoff} />
      )}

      {!!history.earlier_customer_snapshot?.addresses.length && (
        <section aria-label="Earlier customer addresses" className="mt-4 rounded-lg border border-stroke p-3">
          <h5 className="font-medium">Earlier customer addresses</h5>
          <p className="text-xs text-content-muted">
            Recorded at {history.earlier_customer_snapshot.acquisition_cutoff}. Confirm the current service location before scheduling.
          </p>
          <ul className="mt-2 space-y-1 text-sm">
            {history.earlier_customer_snapshot.addresses.map((address, index) => (
              <li key={index}>
                {[address.street || address.address, address.street_line_2, address.city, address.state, address.zip || address.postal_code]
                  .filter(Boolean).join(", ") || "Address details unavailable"}
              </li>
            ))}
          </ul>
        </section>
      )}

      {!!heldAttempts?.length && (
        <section aria-label="Earlier appointment lookup gaps" className="mt-4 rounded-lg border border-status-warning p-3">
          <h5 className="font-medium">Earlier appointment history is incomplete</h5>
          <p className="text-sm">The earlier lookup failed. An appointment may still have existed. The original request time is unavailable.</p>
          <ul className="mt-2 text-sm">
            {heldAttempts.map((attempt) => (
              <li key={attempt.source_job_id}>Job {attempt.source_job_id} · {dateValue(attempt.source_cutoff)} acquisition · {attempt.retry_response_sha256 ? "Retry returned HTTP 400" : "HTTP 400"}</li>
            ))}
          </ul>
        </section>
      )}

      {history.customer_note && belongsToCustomer(history.customer_note) && (
        <section aria-label="Source-backed customer note" className="mt-4 rounded-lg border border-stroke bg-surface p-3">
          <h5 className="font-medium">Customer note</h5>
          <p className="mt-1 whitespace-pre-wrap text-sm">{history.customer_note.content}</p>
          <p className="mt-1 text-xs text-content-muted">Source-backed Customer note · {history.customer_note.authority} · Original source Customer ID: {history.customer_note.source_customer_id} · Source manifest: {history.customer_note.source_manifest_sha256}{history.customer_note.source_cutoff ? ` · Source cutoff: ${history.customer_note.source_cutoff}` : " · Source cutoff unavailable"}</p>
        </section>
      )}

      <dl className="mt-4 grid grid-cols-2 gap-3 text-sm sm:grid-cols-3 lg:grid-cols-6">
        <div><dt className="text-content-muted">Locations</dt><dd className="font-semibold">{history.counts.locations}</dd></div>
        <div><dt className="text-content-muted">Jobs</dt><dd className="font-semibold">{history.counts.jobs}</dd></div>
        <div><dt className="text-content-muted">Appointments</dt><dd className="font-semibold">{history.counts.appointments}</dd></div>
        <div><dt className="text-content-muted">Estimates</dt><dd className="font-semibold">{history.counts.estimates}</dd></div>
        <div><dt className="text-content-muted">Invoices</dt><dd className="font-semibold">{history.counts.invoices}</dd></div>
        <div><dt className="text-content-muted">Payments</dt><dd className="font-semibold">{history.counts.payments}</dd></div>
        <div><dt className="text-content-muted">Refunds</dt><dd className="font-semibold">{history.counts.refunds}</dd></div>
      </dl>

      {!compact && (
        <div className="mt-5 grid gap-3 sm:grid-cols-2">
          {history.locations.map((location) => (
            <div className="rounded-lg border border-stroke bg-surface p-3" key={location.source_id}>
              <p className="font-medium">{location.address ?? "Address unavailable in source evidence"}</p>
              {location.address_line_2 ? <p className="text-sm">{location.address_line_2}</p> : null}
              <p className="text-sm text-content-muted">{[location.city, location.state, location.postal_code].filter(Boolean).join(", ") || "Location details unavailable"}</p>
            </div>
          ))}
        </div>
      )}

      {!!priorEstimates?.length && (
        <section aria-label="Earlier estimate versions" className="mt-4 rounded-lg border border-stroke p-3">
          <h4 className="font-semibold">Earlier estimate versions</h4>
          {priorEstimates.map((version) => {
            const estimate = version.estimate;
            const linked = version.disposition === "EARLIER_CHANGED_VERSION"
              && estimate?.source_id === version.source_id
              && estimate.source_customer_id === history.source_customer_id
              && history.estimates.some((row) => row.source_id === version.source_id && row.source_customer_id === history.source_customer_id);
            return linked && estimate
              ? <EstimateDetails key={version.source_id} estimate={estimate} history={history} provenance={`Earlier snapshot as of ${version.source_cutoff}`} />
              : <p key={version.source_id}>Estimate {version.source_id} held for customer verification.</p>;
          })}
        </section>
      )}
      {!!priorInvoices?.length && (
        <section aria-label="Earlier invoice versions" className="mt-4 rounded-lg border border-stroke p-3">
          <h4 className="font-semibold">Earlier invoice versions</h4>
          <p className="text-sm">These snapshots are excluded from current balances and payment counts.</p>
          {priorInvoices.map((version) => {
            const invoice = version.invoice;
            const linked = version.disposition === "EARLIER_CHANGED_VERSION"
              && invoice?.source_id === version.source_id
              && invoice.source_job_id === version.source_job_id
              && jobs.some((job) => job.source_id === version.source_job_id && job.source_customer_id === version.source_customer_id)
              && history.invoices.some((row) => row.source_id === version.source_id && row.source_job_id === version.source_job_id);
            return (
              <article key={version.source_id} className="mt-3 text-sm">
                <p>Invoice {version.source_id} · Job {version.source_job_id} · As of {version.source_cutoff}</p>
                {linked && invoice
                  ? <HistoricalInvoice invoice={invoice} archived />
                  : <p>Earlier invoice held for job and customer verification.</p>}
              </article>
            );
          })}
        </section>
      )}
      {customerOnlyEstimates.length > 0 && (
        <section aria-label="Customer-only historical estimates" className="mt-5 rounded-lg border border-stroke bg-surface p-3">
          <h5 className="font-medium">Other historical estimates</h5>
          <p className="mt-1 text-xs text-content-muted">These source-backed estimates belong to this Customer but have no unique same-customer Job option relationship. They remain accessible without an inferred Job link.</p>
          {customerOnlyEstimates.map((estimate) => <EstimateDetails estimate={estimate} history={history} key={estimate.source_id} provenance="Customer-only source estimate; Job relationship unavailable or held" />)}
        </section>
      )}
      {heldEstimates.length > 0 && (
        <section aria-label="Held historical estimates" className="mt-5 rounded-lg border border-status-warning bg-surface p-3">
          <h5 className="font-medium">Held estimate relationships</h5>
          <p className="mt-1 text-sm text-content-muted">{heldEstimates.length} estimate record(s) have missing or conflicting source Customer ownership. Amounts and details are withheld to avoid exposing unrelated history.</p>
        </section>
      )}

      {(() => {
        const currentJobIds = new Set(jobs.map((job) => job.source_id));
        const unlinkedEarlier = visitMatches.filter(
          (appointment) => !currentJobIds.has(appointment.source_job_id),
        );
        return unlinkedEarlier.length > 0 ? <section aria-label="Earlier appointment versions without a current job" className="mt-5 rounded-lg border border-stroke bg-surface p-3">
          <h5 className="font-medium">Earlier appointment history with no current Job record</h5>
          <p className="mt-1 text-xs text-content-muted">These separately sealed versions retain their validated earlier Job parent. No current Job relationship is inferred.</p>
          <ul className="mt-2 space-y-2 text-sm">{unlinkedEarlier.map((appointment) => <EarlierAppointmentVersion appointment={appointment} key={`${appointment.source_id}-${appointment.source_response_sha256}`} />)}</ul>
        </section> : null;
      })()}

      {(history.held_earlier_appointment_versions ?? []).length > 0 && (
        <section aria-label="Held earlier appointment relationships" className="mt-5 rounded-lg border border-status-warning bg-surface p-3">
          <h5 className="font-medium">Held earlier appointment relationships</h5>
          <p className="mt-1 text-sm text-content-muted">{history.held_earlier_appointment_versions!.length} earlier appointment version(s) have incomplete evidence, a disputed identity or a changed Customer or Job parent. Schedule and unrelated current identities are withheld.</p>
          <ul className="mt-2 space-y-2 text-xs text-content-muted">{history.held_earlier_appointment_versions!.map((appointment, index) => <li className="break-all" key={`${index}-${appointment.source_response_sha256}`}><strong>{appointment.disposition}</strong> · Earlier source cutoff: {appointmentTimestamp(appointment.source_cutoff)} · Earlier source manifest: {appointment.source_manifest_sha256} · Original source manifest: {appointment.original_source_manifest_sha256} · Response: {appointment.source_response_sha256} · {appointment.authority}</li>)}</ul>
        </section>
      )}

      {(() => {
        const currentJobIds = new Set(jobs.map((job) => job.source_id));
        const priorOnlyJobs = earlierMatches.filter(
          (job) => !currentJobIds.has(job.source_id),
        );
        return priorOnlyJobs.length > 0 ? <section aria-label="Earlier Job versions without a current Job" className="mt-5 rounded-lg border border-stroke bg-surface p-3">
          <h5 className="font-medium">Earlier Job history with no current Job record</h5>
          <p className="mt-1 text-xs text-content-muted">These separately sealed Job versions retain their validated earlier Customer parent. No current Job relationship is inferred.</p>
          {priorOnlyJobs.map((job) => <EarlierJobVersion job={job} key={`${job.source_id}-${job.source_body_sha256}`} />)}
        </section> : null;
      })()}

      {(history.held_earlier_job_versions ?? []).length > 0 && (
        <section aria-label="Held earlier Job relationships" className="mt-5 rounded-lg border border-status-warning bg-surface p-3">
          <h5 className="font-medium">Held earlier Job relationships</h5>
          <p className="mt-1 text-sm text-content-muted">{history.held_earlier_job_versions!.length} earlier job version(s) have a changed or unverified customer link. Narrative, activity, assignment, and identity details are withheld for reconciliation.</p>
          <ul className="mt-2 space-y-2 text-xs text-content-muted">{history.held_earlier_job_versions!.map((job, index) => <li className="break-all" key={`${job.source_body_sha256}-${index}`}><strong>{job.disposition}</strong> · Earlier source cutoff: {appointmentTimestamp(job.source_cutoff)} · Earlier source manifest: {job.source_manifest_sha256} · Original source manifest: {job.original_source_manifest_sha256} · {job.authority}</li>)}</ul>
        </section>
      )}

      <div className="mt-5 space-y-3">
        {history.jobs.length > jobs.length && (
          <p role="status">Some jobs are held for customer ownership verification.</p>
        )}
        {(jobs.length > 0 || priorJobs.length > 0 || priorAppointments.length > 0) && (
          <div className="space-y-2">
            <label className="block font-medium">
              Filter historical jobs
              <Input type="search" value={filter} onChange={event => setFilter(event.target.value)}
                placeholder="Job, appointment, address, date, note, tag, technician, file, invoice or estimate" />
            </label>
            {(filter || locationFilter) && <div className="flex items-center gap-3">
              <span role="status">{matchingJobs.length} of {jobs.length} historical jobs</span>
              <Button type="button" variant="ghost" onClick={() => { setFilter(""); setLocationFilter(""); }}>Clear job filter</Button>
            </div>}
          </div>
        )}
        {standaloneVisits.length > 0 && <section aria-label="Earlier appointment matches">
          <h5 className="font-medium">Matching earlier appointments ({standaloneVisits.length})</h5>
          {standaloneVisits.map(visit => <div key={visit.source_id}>
            <ul><EarlierAppointmentVersion appointment={visit} /></ul>
            {currentJobButton(visit.source_job_id)}
          </div>)}
        </section>}
        {earlierOnlyMatches.length > 0 && <section aria-label="Earlier job matches">
          <h5 className="font-medium">Matching earlier job versions ({earlierOnlyMatches.length})</h5>
          {earlierOnlyMatches.map(prior => <div key={prior.source_body_sha256}>
            <EarlierJobVersion job={prior} />
            {currentJobButton(prior.source_id)}
            <ul>{visitMatches.filter(visit => pairedJob(visit) === prior).map(visit =>
              <EarlierAppointmentVersion key={visit.source_id} appointment={visit} />)}</ul>
          </div>)}
        </section>}
        {matchingJobs.map((job) => {
          const invoices = invoicesByJob.get(job.source_id) ?? [];
          const notes = job.notes ?? [];
          const attachments = job.attachments ?? [];
          const assignedEmployees = job.assigned_employee_source_ids ?? [];
          const assignedEmployeeNames = job.assigned_employee_names ?? [];
          const estimates = estimateLinks.byJob.get(job.source_id) ?? [];
          const paymentDisclosure = paymentNoteDisclosure(notes, invoices);
          const appointments = history.appointments.filter(
            (appointment) => appointment.source_job_id === job.source_id,
          );
          const earlierAppointmentVersions = visitMatches.filter(visit => visit.source_job_id === job.source_id);
          const earlierJobVersions = earlierAtSite.filter(
            (earlierJob) => earlierJob.source_id === job.source_id,
          );
          const workActivity = [
            ["On my way", job.service_times?.on_my_way_at ?? job.work_timestamps?.on_my_way_at],
            ["Work started", job.service_times?.started_at ?? job.work_timestamps?.started_at],
            ["Work completed", job.service_times?.completed_at ?? job.work_timestamps?.completed_at],
          ].filter((item): item is [string, string] => typeof item[1] === "string" && item[1].length > 0);
          const sourceLifecycle = [
            ["Job canceled", job.canceled_at],
            ["Job deleted", job.deleted_at],
          ].filter((item): item is [string, string] => typeof item[1] === "string" && item[1].length > 0);
          const estimateRelationshipHeld = estimateLinks.heldJobs.has(job.source_id);
          return (
            <article tabIndex={-1} ref={node => {
              if (node && focusJob.current === job.source_id) {
                focusJob.current = null;
                node.focus();
              }
            }} className="rounded-xl border-2 border-[#c01529] bg-surface p-4" key={job.source_id}>
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <p className="text-xs font-semibold uppercase tracking-wide text-action-primary">{dateValue(jobDate(job))}</p>
                  <h5 className="mt-1 text-lg font-semibold">{job.number ? `Job ${job.number}` : "Job number unavailable in source evidence"}</h5>
                </div>
                <Badge variant="neutral">{job.status ?? "Status unavailable in source evidence"}</Badge>
              </div>
              <dl className="mt-3 grid gap-2 text-sm sm:grid-cols-2">
                <div><dt className="text-content-muted">Scheduled service date</dt><dd>{dateValue(job.service_times?.scheduled_start ?? job.service_date ?? job.scheduled_start)}</dd></div>
                <div><dt className="text-content-muted">Service address</dt><dd>{sourceLocationLabel(history, job.source_location_id, job.source_location)}<JobLocationIdentity id={job.source_location_id} /></dd></div>
                <div><dt className="text-content-muted">Invoice amount</dt><dd>{invoices.length ? invoices.map((invoice) => money(invoice.amount_cents)).join(", ") : money(null)}</dd></div>
                <div><dt className="text-content-muted">Payment status</dt><dd>{invoices.length ? invoices.map(invoiceStatus).join(", ") : invoiceStatus(undefined)}</dd></div>
                <div><dt className="text-content-muted">Technicians</dt><dd>{assignedEmployeeNames.length ? assignedEmployeeNames.join(", ") : assignedEmployees.length ? assignedEmployees.join(", ") : "Technician assignment unavailable in source evidence"}</dd></div>
                <div><dt className="text-content-muted">Original source ID</dt><dd className="break-all">{job.source_id}</dd></div>
              </dl>
              {!!historicalLabels(job.tags).length && <p>Job tags · {historicalLabels(job.tags).join(", ")}</p>}
              <p className="mt-3 whitespace-pre-wrap text-sm">{job.description || "Job description unavailable in source evidence"}</p>
              {earlierJobVersions.map((earlierJob) => <EarlierJobVersion job={earlierJob} key={`${earlierJob.source_id}-${earlierJob.source_body_sha256}`} />)}

              <details open className="mt-4 rounded-lg border border-stroke p-3">
                <summary className="cursor-pointer font-medium">Work activity history</summary>
                {workActivity.length > 0 ? <ul className="mt-2 space-y-1 text-sm">{workActivity.map(([label, value]) => <li key={label}><strong>{label}</strong> · {Object.values(job.service_times ?? {}).includes(value) ? serviceTime(value) : timestampValue(value)} · HCP source timestamp</li>)}</ul> : <p className="mt-1 text-sm text-content-muted">No work activity timestamps are present in source evidence.</p>}
              </details>

              {sourceLifecycle.length > 0 && <details open className="mt-4 rounded-lg border border-stroke p-3"><summary className="cursor-pointer font-medium">Source job lifecycle</summary><ul className="mt-2 space-y-1 text-sm">{sourceLifecycle.map(([label, value]) => <li key={label}><strong>{label}</strong> · {timestampValue(value)} · HCP source lifecycle timestamp</li>)}</ul><p className="mt-2 text-xs text-content-muted">Lifecycle timestamps do not establish why appointment evidence is present, absent, or held.</p></details>}

              <details open className="mt-4 rounded-lg border border-stroke p-3">
                <summary className="cursor-pointer font-medium">Appointments</summary>
                {appointments.length > 0 ? <ul className="mt-2 space-y-2 text-sm">{appointments.map((appointment) => <li key={appointment.source_id}><strong>{appointment.service_start ? serviceTime(appointment.service_start) : appointmentTimestamp(appointment.scheduled_start)}</strong>{appointment.scheduled_end ? ` – ${appointment.service_end ? serviceTime(appointment.service_end) : appointmentTimestamp(appointment.scheduled_end)}` : ""} · Assigned source employees: {appointment.assigned_employee_source_ids.length ? appointment.assigned_employee_source_ids.join(", ") : "unavailable"}<span className="block break-all text-xs text-content-muted">Original source ID: {appointment.source_id} · {appointment.authority}</span></li>)}</ul> : <p className="mt-1 text-sm text-content-muted">No appointments are linked in source evidence.</p>}
                {earlierAppointmentVersions.length > 0 && <><p className="mt-3 text-xs font-semibold uppercase tracking-wide text-content-muted">Separately dated earlier versions</p><ul className="mt-2 space-y-2 text-sm">{earlierAppointmentVersions.map((appointment) => <EarlierAppointmentVersion appointment={appointment} key={`${appointment.source_id}-${appointment.source_response_sha256}`} />)}</ul></>}
                <p className="mt-2 text-xs text-content-muted">{appointmentRetrievalLabel(job.appointment_retrieval)}</p>
              </details>

              <div className="mt-4 grid gap-3 lg:grid-cols-2">
                <details open className="rounded-lg border border-stroke p-3">
                  <summary className="cursor-pointer font-medium">Estimate</summary>
                  {estimates.length ? (
                    <>
                      {estimates.map((estimate) => <EstimateDetails estimate={estimate} history={history} key={estimate.source_id} provenance="Linked by unique original Estimate option identity" />)}
                      {estimateRelationshipHeld && <p className="mt-2 text-sm text-status-warning">Held estimate relationship: original option identity is ambiguous, outside this Customer, or unavailable.</p>}
                    </>
                  ) : <p className="mt-1 text-sm text-content-muted">No preceding estimate is linked in source evidence.</p>}
                </details>
                <details open className="rounded-lg border border-stroke p-3">
                  <summary className="cursor-pointer font-medium">Invoice and payments</summary>
                  {invoices.length ? (
                    <>
                      {invoices.map((invoice) => <HistoricalInvoice key={invoice.source_id} invoice={invoice} />)}
                      {paymentDisclosure && <p className="mt-2 rounded-md bg-status-warning/10 p-2 text-sm text-status-warning">Source note: “{paymentDisclosure}”. This note is preserved but is not counted as a payment transaction because source evidence contains no payment record.</p>}
                    </>
                  ) : <p className="mt-1 text-sm text-content-muted">No invoice is linked in source evidence.</p>}
                </details>
              </div>

              <div className="mt-3 grid gap-3 lg:grid-cols-2">
                <details open className="rounded-lg border border-stroke p-3">
                  <summary className="cursor-pointer font-medium">Notes</summary>
                  {notes.length > 0 ? <ul className="mt-2 space-y-1 text-sm">{notes.map((note, index) => <li key={note.source_id ?? `note-${index}`}>{note.content ?? "Note content unavailable in source evidence"}</li>)}</ul> : <p className="mt-1 text-sm text-content-muted">No notes are present in source evidence.</p>}
                </details>
                {(!browseFiles || !hasFiles) && <details open className="rounded-lg border border-stroke p-3">
                  <summary className="cursor-pointer font-medium">Photographs and documents</summary>
                  {attachments.length > 0 ? <ImportedJobFiles files={attachments} terms={terms}
                    selected={galleryChoice?.job === job ? galleryChoice.file : undefined}
                    jobLabel={job.number || job.source_id}
                    scope={JSON.stringify([history.source_manifest_sha256, history.source_customer_id, job.source_id])} /> : <p className="mt-1 text-sm text-content-muted">{history.attachment_index_unavailable ? "Imported file list unavailable for this job." : "No photographs or documents are present in source evidence."}</p>}
                </details>}
              </div>
            </article>
          );
        })}
        {!jobs.length && !priorJobs.length && !priorAppointments.length && !history.held_job_count && <p className="text-sm text-content-muted">No historical jobs are available in source evidence.</p>}
      </div>
    </section>
  );
}
