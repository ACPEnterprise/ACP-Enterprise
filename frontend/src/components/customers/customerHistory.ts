import type { EstimateSummary } from "../../types/estimates";
import type { InvoiceWorkspaceItem } from "../../types/invoices";
import type { JobListItem } from "../../types/jobs";
import type { PaymentReceipt } from "../../types/payments";
import type { AppointmentDetail } from "../../types/scheduling";
import type { CustomerTimelineEntry } from "../../types/customers";
import { customerFileHash } from "../../routing/paths";
import { humanizeCommercialState } from "../../presentation/commercialLabels";

export interface CustomerHistorySources {
  readonly customerId: string;
  readonly currentJobs: readonly JobListItem[];
  readonly historicalJobs: readonly JobListItem[];
  readonly appointments: readonly AppointmentDetail[];
  readonly estimates: readonly EstimateSummary[];
  readonly invoices: readonly InvoiceWorkspaceItem[];
  readonly payments: readonly PaymentReceipt[];
  readonly timelineEntries?: readonly CustomerTimelineEntry[];
}

export interface CustomerHistoryItem {
  readonly id: string;
  readonly occurredAt: string;
  readonly title: string;
  readonly detail: string;
  readonly href: string;
  readonly target?: string;
  readonly locationId: string | null;
  readonly kind: "job" | "appointment" | "estimate" | "invoice" | "payment" | "activity";
}

function activityTarget(type: string, id: string, eventType: string) {
  if (type === "customer_file") return customerFileHash(id, eventType === "customer_file.archived");
  if (type === "customer_note") return `#note-${id}`;
  if (type === "contact") return `#contact-${id}`;
  if (type === "service_location") return `#service-location-${id}`;
}

function activityDetail(item: CustomerTimelineEntry) {
  const actor = item.actor?.display_name ? `Recorded by ${item.actor.display_name}` : "Recorded activity";
  const changed = item.metadata?.changed_fields;
  if (!Array.isArray(changed)) return actor;
  const fields = changed.filter(field => typeof field === "string" && /^[a-z][a-z_0-9]*$/.test(field))
    .map(field => field.replaceAll("_", " "));
  return fields.length ? actor + " · Changed " + fields.join(", ") : actor;
}

const amount = (currency: string, value: string) => `${currency} ${value}`;

export function historyTime(value: string): number {
  const timestamp = Date.parse(value);
  return Number.isFinite(timestamp) ? timestamp : Number.NEGATIVE_INFINITY;
}

export function buildCustomerHistoryItems(props: CustomerHistorySources): CustomerHistoryItem[] {
  const returnTo = encodeURIComponent(`/customers/${props.customerId}`);
  const jobs = [...props.currentJobs, ...props.historicalJobs].map((job) => ({
    id: `job:${job.id}`,
    occurredAt: job.completed_at ?? job.updated_at,
    title: `Job ${job.job_number}`,
    detail: `${humanizeCommercialState(job.status)} · ${job.service_location_label}`,
    href: `/jobs/${job.id}?returnTo=${returnTo}`,
    locationId: job.service_location_id,
    kind: "job" as const,
  }));
  const appointments = props.appointments.map((item) => ({
    id: `appointment:${item.id}`,
    occurredAt: item.arrival_window_start_at ?? item.updated_at,
    title: `Appointment ${item.appointment_number}`,
    detail: humanizeCommercialState(item.status),
    href: `/appointments/${item.id}?returnTo=${returnTo}`,
    locationId: item.service_location_id,
    kind: "appointment" as const,
  }));
  const estimates = props.estimates.map((item) => ({
    id: `estimate:${item.id}`,
    occurredAt: item.updated_at,
    title: `Estimate ${item.estimate_number}`,
    detail: `${humanizeCommercialState(item.status)} · ${amount(item.currency, item.total_amount)}`,
    href: `/estimates?id=${item.id}&returnTo=${returnTo}`,
    locationId: item.service_location_id,
    kind: "estimate" as const,
  }));
  const invoices = props.invoices.map((item) => ({
    id: `invoice:${item.id}`,
    occurredAt: item.last_ar_activity_at ?? `${item.issue_date}T00:00:00Z`,
    title: `Invoice ${item.invoice_number}`,
    detail: `${humanizeCommercialState(item.status)} · ${amount(item.currency, item.total_amount)} total · ${amount(item.currency, item.open_amount)} open`,
    href: `/invoices/${item.id}`,
    locationId: item.service_location_id,
    kind: "invoice" as const,
  }));
  const payments = props.payments.map((item) => ({
    id: `payment:${item.id}`,
    occurredAt: item.captured_at,
    title: "Payment receipt",
    detail: `${humanizeCommercialState(item.status)} · ${amount(item.currency, item.captured_amount)} captured · ${amount(item.currency, item.applied_amount)} applied · ${amount(item.currency, item.refunded_amount)} refunded`,
    href: `/payments/${item.id}`,
    locationId: null,
    kind: "payment" as const,
  }));
  const activity = (props.timelineEntries ?? []).filter(item => item.customer_id === props.customerId).map((item) => ({
    target: item.entity.id && /^[a-zA-Z0-9_-]+$/.test(item.entity.id)
      ? activityTarget(item.entity.type, item.entity.id, item.event_type) : undefined,
    id: `activity:${item.id}`,
    occurredAt: item.timestamp,
    title: item.summary,
    detail: item.entity.type === "customer_file" && item.entity.id
      ? `${activityDetail(item)} · File ${item.entity.id.slice(0, 8)}` : activityDetail(item),
    href: item.entity.id ? `#activity-${item.id}` : "#customer-activity",
    locationId: item.entity.type === "service_location" ? item.entity.id : null,
    kind: "activity" as const,
  }));
  return [...jobs, ...appointments, ...estimates, ...invoices, ...payments, ...activity]
    .sort((left, right) => historyTime(right.occurredAt) - historyTime(left.occurredAt) || left.id.localeCompare(right.id));
}
