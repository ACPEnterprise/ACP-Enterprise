import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as hooks from "../hooks/useAccountingOperations";
import { AccountingApReconciliationRoute } from "./AccountingApReconciliationRoute";

let permissions = new Set<string>();
vi.mock("../auth", () => ({ useAuth: () => ({ activeCompany: { timezone: "America/New_York" } }), useHasPermission: (code: string) => permissions.has(code) }));
vi.mock("../hooks/useAccountingOperations");

const projection = {
  company_id: "company-1", branch_id: null, included_branch_ids: ["branch-1"], as_of: "2026-12-16", currency: "USD",
  state: "RECONCILED", native_subledger_balance: "850.00", native_control_balance: "850.00", variance: "0.00",
  bill_count: 7, entry_count: 12, application_count: 4, control_line_count: 8, evidence_exceptions: [],
  operational_restriction: "NONE", external_payment_action: false,
  source_archive: { included_in_native_balance: false, authority: "READ_ONLY_SOURCE_ARCHIVE", disclosure: "Historical QuickBooks source archive amounts are excluded." },
};

describe("AccountingApReconciliationRoute", () => {
  beforeEach(() => {
    permissions = new Set(["COMPANY_ACCOUNTING_READ", "COMPANY_ACCOUNTING_RECONCILE"]);
    vi.mocked(hooks.useAccountingApReconciliation).mockReturnValue({ data: projection, isPending: false, isError: false } as never);
  });

  it("renders native totals, exact evidence scope, and no-payment boundary", () => {
    render(<AccountingApReconciliationRoute />);
    expect(screen.getAllByText("$850.00")).toHaveLength(2);
    expect(screen.getByText(/7 bills · 12 A\/P entries · 4 applications · 8 posted control lines/i)).toBeInTheDocument();
    expect(screen.getByText(/External payment action: no/i)).toBeInTheDocument();
    expect(screen.getByText(/Included in native balance: no/i)).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("withholds all amounts when evidence is incomplete", () => {
    vi.mocked(hooks.useAccountingApReconciliation).mockReturnValue({ data: { ...projection, state: "INCOMPLETE_EVIDENCE", currency: null, native_subledger_balance: null, native_control_balance: null, variance: null, evidence_exceptions: ["ORPHAN_AP_APPLICATION_EVIDENCE"], operational_restriction: "AFFECTED_AP_OPERATIONS_HELD" }, isPending: false, isError: false } as never);
    render(<AccountingApReconciliationRoute />);
    expect(screen.getAllByText("Unavailable")).toHaveLength(3);
    expect(screen.getByText(/orphan ap application evidence/i)).toBeInTheDocument();
    expect(screen.getByText(/Balances and variance are withheld/i)).toBeInTheDocument();
  });

  it("requires reconciliation authority", () => {
    permissions.delete("COMPANY_ACCOUNTING_RECONCILE");
    render(<AccountingApReconciliationRoute />);
    expect(screen.getByText(/reconciliation permission is required/i)).toBeInTheDocument();
  });
});
