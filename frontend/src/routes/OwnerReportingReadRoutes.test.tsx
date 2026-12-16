import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AccountsPayableRoute } from "./AccountsPayableRoute";
import { PayrollRoute } from "./PayrollRoute";

let permissions = new Set<string>();
const apMocks = vi.hoisted(() => ({
  aging: vi.fn(() => ({ isPending: false, isError: false, data: { as_of: "2026-12-16", items: [], total: 0, limit: 100, offset: 0, next_offset: null, completeness: "complete", issues: [] } })),
  vendors: vi.fn(() => ({ isPending: false, isError: false, data: [] })),
  mappings: vi.fn(() => ({ isPending: false, isError: false, data: [] })),
  bills: vi.fn(() => ({ isPending: false, isError: false, data: [] })),
  submitBill: vi.fn(),
  approveBill: vi.fn(),
  matchWorkbench: vi.fn((props: { canReview: boolean }) =>
    props.canReview ? "Review matching evidence" : "Read-only matching evidence"),
}));

vi.mock("../auth", () => ({
  useAuth: () => ({
    user: { id: "owner-user" },
    activeCompany: {
      id: "company-1",
      default_branch_id: "branch-1",
      branches: [{ id: "branch-1", name: "Main Branch" }],
    },
  }),
  useHasPermission: (code: string) => permissions.has(code),
}));
vi.mock("../features/administration/hooks", () => ({
  useMemberships: () => ({ isPending: false, isError: false, data: [] }),
}));
vi.mock("../hooks/useAccountingOperations", () => ({
  useAccountingAccounts: () => ({ isPending: false, isError: false, data: [] }),
}));
vi.mock("../hooks/usePayroll", () => ({
  useHistoricalPayroll: () => ({ data: undefined, isPending: false, isError: false }),
  usePayrollPolicy: () => ({
    isPending: false,
    isError: false,
    data: { configured: false, policy: null, drafts: [] },
  }),
  usePayrollPolicyActions: () => ({
    draft: { mutateAsync: vi.fn(), isPending: false },
    approve: { mutateAsync: vi.fn(), isPending: false },
  }),
  usePayrollOperationsSummary: () => ({
    isPending: false,
    isError: false,
    data: {
      blocker_count: 0,
      history_ready: false,
      aggregate_approved_gross: "0.00",
      aggregate_approved_net: "0.00",
      reconciliation_state: "incomplete",
      provider_readiness: { filing: "not_configured", payment: "not_configured", remittance: "not_configured" },
      run_counts: {}, member_dispositions: {}, payment_counts: {}, remittance_counts: {}, reporting_counts: {}, statement_counts: {}, adjustment_counts: {},
    },
  }),
  usePayrollReports: () => ({ isPending: false, isError: false, data: [] }),
  usePayrollOperatingRegisters: () => ({ isPending: false, isError: false, data: [] }),
  usePayrollPaperChecks: () => ({ isPending: false, isError: false, data: [] }),
  useAdministrativePayStatements: () => ({ isPending: false, isError: false, data: [] }),
  useComplianceSchemas: () => ({ isPending: false, isError: false, data: [] }),
  usePayrollPeriodOperations: () => ({ isLoading: false, isError: false, data: undefined }),
  usePayrollRunActions: () => ({
    assemble: { mutateAsync: vi.fn(), isPending: false },
    calculate: { mutateAsync: vi.fn(), isPending: false },
    review: { mutateAsync: vi.fn(), isPending: false },
    acceptReview: { mutateAsync: vi.fn(), isPending: false },
    approve: { mutateAsync: vi.fn(), isPending: false },
    close: { mutateAsync: vi.fn(), isPending: false },
    issuePaperCheck: { mutateAsync: vi.fn(), isPending: false },
    voidPaperCheck: { mutateAsync: vi.fn(), isPending: false },
    reissuePaperCheck: { mutateAsync: vi.fn(), isPending: false },
  }),
}));
vi.mock("../hooks/useWorkdayTime", () => ({
  useCreatePayPeriod: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useCurrentPayPeriod: () => ({ isLoading: false, isError: false, data: undefined }),
  usePayPeriods: () => ({ isLoading: false, isError: false, data: [] }),
}));
vi.mock("../hooks/useAccountsPayable", () => ({
  useAPAging: apMocks.aging,
  useAPVendors: apMocks.vendors,
  useAPMappings: apMocks.mappings,
  useAPBills: apMocks.bills,
  useAPMutations: () => ({
    createVendor: { mutateAsync: vi.fn(), isPending: false },
    createMapping: { mutateAsync: vi.fn(), isPending: false },
    createBill: { mutateAsync: vi.fn(), isPending: false },
    submitBill: { mutateAsync: apMocks.submitBill, isPending: false },
    approveBill: { mutateAsync: apMocks.approveBill, isPending: false },
    createCredit: { mutateAsync: vi.fn(), isPending: false },
    applyCredit: { mutateAsync: vi.fn(), isPending: false },
    recordDisbursement: { mutateAsync: vi.fn(), isPending: false },
    applyDisbursement: { mutateAsync: vi.fn(), isPending: false },
  }),
}));
vi.mock("../components/purchasing/ProcurementMatchWorkbench", () => ({
  ProcurementMatchWorkbench: apMocks.matchWorkbench,
}));

