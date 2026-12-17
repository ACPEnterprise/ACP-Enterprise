import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { CustomerHistoryWorkspace } from "./CustomerHistoryWorkspace";
import { buildCustomerHistoryItems } from "./customerHistory";

const job = {
  id: "job-1", job_number: "JOB-1", branch_id: "branch-1", customer_id: "customer-1", customer_display_name: "Customer", service_location_id: "location-1", service_location_label: "10 Main Street", status: "completed", priority: "normal", job_type_code: null, customer_reported_problem_summary: null, appointment_count: 1, earliest_appointment_start_at: null, created_at: "2026-08-01T00:00:00Z", updated_at: "2026-09-01T00:00:00Z", started_at: null, completed_at: "2026-09-01T00:00:00Z", concurrency_version: 1,
} as const;
const appointment = { id: "appointment-1", appointment_number: "APT-1", company_id: "company-1", branch_id: "branch-1", customer_id: "customer-1", service_location_id: "location-1", status: "completed", arrival_window_start_at: "2026-08-31T12:00:00Z", arrival_window_end_at: null, expected_duration_minutes: null, capacity_units: null, capacity_state: "legacy_unreconciled", concurrency_version: 1, reschedule_count: 0, rescheduled_at: null, cancelled_at: null, cancellation_reason_code: null, created_at: "2026-08-01T00:00:00Z", updated_at: "2026-08-31T12:00:00Z" } as const;
const estimate = { id: "estimate-1", branch_id: "branch-1", customer_id: "customer-1", service_location_id: "location-1", estimate_number: "EST-1", status: "accepted", acceptance_status: "accepted", version: 1, proposal_title: "Repair", currency: "USD", total_amount: "125.00", expires_at: null, updated_at: "2026-08-30T00:00:00Z" } as const;
const invoice = { id: "invoice-1", branch_id: "branch-1", customer_id: "customer-1", customer_number: "C-1", customer_display_name: "Customer", service_location_id: "location-1", service_location_label: "10 Main Street", job_id: "job-1", job_number: "JOB-1", invoice_number: "INV-1", status: "paid", accounting_status: "pending", currency: "USD", issue_date: "2026-09-02", due_date: "2026-09-15", terms: "Due", total_amount: "125.00", open_amount: "0.00", age_days: 0, aging_bucket: "paid", attention_reasons: [] as string[], legacy_evidence_missing: false, version: 1 } as const;
const payment = { id: "payment-1", branch_id: "branch-1", customer_id: "customer-1", intent_id: "intent-1", currency: "USD", status: "settled", captured_amount: "125.00", available_amount: "0.00", applied_amount: "125.00", refunded_amount: "10.00", disputed_amount: "0.00", version: 1, captured_at: "2026-09-03T00:00:00Z" } as const;

const baseProps = {
  canReadJobs: true,
  customerId: "customer-1",
  locations: [{ id: "location-1", customer_id: "customer-1", address_line_1: "10 Main Street", address_line_2: null, city: "Raleigh", state: "NC", postal_code: "27601", property_type: "single_family", gate_access_instructions: null, water_shutoff_location: null, sewer_septic: null, property_notes: null, is_primary: true, created_at: "2026-01-01T00:00:00Z", updated_at: "2026-09-01T00:00:00Z", archived_at: null }] as const,
  currentJobs: [], historicalJobs: [job], appointments: [appointment], estimates: [estimate], invoices: [invoice], payments: [payment], evidence: [], unavailableDomains: [],
};

