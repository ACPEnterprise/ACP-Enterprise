import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useAccountingAccounts } from "../hooks/useAccountingOperations";
import * as ap from "../hooks/useAccountsPayable";
import { AccountsPayableRoute } from "./AccountsPayableRoute";

let permissions = new Set<string>();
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
  useMemberships: () => query([
    { id: "membership-2", user_id: "approver-user", status: "active", display_name: "Finance Reviewer" },
  ]),
}));
vi.mock("../hooks/useAccountsPayable");
vi.mock("../hooks/useAccountingOperations", () => ({
  useAccountingAccounts: vi.fn(),
}));
vi.mock("../components/purchasing/ProcurementMatchWorkbench", () => ({
  ProcurementMatchWorkbench: () => <div>Match review</div>,
}));

const query = (data: unknown) => ({ data, isPending: false, isError: false });
const bill = {
  id: "bill-1",
  branch_id: "branch-1",
  vendor_id: "vendor-1",
  bill_number: "BILL-000001",
  vendor_document_number: "INV-100",
  due_date: "2026-12-31",
  open_amount: "125.25",
  currency: "USD",
  status: "submitted",
  accounting_status: "pending",
  version: 2,
};
const submitBill = vi.fn();
const approveBill = vi.fn();
const createCredit = vi.fn();
const applyCredit = vi.fn();
const recordDisbursement = vi.fn();
const applyDisbursement = vi.fn();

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
    createCredit.mockReset().mockResolvedValue({ id: "credit-1" });
    applyCredit.mockReset();
    recordDisbursement.mockReset().mockResolvedValue({ id: "disbursement-1" });
    applyDisbursement.mockReset();
    vi.mocked(ap.useAPAging).mockReturnValue(query({ as_of: "2026-12-16", items: [], total: 0, limit: 100, offset: 0, next_offset: null, completeness: "complete", issues: [] }) as never);
    vi.mocked(ap.useAPVendors).mockReturnValue(query([
      { id: "vendor-1", display_name: "Synthetic Supply", status: "active" },
    ]) as never);
    vi.mocked(ap.useAPMappings).mockReturnValue(query([
      { id: "mapping-1", mapping_key: "supplies", classification: "expense" },
    ]) as never);
    vi.mocked(ap.useAPBills).mockReturnValue(query([
      bill,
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
      createCredit: { mutateAsync: createCredit, isPending: false },
      applyCredit: { mutateAsync: applyCredit, isPending: false },
      recordDisbursement: { mutateAsync: recordDisbursement, isPending: false },
      applyDisbursement: { mutateAsync: applyDisbursement, isPending: false },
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

  it("discloses aging pagination and evidence review instead of truncating", () => {
    vi.mocked(ap.useAPAging).mockReturnValue(query({
      as_of: "2026-12-16",
      items: [{
        vendor_id: "vendor-1", bill_id: "bill-review", bill_number: "BILL-REVIEW",
        bill_date: "2026-01-01", due_date: "2026-01-31", original_amount: "50.00",
        open_amount: null, currency: "USD", days_past_due: 319, status: "posted",
        evidence_status: "unavailable", evidence_issues: ["authoritative_bill_obligation_missing"],
      }],
      total: 101, limit: 100, offset: 0, next_offset: 100,
      completeness: "partial", issues: ["authoritative_bill_obligation_missing"],
    }) as never);
    render(<AccountsPayableRoute />);
    expect(screen.getByText(/Some balances require evidence review/)).toBeVisible();
    expect(screen.getByText(/Showing 1–1 of 101/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Next" })).toBeEnabled();
    expect(screen.getByText(/Unavailable USD/)).toBeVisible();
  });

  it("applies credit evidence and records settlement evidence without payment controls", async () => {
    permissions.add("COMPANY_ACCOUNTS_PAYABLE_CREDIT_MANAGE");
    permissions.add("COMPANY_ACCOUNTS_PAYABLE_DISBURSEMENT_RECORD");
    permissions.add("COMPANY_MEMBERSHIP_READ");
    vi.mocked(ap.useAPBills).mockReturnValue(query([
      bill, { ...bill, id: "eligible", bill_number: "APPROVED", status: "approved", bill_date: "2025-01-01" },
    ]) as never);
    render(<AccountsPayableRoute />);
    expect(screen.queryByRole("option", { name: /BILL-000001/ })).toBeNull();

    fireEvent.change(screen.getByLabelText("Credit bill"), { target: { value: "eligible" } });
    fireEvent.change(screen.getByLabelText("Credit account mapping"), { target: { value: "mapping-1" } });
    fireEvent.change(screen.getByLabelText("Vendor credit number"), { target: { value: "CM-100" } });
    fireEvent.change(screen.getByLabelText("Vendor credit amount"), { target: { value: "25.25" } });
    fireEvent.change(screen.getByLabelText("Vendor credit reason"), { target: { value: "Returned supplies" } });
    applyCredit.mockRejectedValueOnce(new Error("response lost"));
    fireEvent.click(screen.getByRole("button", { name: "Record and apply credit" }));
    expect(await screen.findByText(/Evidence may already be recorded/)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Record and apply credit" }));
    await waitFor(() => expect(applyCredit).toHaveBeenCalledTimes(2));
    expect(createCredit.mock.calls[1]).toEqual(createCredit.mock.calls[0]);
    expect(applyCredit.mock.calls[1]).toEqual(applyCredit.mock.calls[0]);
    await waitFor(() => expect(applyCredit).toHaveBeenCalledWith(expect.objectContaining({ creditId: "credit-1", bill_id: "eligible", amount: "25.25" })));
    expect(screen.getByText(/No payment or money movement occurred/)).toBeVisible();

    fireEvent.change(screen.getByLabelText("Settlement bill"), { target: { value: "eligible" } });
    fireEvent.change(screen.getByLabelText("Settlement approver"), { target: { value: "approver-user" } });
    fireEvent.change(screen.getByLabelText("Settlement amount"), { target: { value: "125.26" } });
    fireEvent.change(screen.getByLabelText("Settlement reference"), { target: { value: "CHECK-100" } });
    fireEvent.click(screen.getByRole("button", { name: "Record and apply evidence" }));
    expect(screen.getByText(/against the open balance/)).toBeVisible();
    expect(recordDisbursement).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("Settlement amount"), { target: { value: "100.00" } });
    applyDisbursement.mockRejectedValueOnce(new Error("response lost"));
    fireEvent.click(screen.getByRole("button", { name: "Record and apply evidence" }));
    expect(await screen.findByText(/Evidence may already be recorded/)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Record and apply evidence" }));
    await waitFor(() => expect(applyDisbursement).toHaveBeenCalledTimes(2));
    expect(recordDisbursement.mock.calls[1]).toEqual(recordDisbursement.mock.calls[0]);
    expect(applyDisbursement.mock.calls[1]).toEqual(applyDisbursement.mock.calls[0]);
    await waitFor(() => expect(applyDisbursement).toHaveBeenCalledWith(expect.objectContaining({ disbursementId: "disbursement-1", bill_id: "eligible", amount: "100.00" })));
    expect(screen.getByText(/did not send money or contact a provider/)).toBeVisible();
  });
});