describe("owner reporting read routes", () => {
  beforeEach(() => { permissions = new Set(); vi.clearAllMocks(); });

  it("renders Payroll Administration with reporting-read alone", () => {
    permissions.add("COMPANY_PAYROLL_REPORTING_READ");
    render(<MemoryRouter><PayrollRoute /></MemoryRouter>);
    expect(screen.getByRole("heading", { name: "Payroll Administration" })).toBeVisible();
  });

  it("renders Accounts Payable reporting with report-read alone", () => {
    permissions.add("COMPANY_ACCOUNTS_PAYABLE_REPORT_READ");
    render(<AccountsPayableRoute />);
    expect(screen.getByRole("heading", { name: "Accounts Payable" })).toBeVisible();
    expect(apMocks.aging).toHaveBeenCalledWith(expect.any(String), 0, true);
    expect(apMocks.matchWorkbench).not.toHaveBeenCalled();
    expect(apMocks.vendors).toHaveBeenCalledWith(false);
    expect(apMocks.bills).toHaveBeenCalledWith(false);
  });

  it("does not request AP reporting for operational-read alone", () => {
    permissions.add("COMPANY_ACCOUNTS_PAYABLE_READ");
    render(<AccountsPayableRoute />);
    expect(screen.getByRole("heading", { name: "Accounts Payable" })).toBeVisible();
    expect(apMocks.aging).toHaveBeenCalledWith(expect.any(String), 0, false);
    expect(apMocks.matchWorkbench).toHaveBeenCalled();
    expect(apMocks.matchWorkbench.mock.calls[0]?.[0]).toEqual(
      expect.objectContaining({ canReview: false }),
    );
    expect(apMocks.vendors).toHaveBeenCalledWith(true);
    expect(apMocks.bills).toHaveBeenCalledWith(true);
  });

  it("keeps both routes fail-closed without an accepted read permission", () => {
    const payroll = render(<MemoryRouter><PayrollRoute /></MemoryRouter>);
    expect(screen.getByText(/not authorized to view Payroll/i)).toBeVisible();
    payroll.unmount();
    render(<AccountsPayableRoute />);
    expect(screen.getByText(/not authorized to view Accounts Payable/i)).toBeVisible();
  });

  it("renders persistent bills with permission-separated transitions", () => {
    permissions = new Set([
      "COMPANY_ACCOUNTS_PAYABLE_READ",
      "COMPANY_ACCOUNTS_PAYABLE_BILL_PREPARE",
    ]);
    apMocks.vendors.mockReturnValue({
      isPending: false,
      isError: false,
      data: [{ id: "vendor-1", display_name: "Synthetic Supply" }],
    } as never);
    apMocks.bills.mockReturnValue({
      isPending: false,
      isError: false,
      data: [{
        id: "bill-1",
        vendor_id: "vendor-1",
        bill_number: "BILL-0001",
        vendor_document_number: "SYN-100",
        due_date: "2026-12-31",
        open_amount: "125.00",
        currency: "USD",
        status: "draft",
        accounting_status: "pending",
        version: 1,
      }],
    } as never);
    render(<AccountsPayableRoute />);
    expect(screen.getByText(/BILL-0001 · Synthetic Supply/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Submit for approval" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Approve bill" })).not.toBeInTheDocument();
  });
});
