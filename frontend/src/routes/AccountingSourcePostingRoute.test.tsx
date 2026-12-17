import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as accountingHooks from "../hooks/useAccountingOperations";
import * as postingHooks from "../hooks/useAccountingSourcePosting";
import { AccountingSourcePostingRoute } from "./AccountingSourcePostingRoute";

let permissions = new Set<string>();
vi.mock("../auth", () => ({ useAuth: () => ({ activeCompany: { timezone: "America/New_York" } }), useHasPermission: (code: string) => permissions.has(code) }));
vi.mock("../hooks/useAccountingOperations");
vi.mock("../hooks/useAccountingSourcePosting");

const query = (data: unknown) => ({ data, isPending: false, isError: false });
const mutations = {
  createRule: { mutateAsync: vi.fn(), isPending: false },
  approveRule: { mutateAsync: vi.fn(), isPending: false },
  prepare: { mutateAsync: vi.fn(), isPending: false },
  approve: { mutateAsync: vi.fn(), isPending: false },
  finalize: { mutateAsync: vi.fn(), isPending: false },
  readReceipt: { mutateAsync: vi.fn(), isPending: false },
};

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
});
