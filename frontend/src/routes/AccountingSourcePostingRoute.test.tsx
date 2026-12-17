import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { postAccountingJournal, type AccountingJournal } from "../api/accountingOperations";
import * as accountingHooks from "../hooks/useAccountingOperations";
import * as postingHooks from "../hooks/useAccountingSourcePosting";
import { AccountingSourcePostingRoute } from "./AccountingSourcePostingRoute";

let permissions = new Set<string>();
vi.mock("../auth", () => ({ useAuth: () => ({ activeCompany: { timezone: "America/New_York" } }), useHasPermission: (code: string) => permissions.has(code) }));
vi.mock("../api/accountingOperations", () => ({ postAccountingJournal: vi.fn() }));
vi.mock("../hooks/useAccountingOperations");
vi.mock("../hooks/useAccountingSourcePosting");

const query = (data: unknown) => ({ data, isPending: false, isError: false });
const mutations = {
  createRule: { mutateAsync: vi.fn(), isPending: false },
  approveRule: { mutateAsync: vi.fn(), isPending: false },
  prepare: { mutateAsync: vi.fn(), isPending: false },
  approve: { mutateAsync: vi.fn(), isPending: false },
  finalize: { mutateAsync: vi.fn(), isPending: false },
  readJournal: { mutateAsync: vi.fn(), isPending: false },
  readReceipt: { mutateAsync: vi.fn(), isPending: false },
};

const source = { source_type: "invoice", source_id: "source", source_event_id: "event" };
const journal = {
  id: "journal", version: 4, status: "approved", total_debits: "40.00", total_credits: "40.00",
  lines: [
    { id: "line-1", account_id: "cash", debit: "40.00", credit: "0.00", description: "Cash received" },
    { id: "line-2", account_id: "revenue", debit: "0.00", credit: "40.00", description: "Sale" },
  ],
};
async function resume(status: string) {
  const user = userEvent.setup();
  mutations.readJournal.mutateAsync.mockResolvedValueOnce({ ...journal, status });
  render(<AccountingSourcePostingRoute />);
  await user.selectOptions(screen.getByLabelText("Accounting period"), "period-1");
  await user.type(screen.getByLabelText("Authoritative source ID"), source.source_id);
  await user.type(screen.getByLabelText("Authoritative source event ID"), source.source_event_id);
  await user.click(screen.getByLabelText(/verified this exact source ID/i));
  await user.click(screen.getByRole("button", { name: "Load existing journal" }));
  expect(mutations.readJournal.mutateAsync).toHaveBeenCalledWith({ ...source, period_id: "period-1" });
  expect(mutations.prepare.mutateAsync).not.toHaveBeenCalled();
  expect(await screen.findByText("Cash received")).toBeVisible();
  expect(screen.getByText("4000 · Revenue")).toBeVisible();
  return user;
}

