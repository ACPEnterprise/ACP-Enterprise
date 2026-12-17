import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as hooks from "../hooks/useAccountingOperations";
import { AccountingArReconciliationRoute } from "./AccountingArReconciliationRoute";

let permissions = new Set<string>();
vi.mock("../auth", () => ({ useAuth: () => ({ activeCompany: { timezone: "America/New_York" } }), useHasPermission: (code: string) => permissions.has(code) }));
vi.mock("../hooks/useAccountingOperations");

const projection = {
  company_id: "company-1",
  branch_id: null,
  included_branch_ids: ["branch-1", "branch-2"],
  as_of: "2026-12-16",
  currency: "USD",
  state: "RECONCILED",
  native_subledger_balance: "1250.00",
  native_control_balance: "1250.00",
  variance: "0.00",
  invoice_count: 9,
  entry_count: 12,
  control_line_count: 8,
  evidence_exceptions: [],
  operational_restriction: "NONE",
  source_archive: { included_in_native_balance: false, authority: "READ_ONLY_SOURCE_ARCHIVE", disclosure: "Historical source archive amounts are excluded from native A/R arithmetic." },
};

describe("AccountingArReconciliationRoute", () => {
  beforeEach(() => {
    permissions = new Set(["COMPANY_ACCOUNTING_READ", "COMPANY_ACCOUNTING_RECONCILE"]);
    vi.mocked(hooks.useAccountingArReconciliation).mockReturnValue({ data: projection, isPending: false, isError: false } as never);
  });

  it("renders exact reconciled native totals and the source boundary", () => {
    render(<AccountingArReconciliationRoute />);
    expect(screen.getAllByText("$1,250.00")).toHaveLength(2);
    expect(screen.getByText("$0.00")).toBeInTheDocument();
    expect(screen.getByText(/9 invoices · 12 A\/R entries · 8 posted control lines/i)).toBeInTheDocument();
    expect(screen.getByText(/Included in native balance: no/i)).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("withholds amounts for incomplete multi-currency evidence", () => {
    vi.mocked(hooks.useAccountingArReconciliation).mockReturnValue({ data: { ...projection, state: "INCOMPLETE_EVIDENCE", currency: null, native_subledger_balance: null, native_control_balance: null, variance: null, evidence_exceptions: ["MULTI_CURRENCY_OR_CHART_CURRENCY_CONFLICT"], operational_restriction: "AFFECTED_AR_OPERATIONS_HELD" }, isPending: false, isError: false } as never);
    render(<AccountingArReconciliationRoute />);
    expect(screen.getAllByText("Unavailable")).toHaveLength(3);
    expect(screen.getByText(/multi currency or chart currency conflict/i)).toBeInTheDocument();
    expect(screen.getByText(/Balances and variance are withheld/i)).toBeInTheDocument();
  });

  it("discloses a variance and affected-operation hold", () => {
    vi.mocked(hooks.useAccountingArReconciliation).mockReturnValue({ data: { ...projection, state: "VARIANCE", native_control_balance: "1200.00", variance: "-50.00", operational_restriction: "AFFECTED_AR_OPERATIONS_HELD" }, isPending: false, isError: false } as never);
    render(<AccountingArReconciliationRoute />);
    expect(screen.getByText("-$50.00")).toBeInTheDocument();
    expect(screen.getByText(/affected ar operations held/i)).toBeInTheDocument();
  });

  it("fails closed without reconciliation authority", () => {
    permissions.delete("COMPANY_ACCOUNTING_RECONCILE");
    render(<AccountingArReconciliationRoute />);
    expect(screen.getByText(/reconciliation permission is required/i)).toBeInTheDocument();
  });
});