describe("CustomerHistoryWorkspace", () => {
  it("orders mixed migrated and TwelveHats history deterministically", () => {
    const items = buildCustomerHistoryItems(baseProps);
    expect(items.map((item) => item.id)).toEqual(["payment:payment-1", "invoice:invoice-1", "job:job-1", "appointment:appointment-1", "estimate:estimate-1"]);
    expect(items[0].detail).toContain("USD 10.00 refunded");
    expect(items.map((item) => item.kind)).toEqual(["payment", "invoice", "job", "appointment", "estimate"]);
  });

  it("links only this customer's activity to exact records and retains the return path", () => {
    const entries = ["customer_note", "contact", "service_location", "customer_file", "other"].map((type, index) => ({
      id: `event-${index}`, timestamp: "2026-12-09T12:00:00Z", event_type: type, summary: type,
      entity: { type, id: `record-${index}` }, actor: null, metadata: {}, branch_id: null, company_id: "company",
      customer_id: index === 4 ? "foreign" : baseProps.customerId, correlation_id: "corr",
    }));
    entries.push({ ...entries[3], id: "archived", event_type: "customer_file.archived", summary: "Archived permit" });
    const path = "/customers/customer-1?returnTo=%2Fscheduling";
    render(<MemoryRouter initialEntries={[path]}><CustomerHistoryWorkspace {...baseProps} timelineEntries={entries} /></MemoryRouter>);
    const timeline = within(screen.getByRole("region", { name: "Activity timeline" }));
    for (const [index, fragment] of ["note", "contact", "service-location", "file"].entries()) {
      expect(timeline.getByRole("link", { name: entries[index].summary })).toHaveAttribute("href", `${path}#${fragment}-record-${index}`);
    }
    expect(timeline.getAllByText(/File record-3/)).toHaveLength(2);
    expect(timeline.getByRole("link", { name: "Archived permit" })).toHaveAttribute("href", path + "#archived-file-record-3");
    expect(timeline.queryByText("other")).toBeNull();
  });

  it("retains older records beyond 50 and sorts by instant across offsets", () => {
    const events = Array.from({ length: 51 }, (_, index) => ({
      ...appointment, id: String(index), appointment_number: String(index),
      arrival_window_start_at: "2025-08-01T12:00:00Z",
    }));
    events[0].arrival_window_start_at = "2025-08-01T11:00:00-04:00";
    events[1].arrival_window_start_at = "2025-08-01T14:00:00Z";
    events[2].arrival_window_start_at = "missing";
    const props = { ...baseProps, appointments: events, historicalJobs: [], estimates: [], invoices: [], payments: [] };
    const items = buildCustomerHistoryItems(props);
    expect(items).toHaveLength(51);
    expect(items.slice(0, 2).map(item => item.id)).toEqual(["appointment:0", "appointment:1"]);
    expect(items.at(-1)?.id).toBe("appointment:2");
    render(<MemoryRouter><CustomerHistoryWorkspace {...props} /></MemoryRouter>);
    const timeline = within(screen.getByRole("region", { name: "Activity timeline" }));
    expect(timeline.getAllByRole("link")).toHaveLength(51);
    expect(timeline.getByText("Date unavailable")).toBeVisible();
    expect(timeline.getByText("Appointment 2")).toHaveAttribute("href", "/appointments/2?returnTo=%2Fcustomers%2Fcustomer-1");
  });

  it("distinguishes unavailable customer events from an empty page", async () => {
    const retry = vi.fn();
    const previous = vi.fn();
    render(<MemoryRouter><CustomerHistoryWorkspace {...baseProps} timelineUnavailable timelinePage={2}
      timelineTotalPages={undefined} onRetryTimeline={retry} onPreviousTimelinePage={previous} /></MemoryRouter>);
    const timeline = within(screen.getByRole("region", { name: "Activity timeline" }));
    expect(timeline.getByText(/Customer events are unavailable/)).toBeVisible();
    await userEvent.click(timeline.getByRole("button", { name: "Retry customer activity" }));
    await userEvent.click(timeline.getByRole("button", { name: "Previous activity" }));
    expect(retry).toHaveBeenCalledOnce();
    expect(previous).toHaveBeenCalledOnce();
    expect(timeline.getByText("Appointment APT-1")).toBeVisible();
  });

  it("presents overview, Location history, limitations, and context-preserving links", () => {
    render(<MemoryRouter><CustomerHistoryWorkspace {...baseProps} /></MemoryRouter>);
    expect(screen.getByRole("region", { name: "Customer history overview" })).toHaveTextContent("Jobs1");
    const completeness = screen.getByRole("region", { name: "History completeness" });
    expect(completeness).toHaveTextContent("Imported photos & attachmentsUNAVAILABLE");
    expect(completeness).toHaveTextContent("Imported photos and attachments are unavailable for this selection.");
    const locations = screen.getByRole("region", { name: "Service Location history" });
    expect(within(locations).getByText("10 Main Street")).toBeVisible();
    expect(within(locations).getByText(/0 open · 1 closed · 1 Appointments/)).toBeVisible();
    expect(within(locations).getByRole("link", { name: "View Location Jobs" })).toHaveAttribute("href", "/jobs?customerId=customer-1&locationId=location-1");
    expect(screen.getByRole("region", { name: "Activity timeline" })).toHaveTextContent("Payment receipt");
  });

  it("filters activity independently of related work and shows the fields changed", async () => {
    const change = vi.fn();
    const entry = {
      id: "event", timestamp: "2026-12-09T12:00:00Z", event_type: "service_location.updated",
      summary: "Service Location updated", entity: { type: "service_location", id: "location-1" },
      actor: null, metadata: { changed_fields: ["address_line_2", "city"] }, branch_id: null,
      company_id: "company", customer_id: baseProps.customerId, correlation_id: "corr",
    };
    render(<MemoryRouter><CustomerHistoryWorkspace {...baseProps} timelineEntries={[entry]}
      timelineFilter="site:location-1" onTimelineFilter={change} timelineTotalCount={32} /></MemoryRouter>);
    const timeline = within(screen.getByRole("region", { name: "Activity timeline" }));
    expect(timeline.getByText(/32 matching customer events/)).toBeVisible();
    expect(timeline.getByText(/Changed address line 2, city/)).toBeVisible();
    expect(timeline.getByRole("link")).toHaveAttribute("href", "/#service-location-location-1");
    expect(timeline.getByLabelText("Activity type")).toHaveValue("site:location-1");
    await userEvent.selectOptions(timeline.getByLabelText("Activity type"), "customer_note");
    expect(change).toHaveBeenCalledWith("customer_note");
    await userEvent.selectOptions(timeline.getByLabelText("Activity type"), "customer_file");
    expect(change).toHaveBeenCalledWith("customer_file");
  });

  it("shows which file is selected and can return to all activity", async () => {
    const change = vi.fn();
    render(<MemoryRouter><CustomerHistoryWorkspace {...baseProps} timelineFilter="customer_file:abcd1234-xyz"
      onTimelineFilter={change} /></MemoryRouter>);
    const filter = screen.getByLabelText("Activity type");
    expect(filter).toHaveDisplayValue("Selected file · abcd1234");
    await userEvent.selectOptions(filter, "All activity");
    expect(change).toHaveBeenCalledWith("");
  });

  it("distinguishes pending verification from withheld files on the overview", () => {
    const sourceHistory = {
      source_customer_id: "owner", jobs: [{ source_customer_id: "owner", attachments: [
        { status: "VERIFICATION_PENDING", verification_key: "a".repeat(64), source_id: "photo",
          content_sha256: "c".repeat(64), size_bytes: 123, view_url: null, body_available: false },
        { status: "UNRESOLVED", source_id: null, body_available: false },
      ] }],
    } as unknown as import("../../types/hcpSourceHistory").HcpCustomerSourceHistory;
    render(<MemoryRouter><CustomerHistoryWorkspace {...baseProps} sourceHistory={sourceHistory} /></MemoryRouter>);
    expect(screen.getByRole("region", { name: "History completeness" }))
      .toHaveTextContent("Imported photos & attachmentsPARTIAL1 of 2 imported files can be checked");
  });

  it("does not count held import references as available files", () => {
    const sourceHistory = {
      source_customer_id: "owner",
      jobs: [
        { source_customer_id: "owner", attachments: [{ status: "HELD", body_available: false }] },
        { source_customer_id: "another", attachments: [{ status: "HELD", body_available: false }] },
      ],
    } as unknown as import("../../types/hcpSourceHistory").HcpCustomerSourceHistory;
    render(<MemoryRouter><CustomerHistoryWorkspace {...baseProps} sourceHistory={sourceHistory} /></MemoryRouter>);
    expect(screen.getByRole("region", { name: "History completeness" })).toHaveTextContent("Imported photos & attachmentsUNAVAILABLE0 of 1");
  });

  it("never turns unavailable domains or empty source history into complete evidence", () => {
    render(<MemoryRouter><CustomerHistoryWorkspace {...baseProps} historicalJobs={[]} appointments={[]} estimates={[]} invoices={[]} payments={[]} unavailableDomains={["Jobs", "Invoices", "Payments"]} /></MemoryRouter>);
    const completeness = screen.getByRole("region", { name: "History completeness" });
    expect(within(completeness).getAllByText("UNAVAILABLE").length).toBeGreaterThanOrEqual(4);
    expect(screen.getByText("Some activity could not be loaded.")).toBeVisible();
    expect(screen.queryByText("No activity on the selected pages.")).toBeNull();
  });

  it("counts only owned properties and preserves location access without job navigation", () => {
    const foreign = { ...baseProps.locations[0], id: "other-site", customer_id: "other", address_line_1: "Unrelated address" };
    render(<MemoryRouter><CustomerHistoryWorkspace {...baseProps} locations={[foreign, ...baseProps.locations]}
      canReadJobs={false} historicalJobs={[]} unavailableDomains={["Jobs"]} /></MemoryRouter>);
    expect(screen.getByRole("region", { name: "Customer history overview" })).toHaveTextContent("Locations1");
    expect(screen.queryByText("Unrelated address")).toBeNull();
    expect(screen.getByRole("link", { name: "Open location" })).toHaveAttribute("href", "/#service-location-location-1");
    expect(screen.queryByRole("link", { name: "View Location Jobs" })).toBeNull();
  });

  it("keeps location navigation usable while unrelated records load", () => {
    render(<MemoryRouter><CustomerHistoryWorkspace {...baseProps} loadingDomains={["Payments"]} unavailableDomains={["Jobs"]} appointmentWindow="2026-01-01 through 2026-04-01 UTC" /></MemoryRouter>);
    const overview = screen.getByRole("region", { name: "Customer history overview" });
    expect(overview).toHaveTextContent("PaymentsLoading…");
    expect(overview).toHaveTextContent("JobsUnavailable");
    expect(screen.getByText(/Selected dates/)).toHaveTextContent("2026-04-01");
    expect(screen.getByRole("link", { name: "View Location Jobs" })).toHaveAttribute("href", "/jobs?customerId=customer-1&locationId=location-1");
  });

  it("keeps migrated and post-cutover records in one clickable timeline", () => {
    const migrated = { ...job, id: "job-migrated", job_number: "MIGRATED-1", updated_at: "2025-09-01T00:00:00Z", completed_at: "2025-09-01T00:00:00Z" };
    const native = { ...job, id: "job-native", job_number: "NATIVE-1", status: "ready" as const, updated_at: "2026-09-01T00:00:00Z", completed_at: null };
    render(<MemoryRouter><CustomerHistoryWorkspace {...baseProps} currentJobs={[native]} historicalJobs={[migrated]} appointments={[]} estimates={[]} invoices={[]} payments={[]} /></MemoryRouter>);

    expect(screen.getByRole("link", { name: "Job NATIVE-1" })).toHaveAttribute("href", "/jobs/job-native?returnTo=%2Fcustomers%2Fcustomer-1");
    expect(screen.getByRole("link", { name: "Job MIGRATED-1" })).toHaveAttribute("href", "/jobs/job-migrated?returnTo=%2Fcustomers%2Fcustomer-1");
    const timeline = screen.getByRole("region", { name: "Activity timeline" });
    expect(timeline.textContent?.indexOf("Job NATIVE-1")).toBeLessThan(timeline.textContent?.indexOf("Job MIGRATED-1") ?? -1);
  });
});
