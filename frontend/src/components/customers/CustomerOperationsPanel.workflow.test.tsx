import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactElement } from "react";
import { apiClient } from "../../api/client";
import { fireEvent, render as renderPanel, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as auth from "../../auth";
import * as estimateHooks from "../../hooks/useEstimates";
import * as invoiceHooks from "../../hooks/useInvoices";
import * as sourceHistoryHooks from "../../hooks/useHcpSourceHistory";
import * as jobHooks from "../../hooks/useJobs";
import * as paymentHooks from "../../hooks/usePayments";
import * as schedulingHooks from "../../hooks/useScheduling";
import { CustomerOperationsPanel } from "./CustomerOperationsPanel";

vi.mock("../../auth");
vi.mock("../../hooks/useEstimates");
vi.mock("../../hooks/useInvoices");
vi.mock("../../hooks/useHcpSourceHistory");
vi.mock("../../hooks/useJobs");
vi.mock("../../hooks/usePayments");
vi.mock("../../hooks/useScheduling");

function render(element: ReactElement) {
  const client = new QueryClient();
  return renderPanel(element, {
    wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  });
}

const query = (data: unknown) => ({ data, isLoading: false, isError: false, isSuccess: true });
const job = (id: string, status: string, appointmentCount = 0) => ({ id, job_number: id.toUpperCase(), status, appointment_count: appointmentCount, service_location_id: "location-1", service_location_label: "10 Main Street", created_at: "2026-09-11T00:00:00Z", completed_at: status === "completed" ? "2026-09-12T00:00:00Z" : null, updated_at: "2026-09-12T00:00:00Z" });

describe("CustomerOperationsPanel office workflow", () => {
  beforeEach(() => {
    vi.mocked(auth.useAuth).mockReturnValue({
      activeCompany: { id: "company", default_branch_id: "branch" }, sessionId: "session",
    } as never);
    vi.mocked(auth.useHasPermission).mockReturnValue(true);
    vi.mocked(jobHooks.useJobs).mockImplementation((filters) => query(filters.status?.includes("completed")
      ? { items: [job("job-history", "completed", 1)], total_count: 1 }
      : { items: [job("job-current", "ready")], total_count: 1 }) as never);
    vi.mocked(schedulingHooks.useAppointments).mockReturnValue(query({ items: [{ id: "appointment-1", appointment_number: "APT-1", customer_id: "customer-1", service_location_id: "location-1", arrival_window_start_at: "2026-09-12T14:00:00Z", updated_at: "2026-09-12T00:00:00Z", status: "scheduled" }] }) as never);
    vi.mocked(estimateHooks.useEstimates).mockReturnValue(query({ items: [{ id: "estimate-1", estimate_number: "EST-1", service_location_id: "location-1", proposal_title: "Repair", currency: "USD", total_amount: "125.00", updated_at: "2026-09-12T00:00:00Z", status: "approved" }] }) as never);
    vi.mocked(invoiceHooks.useInvoiceWorkspace).mockReturnValue(query([{ id: "invoice-1", invoice_number: "INV-1", service_location_id: "location-1", currency: "USD", total_amount: "100.00", open_amount: "75.00", issue_date: "2026-09-12", status: "partially_paid" }, { id: "invoice-paid", invoice_number: "INV-PAID", service_location_id: "location-1", currency: "USD", total_amount: "50.00", open_amount: "0.00", issue_date: "2026-09-11", status: "paid" }]) as never);
    vi.mocked(invoiceHooks.useCustomerBalance).mockReturnValue(query({ currency: "USD", open_balance: "75.00", native_invoice_count: 2, applied_payment_total: "25.00", unapplied_receipt_total: "10.00", legacy_evidence_incomplete: false, as_of: "2026-09-12", evidence_classifications: [{ company_id: "company-1", customer_id: "customer-1", source_system: "acp_native", source_record_identity: "customer-1", as_of: "2026-09-12", acquired_at: "2026-09-12T00:00:00Z", evidence_digest: "a", completeness: "complete", conflict_state: "none", classification: "CURRENT_AUTHORITATIVE", authority: "native_invoice_and_receipt_authority" }] }) as never);
    vi.mocked(paymentHooks.usePayments).mockReturnValue(query([{ id: "receipt-1", customer_id: "customer-1", currency: "USD", status: "partially_applied", captured_amount: "35.00", applied_amount: "25.00", available_amount: "10.00", refunded_amount: "0.00", captured_at: "2026-09-12T00:00:00Z" }]) as never);
    vi.mocked(sourceHistoryHooks.useHcpCustomerSourceHistory).mockReturnValue(
      query(undefined) as never,
    );
  });

  it("opens service jobs with customer and job access without requesting full history", async () => {
    vi.mocked(auth.useHasPermission).mockImplementation(code => ["COMPANY_CUSTOMER_READ", "COMPANY_JOB_READ"].includes(code));
    const get = vi.spyOn(apiClient, "get").mockResolvedValueOnce({ data: {
      contract: "hcp-service-history/v1", mutation_authority: "none", native_customer_id: "customer-1",
      branch_id: "branch", source_customer_id: "source", source_manifest_sha256: "b".repeat(64),
      locations: [], jobs: [{ source_id: "old", description: "Older valve service", notes: [], attachments: [] }],
    } });
    try {
      render(<MemoryRouter><CustomerOperationsPanel customerId="customer-1" locations={[]} /></MemoryRouter>);
      expect(sourceHistoryHooks.useHcpCustomerSourceHistory).toHaveBeenLastCalledWith("customer-1", false);
      fireEvent.click(screen.getByText("View imported service history"));
      expect(await screen.findByText("Older valve service")).toBeVisible();
      expect(get).toHaveBeenCalledTimes(1);
    } finally { get.mockRestore(); }
  });

  it("withholds failed reads, keeps current jobs and retries only the selected history", () => {
    const retryHistory = vi.fn();
    const retryAppointments = vi.fn();
    vi.mocked(jobHooks.useJobs).mockImplementation(filters => (filters.status?.includes("completed")
      ? { isError: true, refetch: retryHistory, data: { items: [job("stale-job", "completed")] } }
      : query({ items: [job("active-job", "ready")], total_count: 1 })) as never);
    vi.mocked(schedulingHooks.useAppointments).mockReturnValue({
      isError: true, refetch: retryAppointments, data: { items: [{ appointment_number: "OLD-APPT" }] },
    } as never);
    render(<MemoryRouter><CustomerOperationsPanel customerId="customer-1" locations={[]} /></MemoryRouter>);
    expect(screen.queryByText(/STALE-JOB|OLD-APPT|No Jobs are linked/)).toBeNull();
    const links = screen.getAllByRole("link", { name: "ACTIVE-JOB" });
    expect(links).toHaveLength(2);
    for (const link of links) expect(link).toHaveAttribute("href", "/jobs/active-job?returnTo=%2Fcustomers%2Fcustomer-1");
    expect(screen.getByText("1 shown · partial")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Retry job history" }));
    expect(retryHistory).toHaveBeenCalledOnce();
    expect(retryAppointments).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Retry appointments" }));
    expect(retryAppointments).toHaveBeenCalledOnce();
  });

  it.each([true, false])("keeps native work usable with failed or incomplete history (failed=%s)", (failed) => {
    const refetch = vi.fn();
    vi.mocked(sourceHistoryHooks.useHcpCustomerSourceHistory).mockReturnValue({
      data: { counts: { estimates: 859 }, historical_contact: { display_name: "Unverified contact" } },
      isError: failed, isLoading: false, refetch,
    } as never);
    render(<MemoryRouter><CustomerOperationsPanel customerId="customer-1" locations={[]} /></MemoryRouter>);
    expect(screen.queryByText("Source record counts")).toBeNull();
    expect(screen.queryByText("Unverified contact")).toBeNull();
    expect(screen.getByRole("link", { name: "Create Job" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Retry customer history" }));
    expect(refetch).toHaveBeenCalledOnce();
  });

  it("distinguishes a verified unlinked customer from a failed history read", () => {
    vi.mocked(sourceHistoryHooks.useHcpCustomerSourceHistory).mockReturnValue(query(null) as never);
    render(<MemoryRouter><CustomerOperationsPanel customerId="customer-1" locations={[]} /></MemoryRouter>);
    expect(screen.getByText(/No Housecall Pro history is linked/)).toBeVisible();
    expect(screen.queryByText("Older customer records unavailable")).toBeNull();
    expect(screen.getByRole("link", { name: "Create Job" })).toBeVisible();
  });

  it("withholds another customer's cached history even when its shape is valid", () => {
    vi.mocked(sourceHistoryHooks.useHcpCustomerSourceHistory).mockReturnValue(query({
      native_customer_id: "customer-2", source_customer_id: "source", counts: {}, jobs: [],
      historical_contact: { display_name: "Wrong contact" },
    }) as never);
    render(<MemoryRouter><CustomerOperationsPanel customerId="customer-1" locations={[]} /></MemoryRouter>);
    expect(screen.getByText("Older customer records unavailable")).toBeVisible();
    expect(screen.queryByText("Wrong contact")).toBeNull();
    expect(screen.queryByText("Source record counts")).toBeNull();
  });

  it("keeps service history visible and lets the operator retry a failed media index", () => {
    const refetch = vi.fn();
    vi.mocked(sourceHistoryHooks.useHcpCustomerSourceHistory).mockReturnValue({
      ...query({
        native_customer_id: "customer-1", source_customer_id: "source", attachment_index_unavailable: true,
        counts: { locations: 0, jobs: 1, appointments: 0, estimates: 0, invoices: 0, payments: 0, refunds: 0 },
        jobs: [{ source_id: "job", source_customer_id: "source", number: "J-300", attachments: [] }],
        locations: [], estimates: [], appointments: [], invoices: [],
      }), refetch,
    } as never);
    render(<MemoryRouter><CustomerOperationsPanel customerId="customer-1" locations={[]} /></MemoryRouter>);
    expect(screen.getByText("Job J-300")).toBeVisible();
    expect(screen.getByText("Imported file list unavailable for this job.")).toBeVisible();
    expect(screen.queryByText(/No photographs or documents/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Retry imported files" }));
    expect(refetch).toHaveBeenCalledOnce();
  });

  it("keeps source provenance secondary without promoting it into customer workflow", () => {
    vi.mocked(sourceHistoryHooks.useHcpCustomerSourceHistory).mockReturnValue(query({
      contract: "hcp-customer-source-history/v3",
      native_customer_id: "customer-1",
      authority: "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY",
      accepted_as_acp_accounting: false,
      mutation_authority: "none",
      source_customer_id: "source-customer-1",
      customer_note: { content: "Current customer-level note", source_customer_id: "source-customer-1", source_manifest_sha256: "a".repeat(64), source_cutoff: null, authority: "HCP_SOURCE_BACKED_CUSTOMER_NOTE" },
      source_manifest_sha256: "digest",
      counts: { locations: 1, jobs: 1, appointments: 2, estimates: 1, invoices: 1, payments: 1, refunds: 1 },
      locations: [],
      jobs: [{ source_id: "job-source-1", source_customer_id: "source-customer-1", source_location_id: null, number: "HCP-1", status: "completed", created_at: null, updated_at: null, deleted_at: "2026-09-14T15:00:00Z", canceled_at: "2026-09-13T14:00:00Z", scheduled_start: "2026-09-12T14:00:00Z", scheduled_end: null, service_date: null, source_location: { source_id: null, address: "789 Pine St", address_line_2: "Unit 9", city: "Clearwater", state: "FL", postal_code: "33755", authority: "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY" }, description: null, notes: [{ source_id: "note-source-1", content: "Payment imported for review" }], work_timestamps: { started_at: "2026-09-12T14:15:00Z" }, appointment_retrieval: { source_job_id: "job-source-1", disposition: "RETRY_EXHAUSTED", http_status: 400, request_timestamp: null, response_sha256: null, authority: "HCP_SOURCE_BACKED_APPOINTMENT_RETRIEVAL_EVIDENCE" }, original_estimate_id: null, original_estimate_ids: [], invoice_number: "200", total_amount: 12500, outstanding_balance: 10000, assigned_employee_source_ids: [], assigned_employee_names: [], attachments: [], authority: "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY" }],
      appointments: [
        { source_id: "appointment-source-1", source_job_id: "job-source-1", scheduled_start: "2026-09-12T10:00:00Z", scheduled_end: "2026-09-12T11:00:00Z", assigned_employee_source_ids: [], authority: "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY" },
        { source_id: "appointment-source-2", source_job_id: "job-source-1", scheduled_start: "2026-09-12T16:00:00Z", scheduled_end: "2026-09-12T19:00:00Z", assigned_employee_source_ids: [], authority: "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY" },
      ],
      earlier_appointment_versions: [{ source_id: "appointment-source-1", source_job_id: "job-source-1", source_customer_id: "source-customer-1", scheduled_start: "2026-08-12T10:00:00Z", scheduled_end: "2026-08-12T11:00:00Z", assigned_employee_source_ids: [], version_disposition: "EARLIER_CHANGED_VERSION", source_cutoff: "2026-08-31T23:59:59Z", source_manifest_sha256: "b".repeat(64), original_source_manifest_sha256: "c".repeat(64), source_response_sha256: "d".repeat(64), active_source_manifest_sha256: "a".repeat(64), authority: "HCP_SOURCE_BACKED_EARLIER_APPOINTMENT_VERSION_NOT_CURRENT" }],
      held_earlier_appointment_versions: [],
      earlier_job_versions: [{ source_id: "job-source-1", source_customer_id: "source-customer-1", description: "Earlier office Job description", notes: [{ source_id: "earlier-office-note", content: "Earlier office Job note" }], work_timestamps: { started_at: "2026-08-12T10:15:00Z", completed_at: "2026-08-12T11:00:00Z" }, status: "completed", schedule: { scheduled_start: "2026-08-12T10:00:00Z", scheduled_end: "2026-08-12T11:00:00Z" }, assigned_employee_source_ids: ["employee-earlier-office"], deleted_at: null, canceled_at: null, version_disposition: "EARLIER_CHANGED_VERSION", source_cutoff: "2026-08-31T23:59:59Z", source_manifest_sha256: "1".repeat(64), original_source_manifest_sha256: "2".repeat(64), source_body_sha256: "3".repeat(64), active_source_manifest_sha256: "a".repeat(64), authority: "HCP_SOURCE_BACKED_EARLIER_JOB_VERSION_NOT_CURRENT" }],
      held_earlier_job_versions: [{ source_id: "private-held-job", source_customer_id: "source-customer-1", current_source_customer_id: "private-other-customer", disposition: "HELD_CUSTOMER_PARENT_CHANGED", source_cutoff: "2026-08-31T23:59:59Z", source_manifest_sha256: "1".repeat(64), original_source_manifest_sha256: "2".repeat(64), source_body_sha256: "4".repeat(64), active_source_manifest_sha256: "a".repeat(64), authority: "HCP_SOURCE_BACKED_EARLIER_JOB_VERSION_NOT_CURRENT" }],
      estimates: [{ source_id: "estimate-source-1", source_customer_id: "source-customer-1", number: "100", status: "approved", created_at: null, updated_at: null, options: [{ source_id: "option-a", name: "Repair", amount_cents: 1000, notes: [{ source_id: "repeat", content: "Repair note", authority: "HCP_SOURCE_BACKED_ESTIMATE_OPTION_NOTE" }] }, { source_id: "option-b", name: "Replace", amount_cents: 2000, notes: [{ source_id: "repeat", content: "Replace note", authority: "HCP_SOURCE_BACKED_ESTIMATE_OPTION_NOTE" }] }], authority: "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY" }],
      invoices: [{ source_id: "invoice-source-1", source_job_id: "job-source-1", number: "200", status: "voided", amount_cents: 12500, balance_cents: 10000, invoice_date: null, service_date: null, authority: "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY", line_items: [{ source_id: "line-1", source_evidence_identity: "line-evidence-1", source_invoice_id: "invoice-source-1", source_job_id: "job-source-1", description: "Leak repair", source_amount_cents: 12500, invoiced_amount_cents: 10000, source_total_cents: 11000 }, { source_id: "line-zero", source_evidence_identity: "line-evidence-zero", source_invoice_id: "invoice-source-1", source_job_id: "job-source-1", description: "Zero billed", source_amount_cents: 2500, invoiced_amount_cents: 0, source_total_cents: 0 }, { source_id: null, source_evidence_identity: "line-evidence-null", source_invoice_id: "invoice-source-1", source_job_id: "job-source-1", description: "Unavailable values", source_amount_cents: null, invoiced_amount_cents: null, source_total_cents: null }], payments: [{ source_id: "payment-source-1", status: "succeeded", amount_cents: 2500, date: null, payment_method: "imported_from_quickbooks", overlap_disposition: "HOLD_FROM_AGGREGATION_PENDING_QBO_RECONCILIATION", authority: "HCP_SOURCE_BACKED_PAYMENT_EVIDENCE_NOT_ACCOUNTING_POSTING", source_note: { content: "Payment provider note", authority: "HCP_SOURCE_BACKED_PAYMENT_NOTE_NOT_TRANSACTION_AUTHORITY" } }], refunds: [{ source_id: null, status: "succeeded", amount_cents: 2500, date: null, payment_method: "card", identity_disposition: "SOURCE_BACKED_UNLINKED_REFUND", aggregation_safe: false, authority: "HCP_SOURCE_BACKED_REFUND_EVIDENCE_NOT_ACCOUNTING_POSTING" }] }],
    }) as never);

    render(<MemoryRouter><CustomerOperationsPanel customerId="customer-1" locations={[]} /></MemoryRouter>);
    expect(screen.getByText("Audit & evidence")).toBeInTheDocument();
    expect(screen.getByText("Current customer-level note")).toBeInTheDocument();
    expect(screen.getByText(/Source-backed Customer note/)).toBeInTheDocument();
    expect(screen.getByText(/Original source Customer ID:/)).toBeInTheDocument();
    expect(screen.getByText(/Source manifest:/)).toBeInTheDocument();
    expect(screen.getByText(/Source cutoff unavailable/)).toBeInTheDocument();
    expect(screen.getAllByText("Source status: Void").length).toBeGreaterThan(0);
    expect(screen.getByText("Historical source due: $100.00")).toBeInTheDocument();
    expect(screen.getByText(/Collectible balance: Not collectible — void/)).toBeInTheDocument();
    expect(screen.getByText(/789 Pine St, Unit 9/)).toBeInTheDocument();
    expect(screen.getByText("Payment imported for review")).toBeInTheDocument();
    expect(screen.queryByText(/source evidence contains no payment record/i)).not.toBeInTheDocument();
    expect(screen.getAllByText("Work started").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/retry was exhausted with HTTP 400/)).toBeInTheDocument();
    expect(screen.getByText("Job canceled")).toBeInTheDocument();
    expect(screen.getByText("Job deleted")).toBeInTheDocument();
    expect(screen.getByText("Changed earlier version")).toBeInTheDocument();
    expect(screen.getByText(/not a current appointment/)).toBeInTheDocument();
    expect(screen.getByText("Changed earlier Job version")).toBeInTheDocument();
    expect(screen.getByText("Earlier office Job description")).toBeInTheDocument();
    expect(screen.getByText("Earlier office Job note")).toBeInTheDocument();
    expect(screen.getByText("employee-earlier-office")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Held earlier Job relationships" })).toBeInTheDocument();
    expect(screen.queryByText("private-held-job")).not.toBeInTheDocument();
    expect(screen.queryByText("private-other-customer")).not.toBeInTheDocument();
    expect(screen.getByText(/Repair note/)).toBeInTheDocument();
    expect(screen.getByText(/Replace note/)).toBeInTheDocument();
    expect(screen.getByText(/Payment provider note/)).toBeInTheDocument();
    expect(screen.getByText(/Response body evidence unavailable/)).toBeInTheDocument();
    expect(screen.getAllByText(/HCP source timestamp/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/Sep 12, 2026, 10:00 AM UTC/)).toBeInTheDocument();
    expect(screen.getByText(/Sep 12, 2026, 4:00 PM UTC/)).toBeInTheDocument();
    expect(screen.getByText(/Refund source identity unavailable.*\$25.00.*Source status: succeeded.*SOURCE_BACKED_UNLINKED_REFUND.*HCP_SOURCE_BACKED_REFUND_EVIDENCE_NOT_ACCOUNTING_POSTING.*not an accounting posting/i)).toBeInTheDocument();
    expect(screen.getByText("Source item amount: $125.00")).toBeInTheDocument();
    expect(screen.getByText("Invoiced amount: $100.00")).toBeInTheDocument();
    expect(screen.getByText("Source item total: $110.00")).toBeInTheDocument();
    expect(screen.getByText("Invoiced amount: $0.00")).toBeInTheDocument();
    expect(screen.getByText("Source item total: $0.00")).toBeInTheDocument();
    expect(screen.getAllByText(/Amount unavailable in source evidence/)).toHaveLength(3);
    expect(screen.getByText(/Source item ID: line-1 · Invoice invoice-source-1 · Job job-source-1/)).toBeInTheDocument();
    expect(screen.queryByText("Housecall Pro history")).not.toBeInTheDocument();
    expect(screen.queryByText("source-customer-1")).not.toBeInTheDocument();
  });

  it("unifies migrated and TwelveHats work and preserves action context", () => {
    render(<MemoryRouter><CustomerOperationsPanel customerId="customer-1" locations={[]} /></MemoryRouter>);
    expect(screen.getByRole("heading", { name: "Jobs" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Create Estimate" })).toHaveAttribute("href", "/estimates?customerId=customer-1&returnTo=%2Fcustomers%2Fcustomer-1");
    expect(screen.getByRole("link", { name: "Create Job" })).toHaveAttribute("href", "/jobs?create=1&customerId=customer-1");
    expect(screen.getByRole("link", { name: "Open Job to schedule" })).toHaveAttribute("href", "/jobs/job-current?returnTo=%2Fcustomers%2Fcustomer-1");
    expect(screen.getAllByRole("link", { name: /APT-1/ }).every((item) => item.getAttribute("href") === "/appointments/appointment-1?returnTo=%2Fcustomers%2Fcustomer-1")).toBe(true);
    expect(screen.getAllByRole("link", { name: /INV-1/ }).every((item) => item.getAttribute("href") === "/invoices/invoice-1")).toBe(true);
    expect(screen.getAllByRole("link", { name: /INV-PAID/ }).every((item) => item.getAttribute("href") === "/invoices/invoice-paid")).toBe(true);
    expect(screen.getByRole("link", { name: "Open Invoice / AR workspace" })).toHaveAttribute("href", "/invoices?customerId=customer-1");
    expect(screen.getAllByRole("link", { name: /USD 35.00/ }).every((item) => item.getAttribute("href") === "/payments/receipt-1")).toBe(true);
    expect(paymentHooks.usePayments).toHaveBeenCalledWith(true, "customer-1", { limit: 101, offset: 0 });
    expect(screen.getAllByText("USD 75.00").length).toBeGreaterThan(0);
  });

  it("does not turn absent related evidence into fabricated relationships or zero", () => {
    vi.mocked(jobHooks.useJobs).mockReturnValue(query({ items: [], total_count: 0 }) as never);
    vi.mocked(schedulingHooks.useAppointments).mockReturnValue(query({ items: [] }) as never);
    vi.mocked(estimateHooks.useEstimates).mockReturnValue(query({ items: [] }) as never);
    vi.mocked(invoiceHooks.useInvoiceWorkspace).mockReturnValue(query([]) as never);
    vi.mocked(invoiceHooks.useCustomerBalance).mockReturnValue({ data: undefined, isLoading: false, isError: false, isSuccess: true } as never);
    vi.mocked(paymentHooks.usePayments).mockReturnValue(query([]) as never);
    vi.mocked(sourceHistoryHooks.useHcpCustomerSourceHistory).mockReturnValue({ data: undefined, isLoading: false, isError: true, isSuccess: false } as never);
    render(<MemoryRouter><CustomerOperationsPanel customerId="customer-1" locations={[]} /></MemoryRouter>);
    expect(screen.getByText("No Jobs are linked to this Customer.")).toBeInTheDocument();
    expect(screen.getByText(/Balance evidence unavailable/)).toBeInTheDocument();
    expect(screen.getByText("Historical data is still being imported/reconciled.")).toBeInTheDocument();
  });

  it("marks the workspace partial when an owning domain is unavailable", () => {
    vi.mocked(estimateHooks.useEstimates).mockReturnValue({ data: undefined, isLoading: false, isError: true, isSuccess: false } as never);
    render(<MemoryRouter><CustomerOperationsPanel customerId="customer-1" locations={[]} /></MemoryRouter>);
    expect(screen.getByText("Related work is partial")).toBeInTheDocument();
    expect(screen.getByText(/do not treat missing sections or amounts as complete/i)).toBeInTheDocument();
  });

  it("warns when native AR does not represent complete historical evidence", () => {
    vi.mocked(invoiceHooks.useCustomerBalance).mockReturnValue(query({ currency: "USD", open_balance: "75.00", native_invoice_count: 1, applied_payment_total: "25.00", unapplied_receipt_total: "0.00", legacy_evidence_incomplete: true, as_of: "2026-09-12", evidence_classifications: [{ company_id: "company-1", customer_id: "customer-1", source_system: "acp_native", source_record_identity: "customer-1", as_of: "2026-09-12", acquired_at: null, evidence_digest: "a", completeness: "partial", conflict_state: "none", classification: "PARTIAL", authority: "native_invoice_and_receipt_authority" }] }) as never);
    render(<MemoryRouter><CustomerOperationsPanel customerId="customer-1" locations={[]} /></MemoryRouter>);
    fireEvent.click(screen.getByText("Audit & evidence"));
    expect(screen.getByText("Review evidence")).toBeInTheDocument();
  });

  it("does not confuse an unapplied receipt with an Invoice payment", () => {
    render(<MemoryRouter><CustomerOperationsPanel customerId="customer-1" locations={[]} /></MemoryRouter>);
    expect(screen.getByText("Unapplied receipts")).toBeInTheDocument();
    expect(screen.getByText(/Unapplied receipts remain separate Customer credit evidence/)).toBeInTheDocument();
  });

  it("labels a failed Customer balance read unavailable without showing zero", () => {
    vi.mocked(invoiceHooks.useCustomerBalance).mockReturnValue({ data: undefined, isLoading: false, isError: true, isSuccess: false } as never);
    render(<MemoryRouter><CustomerOperationsPanel customerId="customer-1" locations={[]} /></MemoryRouter>);
    expect(screen.getByText("Balance evidence unavailable")).toBeInTheDocument();
    expect(screen.getByText(/No zero balance is inferred/)).toBeInTheDocument();
  });

  it.each([["HISTORICAL_SOURCE_EVIDENCE", "Historical source evidence"], ["STALE", "Source evidence is stale"], ["CONFLICTING", "Evidence conflicts"], ["PARTIAL", "Evidence is partial"], ["UNAVAILABLE", "Evidence unavailable"]])("renders source classification %s without exposing evidence IDs", (classification, label) => {
    vi.mocked(invoiceHooks.useCustomerBalance).mockReturnValue(query({ currency: "USD", open_balance: "75.00", native_invoice_count: 1, applied_payment_total: "25.00", unapplied_receipt_total: "0.00", legacy_evidence_incomplete: false, as_of: "2026-09-12", evidence_classifications: [{ company_id: "company-1", customer_id: "customer-1", source_system: "acp_native", classification: "CURRENT_AUTHORITATIVE", completeness: "complete", conflict_state: "none", source_record_identity: "customer-1", as_of: "2026-09-12", acquired_at: null, evidence_digest: "native-secret-id", authority: "native_invoice_and_receipt_authority" }, { company_id: "company-1", customer_id: "customer-1", source_system: "housecall_pro", classification, completeness: classification === "PARTIAL" ? "partial" : "complete", conflict_state: classification === "CONFLICTING" ? "conflicting" : "none", source_record_identity: "protected-source-id", as_of: "2026-08-31", acquired_at: "2026-09-01T00:00:00Z", evidence_digest: "protected-digest", authority: "historical_source_evidence_only" }] }) as never);
    render(<MemoryRouter><CustomerOperationsPanel customerId="customer-1" locations={[]} /></MemoryRouter>);
    expect(screen.getByText(label)).toBeInTheDocument();
    expect(screen.queryByText("protected-source-id")).not.toBeInTheDocument();
    expect(screen.queryByText("protected-digest")).not.toBeInTheDocument();
  });

  it("pages without skipping dates or exceeding the Scheduling range", () => {
    const hook = vi.mocked(schedulingHooks.useAppointments);
    hook.mockReturnValue(query({ items: [], total_count: 101, page_size: 100 }) as never);
    const view = render(<MemoryRouter><CustomerOperationsPanel customerId="customer-1" locations={[]} /></MemoryRouter>);
    const latest = () => hook.mock.calls.at(-1)![0];
    const first = latest();
    expect(first).toMatchObject({ page: 1, customerId: "customer-1", includeUnscheduled: true });
    expect(Date.parse(first.endAt) - Date.parse(first.startAt)).toBe(91 * 86400000);
    fireEvent.click(screen.getByRole("button", { name: "More appointments" }));
    expect(latest()).toEqual({ ...first, page: 2 });
    fireEvent.click(screen.getByRole("button", { name: "Earlier dates" }));
    expect(latest()).toMatchObject({ page: 1, endAt: first.startAt });
    fireEvent.click(screen.getByRole("button", { name: "Later dates" }));
    expect(latest()).toEqual(first);
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "2024-02-29" } });
    expect(latest().startAt).toBe("2024-02-29T00:00:00.000Z");
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "9999-12-31" } });
    expect(latest().startAt).toBe("2024-02-29T00:00:00.000Z");
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "9999-10-01" } });
    expect(latest().endAt).toBe("9999-12-31T00:00:00.000Z");
    expect(screen.getByRole("button", { name: "Later dates" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "0001-01-01" } });
    expect(screen.getByRole("button", { name: "Earlier dates" })).toBeDisabled();
    view.rerender(<MemoryRouter><CustomerOperationsPanel customerId="customer-2" locations={[]} /></MemoryRouter>);
    expect(latest()).toEqual({ ...first, customerId: "customer-2" });
  });

  it("hides cached history and native domain rows once permissions are lost", () => {
    vi.mocked(auth.useHasPermission).mockReturnValue(false);
    vi.mocked(sourceHistoryHooks.useHcpCustomerSourceHistory).mockReturnValue(
      query({ source_customer_id: "old", counts: {}, historical_contact: { display_name: "Hidden contact" } }) as never,
    );
    render(<MemoryRouter><CustomerOperationsPanel customerId="customer-1" locations={[]} /></MemoryRouter>);
    expect(screen.queryByText("Hidden contact")).toBeNull();
    expect(screen.queryByText(/JOB-CURRENT|JOB-HISTORY|INV-1|APT-1|EST-1/)).toBeNull();
    expect(sourceHistoryHooks.useHcpCustomerSourceHistory).toHaveBeenLastCalledWith("customer-1", false);
  });

  it("pages job groups and estimates independently and resets for another customer", () => {
    const jobs = vi.mocked(jobHooks.useJobs);
    const estimates = vi.mocked(estimateHooks.useEstimates);
    jobs.mockReturnValue(query({ items: [], total_count: 26 }) as never);
    estimates.mockReturnValue(query({ items: [], total: 26 }) as never);
    const view = render(<MemoryRouter><CustomerOperationsPanel customerId="customer-1" locations={[]} /></MemoryRouter>);
    fireEvent.click(screen.getByRole("button", { name: "More historical jobs" }));
    fireEvent.click(screen.getByRole("button", { name: "More estimates" }));
    expect(jobs.mock.calls.at(-2)?.[0].page).toBe(1);
    expect(jobs.mock.calls.at(-1)?.[0].page).toBe(2);
    expect(estimates).toHaveBeenLastCalledWith(undefined, "customer-1", true, 25, 25);
    view.rerender(<MemoryRouter><CustomerOperationsPanel customerId="customer-2" locations={[]} /></MemoryRouter>);
    expect(jobs.mock.calls.at(-1)?.[0].page).toBe(1);
    expect(estimates).toHaveBeenLastCalledWith(undefined, "customer-2", true, 25, 0);
  });

  it("keeps the next receipt off the first page and retrieves it at offset 100", () => {
    const hook = vi.mocked(paymentHooks.usePayments);
    const receipts = Array.from({ length: 101 }, (_, index) => ({
      id: "receipt-" + index, customer_id: "customer-1", currency: "USD", status: "applied",
      captured_at: "2026-06-01T00:00:00Z", captured_amount: index === 100 ? "4321.00" : "1.00",
      available_amount: "0.00", applied_amount: "1.00",
    }));
    hook.mockImplementation((_enabled, _id, page) => query(receipts.slice(page?.offset ?? 0)) as never);
    render(<MemoryRouter><CustomerOperationsPanel customerId="customer-1" locations={[]} /></MemoryRouter>);
    expect(screen.queryByText(/4321.00/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "More payments" }));
    expect(hook).toHaveBeenLastCalledWith(true, "customer-1", { limit: 101, offset: 100 });
    expect(screen.getAllByText(/4321.00/).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "More payments" })).toBeDisabled();
  });
});
