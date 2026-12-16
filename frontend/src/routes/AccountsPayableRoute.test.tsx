import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useAccountingAccounts } from "../hooks/useAccountingOperations";
import * as ap from "../hooks/useAccountsPayable";
import { AccountsPayableRoute } from "./AccountsPayableRoute";

let permissions = new Set<string>();
vi.mock("../auth", () => ({
  useAuth: () => ({
    activeCompany: {
      id: "company-1",
      default_branch_id: "branch-1",
      branches: [{ id: "branch-1", name: "Main Branch" }],
    },
  }),
  useHasPermission: (code: string) => permissions.has(code),
}));
vi.mock("../hooks/useAccountsPayable");
vi.mock("../hooks/useAccountingOperations", () => ({
  useAccountingAccounts: vi.fn(),
}));
vi.mock("../components/purchasing/ProcurementMatchWorkbench", () => ({
  ProcurementMatchWorkbench: () => <div>Match review</div>,
}));

const query = (data: unknown) => ({ data, isPending: false, isError: false });
const submitBill = vi.fn();
const approveBill = vi.fn();

describe("AccountsPayableRoute", () => {
  beforeEach(() => {
    permissions = new Set([
      "COMPANY_ACCOUNTS_PAYABLE_READ",
      "COMPANY_ACCOUNTS_PAYABLE_REPORT_READ",
      "COMPANY_ACCOUNTS_PAYABLE_VENDOR_MANAGE",
      "COMPANY_ACCOUNTS_PAYABLE_BILL_PREPARE",
      "COMPANY_ACCOUNTS_PAYABLE_BILL_APPROVE",
    ]);
    submitBill.mockReset();
    approveBill.mockReset();
    vi.mocked(ap.useAPAging).mockReturnValue(query([]) as never);
    vi.mocked(ap.useAPVendors).mockReturnValue(query([
      { id: "vendor-1", display_name: "Synthetic Supply", status: "active" },
    ]) as never);
    vi.mocked(ap.useAPMappings).mockReturnValue(query([
      { id: "mapping-1", mapping_key: "supplies", classification: "expense" },
    ]) as never);
    vi.mocked(ap.useAPBills).mockReturnValue(query([
      {
        id: "bill-1",
        bill_number: "BILL-000001",
        vendor_document_number: "INV-100",
        due_date: "2026-12-31",
        open_amount: "125.25",
        currency: "USD",
        status: "submitted",
        accounting_status: "pending",
        version: 2,
      },
    ]) as never);
    vi.mocked(useAccountingAccounts).mockReturnValue(query([
      { id: "expense-1", code: "6000", name: "Supplies" },
    ]) as never);
    vi.mocked(ap.useAPMutations).mockReturnValue({
      createVendor: { mutateAsync: vi.fn(), isPending: false },
      createMapping: { mutateAsync: vi.fn(), isPending: false },
      createBill: { mutateAsync: vi.fn(), isPending: false },
      submitBill: { mutateAsync: submitBill, isPending: false },
      approveBill: { mutateAsync: approveBill, isPending: false },
    } as never);
  });

  it("renders source-backed bill readback and distinct approval action", async () => {
    render(<AccountsPayableRoute />);
    expect(screen.getByText(/BILL-000001/)).toBeVisible();
    expect(screen.getByText("INV-100")).toBeVisible();
    expect(screen.getByText("125.25 USD")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Approve bill" }));
    await waitFor(() => expect(approveBill).toHaveBeenCalledWith(expect.objectContaining({ id: "bill-1", version: 2 })));
    expect(screen.getByText(/No disbursement or money movement occurred/)).toBeVisible();
  });

  it("does not expose approval to a preparer without approval authority", () => {
    permissions.delete("COMPANY_ACCOUNTS_PAYABLE_BILL_APPROVE");
    render(<AccountsPayableRoute />);
    expect(screen.queryByRole("button", { name: "Approve bill" })).not.toBeInTheDocument();
    expect(screen.getByText("No action")).toBeVisible();
    expect(screen.queryByText("Create account mapping")).not.toBeInTheDocument();
    expect(screen.getByText("Enter vendor bill")).toBeVisible();
  });
});
