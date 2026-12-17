import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { QboCutoverRoute } from "./QboCutoverRoute";
import * as evidenceHooks from "../hooks/useQboAccountingEvidence";
import * as applicationHooks from "../hooks/useQboNativeApplication";

let permissions = new Set([
  "COMPANY_ACCOUNTING_REPORT_READ",
  "COMPANY_ACCOUNTING_RECONCILE",
]);
vi.mock("../auth", () => ({
  useHasPermission: (permission: string) => permissions.has(permission),
}));
vi.mock("../hooks/useQboAccountingEvidence");
vi.mock("../hooks/useQboNativeApplication");

const amount = (value: string) => ({
  amount: value,
  currency: "USD",
  state: "available" as const,
});
const source = {
  contract_version: "qbo-accounting-evidence/v1",
  source: "quickbooks_online" as const,
  mode: "historical" as const,
  provider_environment: "historical_control" as const,
  company_identity_sha256: "c".repeat(64),
  company_info_verified_at: "2026-09-30T12:00:00Z",
  source_manifest_sha256: "m".repeat(64),
  completeness: "partial" as const,
  accounting_basis: "accrual" as const,
  as_of: "2026-09-30T23:59:59Z",
  acquired_at: "2026-10-01T12:00:00Z",
  refresh_state: "available" as const,
  snapshot_id: "snapshot-1",
  snapshot_digest: "d".repeat(64),
  limitations: ["opening_control_not_admitted"],
  accounts: [
    {
      source_id: "account-1",
      name: "Accounts Receivable",
      account_type: "Accounts Receivable",
      account_subtype: null,
      balance: amount("500.00"),
    },
  ],
  invoices: [
    {
      source_id: "invoice-1",
      document_number: "INV-101",
      customer_label: "Sanitized Customer",
      transaction_date: "2026-09-01",
      due_date: "2026-09-30",
      source_status: "Open",
      total: amount("600.00"),
      open_balance: amount("500.00"),
    },
  ],
  bills: [
    {
      source_id: "bill-1",
      document_number: "BILL-22",
      vendor_label: "Sanitized Vendor",
      transaction_date: "2026-09-03",
      due_date: "2026-10-03",
      source_status: "Open",
      total: amount("300.00"),
      open_balance: amount("250.00"),
    },
  ],
  ar: {
    total_open: amount("500.00"),
    invoice_evidence_count: 1,
    open_invoice_count: 1,
    closed_invoice_count: 0,
    current: amount("500.00"),
    overdue: amount("0.00"),
  },
  payments: [],
  reports: [],
  conflicts: [],
  mutation_authority: "none" as const,
};

