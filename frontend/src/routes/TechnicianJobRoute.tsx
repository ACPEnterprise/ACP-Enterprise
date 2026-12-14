import { ArrowLeft, Clock3, Mail, MapPin, Phone } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { useHasPermission } from "../auth";
import { useInventory, useInventoryMutations, useJobMaterials } from "../hooks/useInventory";
import { useTechnicianField } from "../hooks/useTechnicianField";
import { useOwnActiveJobClock, useOwnJobClock } from "../hooks/useWorkdayTime";
import type { CustomerDisposition } from "../types/technicianField";
import { Alert, Badge, Button, Card, CardContent, CardHeader, CardTitle, Field, Spinner, Textarea } from "../ui";

const appointmentTime = new Intl.DateTimeFormat(undefined, {
  weekday: "short",
  month: "short",
  day: "numeric",
  hour: "numeric",
  minute: "2-digit",
});

export function TechnicianJobRoute() {
  const { jobId = "" } = useParams();
  const field = useTechnicianField(jobId, 1, 1);
  const activeJobClock = useOwnActiveJobClock(Boolean(jobId));
  const jobClock = useOwnJobClock();
  const job = field.state;
  const canReadInventory = useHasPermission("COMPANY_INVENTORY_READ");
  const canReserveInventory = useHasPermission("COMPANY_INVENTORY_RESERVE");
  const materials = useJobMaterials(jobId, canReadInventory);
  const inventory = useInventory(undefined, canReadInventory);
  const inventoryMutations = useInventoryMutations();
  const [workSummary, setWorkSummary] = useState("");
  const [disposition, setDisposition] = useState<CustomerDisposition>("approved");
  const [customerName, setCustomerName] = useState("");
  const [dispositionReason, setDispositionReason] = useState("");
  const jobReservations = inventory.data?.reservations.filter(
    (reservation) => reservation.demand_type === "job" && reservation.demand_id === jobId,
  ) ?? [];
  return (
    <div className="mx-auto w-full max-w-3xl space-y-ui-5 pb-ui-8">
      <Link className="inline-flex min-h-11 items-center gap-ui-2 font-semibold text-action-primary" to="/technician/jobs">
        <ArrowLeft className="size-4" aria-hidden="true" /> Back to My Jobs
      </Link>
      {job.isLoading && <Spinner label="Loading your job" size="large" />}
      {job.isError && <Alert variant="danger" title="Job unavailable">This Job is not assigned to you, or the assignment is no longer available.</Alert>}
      {job.data && (
        <Card>
          <CardHeader className="flex-row flex-wrap items-start justify-between gap-ui-3">
            <div className="min-w-0">
              <p className="text-caption font-semibold text-content-muted">{job.data.job_number}</p>
              <CardTitle className="mt-ui-1 break-words">{job.data.customer_display_name}</CardTitle>
            </div>
            <Badge>{job.data.job_status.replaceAll("_", " ")}</Badge>
          </CardHeader>
          <CardContent className="space-y-ui-4 text-body-s">
            {job.data.window_start_at && (
              <p className="flex gap-ui-2"><Clock3 className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                <span>{appointmentTime.format(new Date(job.data.window_start_at))}</span>
              </p>
            )}
            <p className="flex gap-ui-2"><MapPin className="mt-0.5 size-4 shrink-0" aria-hidden="true" /><span>{job.data.service_location_label}</span></p>
            {job.data.contact_display_name && <div className="space-y-ui-2 border-t border-border-subtle pt-ui-3">
              <p className="font-semibold">{job.data.contact_display_name}</p>
              <div className="flex flex-wrap gap-ui-4">
                {job.data.contact_phone && <a className="inline-flex min-h-11 items-center gap-ui-2 font-semibold text-action-primary" href={`tel:${job.data.contact_phone}`}><Phone className="size-4" aria-hidden="true" />Call customer</a>}
                {job.data.contact_email && <a className="inline-flex min-h-11 items-center gap-ui-2 font-semibold text-action-primary" href={`mailto:${job.data.contact_email}`}><Mail className="size-4" aria-hidden="true" />Email customer</a>}
              </div>
            </div>}
            <dl className="grid gap-ui-3 sm:grid-cols-2">
              <div><dt className="font-semibold">Service</dt><dd>{job.data.job_type_code?.replaceAll("_", " ") ?? "Not specified"}</dd></div>
              <div><dt className="font-semibold">Priority</dt><dd>{job.data.priority}</dd></div>
              {job.data.customer_reported_problem && <div className="sm:col-span-2"><dt className="font-semibold">Customer request</dt><dd className="whitespace-pre-wrap break-words">{job.data.customer_reported_problem}</dd></div>}
              {job.data.internal_description && <div className="sm:col-span-2"><dt className="font-semibold">Job details</dt><dd className="whitespace-pre-wrap break-words">{job.data.internal_description}</dd></div>}
            </dl>
          </CardContent>
        </Card>
      )}
      {job.data && field.jobClock.data && (
        <Card>
          <CardHeader><CardTitle>Paid time on this Job</CardTitle></CardHeader>
          <CardContent className="space-y-ui-3">
            <p className="text-body-s text-content-muted">
              This records job-specific paid time and remains separate from the job activity state above.
            </p>
            {field.jobClock.data.active && field.jobClock.data.job_id !== job.data.job_id ? (
              <Alert variant="warning">Another Job is currently active. Stop it before starting time on this Job.</Alert>
            ) : null}
            <p className="font-semibold">
              {field.jobClock.data.active ? "Clocked onto this Job" : "Not clocked onto this Job"}
            </p>
            {!field.jobClock.data.active ? (
              <Button
                onClick={() => field.jobClockMutation.mutate({ action: "start", appointmentId: job.data.appointment_id })}
                loading={field.jobClockMutation.isPending}
              >
                Start paid Job time
              </Button>
            ) : field.jobClock.data.job_id === job.data.job_id ? (
              <Button
                variant="outline"
                onClick={() => field.jobClockMutation.mutate({ action: "stop", appointmentId: job.data.appointment_id })}
                loading={field.jobClockMutation.isPending}
              >
                Stop paid Job time
              </Button>
            ) : null}
            {field.jobClockMutation.isError && <Alert variant="danger" title="Job time was not recorded">Refresh the Job clock state and try again.</Alert>}
          </CardContent>
        </Card>
      )}
      {job.data && canReadInventory && materials.data ? (
        <Card>
          <CardHeader><CardTitle>Materials for this Job</CardTitle></CardHeader>
          <CardContent className="space-y-ui-3">
            <p className="text-body-s text-content-muted">Only reservations explicitly bound to this Job can be issued here.</p>
            {materials.data.requirements.map((requirement) => (
              <div key={`${requirement.component_code ?? requirement.label}-${requirement.inventory_item_id ?? "unbound"}`} className="rounded-lg border border-border-subtle p-ui-3">
                <p className="font-semibold">{requirement.label}</p>
                <p className="text-body-s text-content-muted">Expected {requirement.expected_quantity} {requirement.stocking_unit ?? "unit(s)"}; consumed {requirement.consumed_quantity ?? "Unknown"}</p>
                {jobReservations.filter((reservation) => reservation.item_id === requirement.inventory_item_id).flatMap((reservation) => {
                  const issuedAllocationIds = new Set(
                    (inventory.data?.material_issues ?? [])
                      .filter((issue) => issue.issue_type === "issue")
                      .map((issue) => issue.allocation_id),
                  );
                  return (inventory.data?.allocations ?? [])
                    .filter((allocation) => allocation.reservation_id === reservation.id && !issuedAllocationIds.has(allocation.id))
                    .map((allocation) => (
                      <Button
                        key={allocation.id}
                        className="mt-ui-2"
                        disabled={!canReserveInventory}
                        loading={inventoryMutations.issueMaterial.isPending}
                        onClick={() => inventoryMutations.issueMaterial.mutate({
                          reservationId: reservation.id,
                          data: {
                            branch_id: reservation.branch_id,
                            allocation_id: allocation.id,
                            item_id: reservation.item_id,
                            location_id: reservation.location_id,
                            expected_reservation_version: reservation.version,
                            occurred_at: new Date().toISOString(),
                            idempotency_key: crypto.randomUUID(),
                          },
                        })}
                      >
                        Issue {allocation.quantity} {reservation.stocking_unit} to Job
                      </Button>
                    ));
                })}
              </div>
            ))}
            {jobReservations.length === 0 && <p className="text-body-s text-content-muted">No allocated reservation is bound to this Job.</p>}
            {inventoryMutations.issueMaterial.isError && <Alert variant="danger" title="Material issue was not recorded">Refresh the reservation and allocation state before retrying.</Alert>}
          </CardContent>
        </Card>
      ) : null}
      {job.data && (
        <Card>
          <CardHeader><CardTitle>Paid job time</CardTitle></CardHeader>
          <CardContent className="space-y-ui-3">
            <p className="text-body-s text-content-muted">
              Job time is separate from your paid workday clock and flows into timekeeping for payroll review.
            </p>
            {activeJobClock.isError && <Alert variant="warning" title="Job clock unavailable">Refresh before recording paid job time.</Alert>}
            {activeJobClock.data?.active && activeJobClock.data.job_id !== job.data.job_id && (
              <Alert variant="warning" title="Another job is clocked">Clock off the active job before starting this one.</Alert>
            )}
            <div className="flex flex-wrap items-center gap-ui-2">
              {activeJobClock.data?.active && activeJobClock.data.job_id === job.data.job_id ? (
                <Button
                  variant="outline"
                  disabled={jobClock.isPending}
                  onClick={() => jobClock.mutate({ action: "stop", jobId: job.data!.job_id, appointmentId: job.data!.appointment_id })}
                >
                  Clock off job
                </Button>
              ) : (
                <Button
                  disabled={jobClock.isPending || Boolean(activeJobClock.data?.active)}
                  onClick={() => jobClock.mutate({ action: "start", jobId: job.data!.job_id, appointmentId: job.data!.appointment_id })}
                >
                  Clock on to job
                </Button>
              )}
              {activeJobClock.data?.active && activeJobClock.data.job_id === job.data.job_id && <Badge>Clocked on</Badge>}
            </div>
            {jobClock.isError && <Alert variant="danger" title="Job time not recorded">Refresh the current assignment and try again. No payroll time was assumed.</Alert>}
          </CardContent>
        </Card>
      )}
      {job.data && (
        <Card>
          <CardHeader><CardTitle>Work and completion</CardTitle></CardHeader>
          <CardContent className="space-y-ui-4">
            {!job.data.work_summary_recorded ? <Field label="Work performed" controlId="technician-work-summary">
              <Textarea id="technician-work-summary" rows={4} value={workSummary} onChange={(event) => setWorkSummary(event.target.value)} />
              <Button className="mt-ui-2" disabled={!workSummary.trim() || field.note.isPending} onClick={() => field.note.mutate(workSummary)}>Save work summary</Button>
            </Field> : <Alert variant="success" title="Work summary saved">The Job has authoritative work notes.</Alert>}
            {!job.data.customer_disposition && <div className="space-y-ui-2">
              <Field label="Customer disposition" controlId="technician-customer-disposition">
                <select id="technician-customer-disposition" className="min-h-11 w-full rounded-md border border-border-default bg-surface-primary px-ui-3" value={disposition} onChange={(event) => setDisposition(event.target.value as CustomerDisposition)}>
                  <option value="approved">Approved</option>
                  <option value="unavailable">Unavailable</option>
                  <option value="refused">Refused</option>
                </select>
              </Field>
              {disposition === "approved" ? <input aria-label="Customer name" className="min-h-11 w-full rounded-md border border-border-default bg-surface-primary px-ui-3" placeholder="Customer name" value={customerName} onChange={(event) => setCustomerName(event.target.value)} /> : <Textarea aria-label="Disposition reason" placeholder="Reason" value={dispositionReason} onChange={(event) => setDispositionReason(event.target.value)} />}
              <Button disabled={field.approval?.isPending || (disposition === "approved" ? !customerName.trim() : !dispositionReason.trim())} onClick={() => field.approval?.mutate({ disposition, customerName, reason: dispositionReason })}>Record disposition</Button>
            </div>}
            <div className="space-y-ui-2 text-body-s">
              <p><span className="font-semibold">Estimate authorization:</span> {job.data.commercial_authorization.replaceAll("_", " ")}</p>
              <p><span className="font-semibold">Invoice:</span> {job.data.invoice_handoff_status?.replaceAll("_", " ") ?? "Not ready"}</p>
              <p>{job.data.completion_ready ? "Completion requirements satisfied" : "Work remains in progress"}</p>
              {job.data.missing_requirements.length > 0 && <p>Still needed: {job.data.missing_requirements.join(", ").replaceAll("_", " ")}</p>}
            </div>
            <div className="flex flex-wrap gap-ui-2">
              <Link className="inline-flex min-h-11 items-center rounded-md border border-stroke px-ui-3 font-semibold text-action-primary" to={`/lia?contextDomain=jobs&contextId=${encodeURIComponent(job.data.job_id)}`}>Ask LIA about this Job</Link>
              <Link className="inline-flex min-h-11 items-center rounded-md border border-stroke px-ui-3 font-semibold text-action-primary" to="/business-economics">Open profitability readback</Link>
              {job.data.invoice_id && <Link className="inline-flex min-h-11 items-center rounded-md border border-stroke px-ui-3 font-semibold text-action-primary" to={`/invoices/${job.data.invoice_id}`}>Open linked Invoice</Link>}
            </div>
            {field.note.isError && <Alert variant="danger" title="Work summary not saved">Refresh the Job and try again. No success was assumed.</Alert>}
          </CardContent>
        </Card>
      )}
      {job.data && (
        <Card>
          <CardHeader><CardTitle>Job activity</CardTitle></CardHeader>
          <CardContent className="space-y-ui-3">
            <p className="text-body-s text-content-muted">Activity classifies time on this assigned Job. It does not clock you in or out of your paid workday.</p>
            <p className="font-semibold">{job.data.visit_finished ? "Visit finished for today" : job.data.active_activity ? job.data.active_activity.replaceAll("_", " ") : "Not started"}</p>
            <div className="flex flex-wrap gap-ui-2">
              {job.data.arrival_state === "pending" && <Button disabled={field.arrival.isPending} onClick={() => field.arrival.mutate({ appointmentId: job.data.appointment_id, state: "en_route", version: job.data.assignment_version })}>On my way</Button>}
              {job.data.arrival_state === "en_route" && <Button disabled={field.arrival.isPending} onClick={() => field.arrival.mutate({ appointmentId: job.data.appointment_id, state: "arrived", version: job.data.assignment_version })}>I've arrived</Button>}
              {job.data.arrival_state === "arrived" && job.data.job_status === "ready" && <Button disabled={field.lifecycle.isPending} onClick={() => field.lifecycle.mutate({ action: "start", version: job.data.job_version })}>Start work</Button>}
              {!job.data.active_activity && !job.data.visit_finished && <Button disabled={field.activity.isPending || field.lifecycle.isPending} onClick={() => field.activity.mutate({ action: "start", activity: "working", jobVersion: job.data.job_version, appointmentVersion: job.data.appointment_version })}>Start Job</Button>}
              {job.data.active_activity === "working" && <Button variant="outline" disabled={field.activity.isPending} onClick={() => field.activity.mutate({ action: "change", activity: "parts_run", jobVersion: job.data.job_version, appointmentVersion: job.data.appointment_version })}>Parts Run</Button>}
              {job.data.active_activity === "parts_run" && <Button disabled={field.activity.isPending} onClick={() => field.activity.mutate({ action: "change", activity: "working", jobVersion: job.data.job_version, appointmentVersion: job.data.appointment_version })}>Resume Job</Button>}
              {job.data.active_activity && <Button variant="outline" disabled={field.activity.isPending} onClick={() => field.activity.mutate({ action: "finish_visit", activity: null, jobVersion: job.data.job_version, appointmentVersion: job.data.appointment_version })}>Finish for Today</Button>}
              {job.data.visit_finished && <Button disabled={field.continuation.isPending} onClick={() => field.continuation.mutate()}>Continue Job</Button>}
              {job.data.visit_finished && job.data.completion_ready && <Button variant="outline" disabled={field.lifecycle.isPending} onClick={() => field.lifecycle.mutate({ action: "complete", version: job.data.job_version })}>Complete Job</Button>}
            </div>
            {(field.activity.isError || field.continuation.isError || field.lifecycle.isError) && <Alert variant="danger" title="Activity not recorded">Authoritative Job or assignment state changed. Refresh My Day and review this visit before trying again.</Alert>}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