describe("AccountingSourcePostingRoute", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    permissions = new Set([
      "COMPANY_ACCOUNTING_READ",
      "COMPANY_ACCOUNTING_PERIOD_MANAGE",
      "COMPANY_ACCOUNTING_JOURNAL_PREPARE",
    ]);
    vi.mocked(accountingHooks.useAccountingAccounts).mockReturnValue(query([
      { id: "cash", code: "1000", name: "Cash", status: "active" },
      { id: "revenue", code: "4000", name: "Revenue", status: "active" },
    ]) as never);
    vi.mocked(accountingHooks.useAccountingPeriods).mockReturnValue(query([
      { id: "period-1", name: "December", status: "open" },
    ]) as never);
    vi.mocked(postingHooks.useSourcePostingRules).mockReturnValue(query([]) as never);
    vi.mocked(postingHooks.useSourcePostingMutations).mockReturnValue(mutations as never);
  });

  it("lists bill, payment, settlement, and AP reversal authority pairs", () => {
    render(<AccountingSourcePostingRoute />);
    expect(screen.getAllByRole("option", { name: /accounts_payable.bill_approved/ }).length).toBeGreaterThan(0);
    expect(screen.getAllByRole("option", { name: /payment.refund_succeeded/ }).length).toBeGreaterThan(0);
    expect(screen.getAllByRole("option", { name: /payment.settlement_received/ }).length).toBeGreaterThan(0);
    expect(screen.getAllByRole("option", { name: /accounts_payable.bill_reversed/ }).length).toBeGreaterThan(0);
    expect(screen.getAllByRole("option", { name: /accounts_payable.disbursement_reversed/ }).length).toBeGreaterThan(0);
  });

  it("fails closed without accounting read authority", () => {
    permissions.clear();
    render(<AccountingSourcePostingRoute />);
    expect(screen.getByText(/Accounting read permission is required/i)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Create draft rule" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Prepare selected source fact" })).not.toBeInTheDocument();
  });

  it("resets explicit confirmation whenever source authority changes", async () => {
    const user = userEvent.setup();
    render(<AccountingSourcePostingRoute />);
    const confirmation = screen.getByLabelText(/verified this exact source ID/i);
    await user.click(confirmation);
    expect(confirmation).toBeChecked();
    await user.type(screen.getByLabelText("Authoritative source ID"), "source-1");
    expect(confirmation).not.toBeChecked();
  });

  it("separates management, finance approval, and posting permissions", () => {
    vi.mocked(postingHooks.useSourcePostingRules).mockReturnValue(query([{
      id: "rule-1", rule_version: "v1", lifecycle: "draft", source_type: "bill",
      event_type: "accounts_payable.bill_approved", effective_start: "2026-12-01",
      effective_end: null, currency: "USD", rule_digest: "a".repeat(64),
    }]) as never);
    const { unmount } = render(<AccountingSourcePostingRoute />);
    expect(screen.getByRole("button", { name: "Create draft rule" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve exact rule" })).not.toBeInTheDocument();
    unmount();
    permissions = new Set(["COMPANY_ACCOUNTING_READ", "COMPANY_ACCOUNTING_FINANCE_APPROVE"]);
    render(<AccountingSourcePostingRoute />);
    expect(screen.queryByRole("button", { name: "Create draft rule" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve exact rule" })).toBeInTheDocument();
  });

  it("clears exact-authority confirmation for every authority-field change", async () => {
    const user = userEvent.setup();
    render(<AccountingSourcePostingRoute />);
    const confirmation = screen.getByLabelText(/verified this exact source ID/i);
    const fields = [
      screen.getByLabelText("Accounting period"),
      screen.getByLabelText("Authoritative source ID"),
      screen.getByLabelText("Authoritative source event ID"),
    ];

    for (const [index, field] of fields.entries()) {
      await user.click(confirmation);
      expect(confirmation).toBeChecked();
      if (field instanceof HTMLSelectElement) await user.selectOptions(field, "period-1");
      else await user.type(field, `authority-${index}`);
      expect(confirmation).not.toBeChecked();
    }

    await user.click(confirmation);
    await user.selectOptions(screen.getByLabelText("Source type"), "invoice_manual_payment");
    expect(confirmation).not.toBeChecked();
  });

  it("keeps rule management and approval unavailable to a posting-only actor", () => {
    vi.mocked(postingHooks.useSourcePostingRules).mockReturnValue(query([{
      id: "rule-1", rule_version: "v1", lifecycle: "draft", source_type: "bill",
      event_type: "accounts_payable.bill_approved", effective_start: "2026-12-01",
      effective_end: null, currency: "USD", rule_digest: "a".repeat(64),
    }]) as never);
    vi.mocked(postingHooks.useSourcePostingMutations).mockReturnValue(mutations as never);

    // This is intentionally exercised through the permission contract: a finance
    // approver does not inherit journal-post authority.
    permissions = new Set(["COMPANY_ACCOUNTING_READ", "COMPANY_ACCOUNTING_FINANCE_APPROVE"]);
    const { unmount } = render(<AccountingSourcePostingRoute />);
    expect(screen.queryByRole("button", { name: "Post journal and record receipt" })).not.toBeInTheDocument();
    unmount();

    permissions = new Set(["COMPANY_ACCOUNTING_READ", "COMPANY_ACCOUNTING_JOURNAL_POST"]);
    render(<AccountingSourcePostingRoute />);
    expect(screen.queryByRole("button", { name: "Create draft rule" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve source journal" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve exact rule" })).not.toBeInTheDocument();
  });

  it("lets an independent approver review lines without preparing or posting", async () => {
    permissions = new Set(["COMPANY_ACCOUNTING_READ", "COMPANY_ACCOUNTING_FINANCE_APPROVE"]);
    const user = await resume("prepared");
    await user.type(screen.getByLabelText("Finance approval reason"), "Verified");
    await user.click(screen.getByLabelText(/verified this exact source ID/i));
    const approve = screen.getByRole("button", { name: "Approve source journal" });
    expect(approve).toBeDisabled();
    mutations.approve.mutateAsync.mockResolvedValueOnce(journal);
    await user.click(screen.getByLabelText(/independently reviewed/));
    await user.click(approve);
    expect(mutations.approve.mutateAsync).toHaveBeenCalledWith({
      ...source, journal_id: "journal", expected_version: 4, reason: "Verified",
    });
    expect(screen.queryByText("Post journal and record receipt")).toBeNull();
  });

  it("retries receipt delivery without repeating a confirmed journal post", async () => {
    permissions = new Set(["COMPANY_ACCOUNTING_READ", "COMPANY_ACCOUNTING_JOURNAL_POST"]);
    const user = await resume("approved");
    vi.mocked(postAccountingJournal).mockResolvedValueOnce({ ...journal, status: "posted" } as AccountingJournal);
    mutations.finalize.mutateAsync.mockRejectedValueOnce(new Error("lost")).mockResolvedValueOnce({ id: "receipt" });
    await user.click(screen.getByLabelText(/explicitly authorize posting/));
    await user.click(screen.getByText("Post journal and record receipt"));
    expect(await screen.findByText(/Receipt delivery is unconfirmed/)).toBeVisible();
    expect(screen.queryByText("Post journal and record receipt")).toBeNull();
    expect(screen.getByRole("button", { name: "Record or redeliver receipt only" })).toBeDisabled();
    await user.click(screen.getByLabelText(/authorize receipt delivery only/));
    await user.click(screen.getByText("Record or redeliver receipt only"));
    expect(await screen.findByText("Receipt receipt")).toBeVisible();
    expect(postAccountingJournal).toHaveBeenCalledTimes(1);
    expect(mutations.finalize.mutateAsync).toHaveBeenCalledTimes(2);
    expect(mutations.finalize.mutateAsync.mock.calls[1]).toEqual([{ ...source, journal_id: "journal" }]);
  });

  it("requires fresh readback when the posting response is lost", async () => {
    permissions = new Set(["COMPANY_ACCOUNTING_READ", "COMPANY_ACCOUNTING_JOURNAL_POST"]);
    const user = await resume("approved");
    vi.mocked(postAccountingJournal).mockRejectedValueOnce(new Error("lost"));
    await user.click(screen.getByLabelText(/explicitly authorize posting/));
    await user.click(screen.getByText("Post journal and record receipt"));
    expect(await screen.findByText(/Posting outcome unknown/)).toBeVisible();
    expect(screen.queryByText("Post journal and record receipt")).toBeNull();
    expect(mutations.finalize.mutateAsync).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Load existing journal" })).toBeDisabled();
  });
});