describe("QboCutoverRoute", () => {
  beforeEach(() => {
    permissions = new Set([
      "COMPANY_ACCOUNTING_REPORT_READ",
      "COMPANY_ACCOUNTING_RECONCILE",
    ]);
    vi.mocked(evidenceHooks.useQboAccountingEvidence).mockReturnValue({
      data: source,
      isLoading: false,
      isError: false,
    } as unknown as ReturnType<typeof evidenceHooks.useQboAccountingEvidence>);
    vi.mocked(evidenceHooks.useQboSourceBackedArSummary).mockReturnValue({
      data: { net_open_ar: "450.00", currency: "USD" },
      isLoading: false,
      isError: false,
    } as ReturnType<typeof evidenceHooks.useQboSourceBackedArSummary>);
    vi.mocked(applicationHooks.useQboApplicationLedger).mockReturnValue({
      data: {
        source_evidence: {
          available: true,
          reason: null,
          acquired_at: "2026-10-01T12:00:00Z",
          total_source_records: 3,
          source_families: [],
        },
        transaction_family_readiness: {
          state: "HOLD_OR_PARTIAL_READINESS",
          reason: null,
          readiness_digest: "a".repeat(64),
          native_financial_mutation_authority: "none",
          families: [
            {
              family: "invoice",
              source_count: 3,
              readiness_state: "EVIDENCE_ADMISSION_READY",
              state_counts: { EVIDENCE_ADMISSION_READY: 3 },
              family_plan_disposition:
                "HOLD_PENDING_NATIVE_TRANSACTION_CONTRACT",
              native_application_disposition:
                "NATIVE_FINANCIAL_APPLICATION",
              maximum_readiness_state: "NATIVE_APPLICATION_VERIFIED",
              family_readiness_digest: "b".repeat(64),
            },
          ],
        },
        families: [],
        last_execution: { total_dispositions: 0, last_applied_at: null },
        admission_run: {
          id: "run-1",
          branch_id: "branch-1",
          source_run_id: "source-run-1",
          source_manifest_sha256: "m".repeat(64),
          package_digest: "p".repeat(64),
          authority_digest: "a".repeat(64),
          status: "COMPLETED",
          created_at: "2026-10-01T12:00:00Z",
          completed_at: "2026-10-01T13:00:00Z",
          completion_receipt_digest: "c".repeat(64),
          phase_graph_version: 1,
          disposition_state: "DISPOSITION_PACKAGE_READY",
          native_verification: {
            phase_graph_version: 2,
            state: "REVIEW_REQUIRED",
            receipt_digest: null,
            missing_phases: [
              "native_application_execution",
              "authenticated_native_readback",
              "post_admission_verification",
            ],
          },
          independent_phase_commits: true,
          rollback_performed: false,
          phases: Array.from({ length: 12 }, (_, index) => ({
            phase_name: `phase_${index + 1}`,
            phase_order: index + 1,
            attempt: 1,
            state: index === 11 ? "FAILED" : "COMPLETED",
            result_counts: index === 11 ? null : { processed: index + 1 },
            result_digest: index === 11 ? null : String(index).padStart(64, "0"),
            reason_digest: index === 11 ? "f".repeat(64) : null,
            recorded_at: "2026-10-01T12:30:00Z",
          })),
        },
        qbo_write_performed: false,
        accounting_posting_performed: false,
      },
      isLoading: false,
      isError: false,
    } as unknown as ReturnType<
      typeof applicationHooks.useQboApplicationLedger
    >);
    vi.mocked(applicationHooks.useQboReviewQueue).mockReturnValue({
      data: [
        {
          id: "review-1",
          source_family: "invoice",
          provider_record_id: "source-invoice-1",
          reference_number: "INV-101",
          source_date: "2026-09-01",
          source_amount: "600.00",
          source_entity_names: ["Sanitized Customer"],
          candidate_native_ids: [],
          conflicting_fields: ["amount"],
          exact_conflict: "Source and native amounts differ.",
          affected_dependents: [],
          provider_version: "1",
          allowed_actions: [
            { action: "HOLD_FOR_ACCOUNTANT", required_authority: "ACCOUNTANT" },
          ],
          current_decision: null,
          unlocks: 1,
          state: "OPEN",
        },
      ],
      isLoading: false,
      isError: false,
    } as unknown as ReturnType<typeof applicationHooks.useQboReviewQueue>);
  });

  const renderRoute = (entry = "/accounting/quickbooks-cutover") =>
    render(
      <MemoryRouter initialEntries={[entry]}>
        <QboCutoverRoute />
      </MemoryRouter>,
    );

  it("shows source custody, cutoff, provenance, and limitations without credentials", () => {
    renderRoute();
    expect(
      screen.getByRole("heading", { name: "QuickBooks Cutover" }),
    ).toBeVisible();
    expect(screen.getByText(/3 records acquired/i)).toBeVisible();
    expect(screen.getByText("2026-09-30")).toBeVisible();
    expect(screen.getByText("Opening control not admitted")).toBeVisible();
    expect(screen.getByText("Evidence admission ready")).toBeVisible();
    expect(screen.getByText(/receipt-bound summary b{12}/i)).toBeVisible();
    expect(
      screen.queryByText(/access token|client secret/i),
    ).not.toBeInTheDocument();
  });

  it("keeps unsupported opening authority unavailable and never manufactures a balanced package", () => {
    renderRoute();
    fireEvent.click(screen.getByRole("button", { name: "Opening Balances" }));
    expect(
      screen.getByText(
        /Opening Trial Balance review is not yet authoritative/i,
      ),
    ).toBeVisible();
    expect(
      screen.getByText(/not converted into debits or credits/i),
    ).toBeVisible();
    expect(
      screen.getByText(/No plug or unexplained difference is hidden/i),
    ).toBeVisible();
    expect(
      screen.queryByRole("button", { name: /approve/i }),
    ).not.toBeInTheDocument();
  });

  it("provides source A/R, A/P, and accountant exception drill-down without claiming a control tie", () => {
    renderRoute();
    fireEvent.click(screen.getByRole("button", { name: "A/R" }));
    expect(screen.getByText("$450.00")).toBeVisible();
    expect(screen.getByText("Sanitized Customer")).toBeVisible();
    expect(screen.getByText(/not an ACP control-account tie/i)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "A/P" }));
    expect(screen.getByText("Sanitized Vendor")).toBeVisible();
    expect(
      screen.getByText(/A\/P control reconciliation is unavailable/i),
    ).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Exceptions" }));
    expect(screen.getByText("Source and native amounts differ.")).toBeVisible();
    expect(screen.getByText(/Required authority: Accountant/i)).toBeVisible();
    expect(
      screen.getByRole("link", { name: /Open governed exception decisions/i }),
    ).toHaveAttribute("href", "/accounting/quickbooks-migration");
  });

  it("enforces report and reconciliation permissions", () => {
    permissions = new Set();
    const { rerender } = renderRoute();
    expect(
      screen.getByText(/Accounting report permission is required/i),
    ).toBeVisible();
    permissions = new Set(["COMPANY_ACCOUNTING_REPORT_READ"]);
    rerender(
      <MemoryRouter>
        <QboCutoverRoute />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Exceptions" }));
    expect(
      screen.getByText(/reconciliation permission is required/i),
    ).toBeVisible();
  });

  it("shows read-only migration checkpoints, exact receipts, holds, and missing verification evidence", () => {
    renderRoute("/accounting/quickbooks-cutover?section=migration");
    expect(
      screen.getByRole("heading", { name: "Governed migration identity" }),
    ).toBeVisible();
    expect(screen.getByText("run-1")).toBeVisible();
    expect(screen.getByText("p".repeat(64))).toBeVisible();
    expect(screen.getByText(/Browser execution is disabled/i)).toBeVisible();
    expect(screen.queryByRole("button", { name: /execute|post/i })).not.toBeInTheDocument();
    expect(screen.getByText("Page 1 of 2 · 12 phase fact(s)")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Next phases" }));
    expect(screen.getByText("Page 2 of 2 · 12 phase fact(s)")).toBeVisible();
    expect(screen.getByText(/Native application execution/i)).toBeVisible();
    expect(screen.getByText(/Authenticated native readback/i)).toBeVisible();
    expect(
      screen.getByText(/No zero variance is inferred/i),
    ).toBeVisible();
    expect(
      screen.getAllByText("Unavailable", { selector: "dd" }).length,
    ).toBeGreaterThan(0);
    expect(
      screen.queryByText(/authorization_value|bearer ey|client secret|access token/i),
    ).not.toBeInTheDocument();
  });

  it("persists family and phase filters in the route query", () => {
    const first = renderRoute(
      "/accounting/quickbooks-cutover?section=source&familyState=EVIDENCE_ADMISSION_READY",
    );
    expect(
      screen.getByLabelText("Transaction family readiness filter"),
    ).toHaveValue("EVIDENCE_ADMISSION_READY");
    first.unmount();
    renderRoute(
      "/accounting/quickbooks-cutover?section=migration&phaseState=FAILED",
    );
    expect(screen.getByLabelText("Migration phase state filter")).toHaveValue(
      "FAILED",
    );
    expect(screen.getByText("Phase 12")).toBeVisible();
    expect(screen.queryByText("Phase 1")).not.toBeInTheDocument();
  });
});
