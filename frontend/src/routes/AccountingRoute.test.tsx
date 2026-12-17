import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as hooks from "../hooks/useAccountingOperations";
import { AccountingRoute } from "./AccountingRoute";

let permissions = new Set<string>();
vi.mock("../auth", () => ({ useAuth: () => ({ activeCompany: { timezone: "America/New_York" } }),
  useHasPermission: (code: string) => permissions.has(code),
}));
vi.mock("../hooks/useAccountingOperations");

const query = (data: unknown) => ({
  data,
  isPending: false,
  isError: false,
  refetch: vi.fn(),
});
describe("AccountingRoute", () => {
  beforeEach(() => {
    permissions = new Set([
      "COMPANY_ACCOUNTING_READ",
      "COMPANY_ACCOUNTING_JOURNAL_PREPARE",
      "COMPANY_ACCOUNTING_JOURNAL_POST",
      "COMPANY_ACCOUNTING_PERIOD_MANAGE",
    ]);
    vi.mocked(hooks.useAccountingDashboard).mockReturnValue(
      query({
        account_count: 2,
        active_account_count: 2,
        open_period_count: 1,
        close_status: "OPEN",
        discrepancy_count: 0,
        operation_counts: {},
        trial_balance_debits: "100.00",
        trial_balance_credits: "100.00",
        balanced: true,
      }) as never,
    );
    vi.mocked(hooks.useAccountingAccounts).mockReturnValue(
      query([
        {
          id: "cash",
          company_id: "company",
          chart_version_id: "chart",
          code: "1000",
          name: "Cash",
          classification: "asset",
          normal_balance: "debit",
          status: "active",
          effective_from: "2026-11-01",
          effective_to: null,
        },
        {
          id: "revenue",
          company_id: "company",
          chart_version_id: "chart",
          code: "4000",
          name: "Revenue",
          classification: "revenue",
          normal_balance: "credit",
          status: "active",
          effective_from: "2026-11-01",
          effective_to: null,
        },
      ]) as never,
    );
    vi.mocked(hooks.useAccountingPeriods).mockReturnValue(
      query([
        {
          id: "period",
          company_id: "company",
          name: "November",
          start_date: "2026-11-01",
          end_date: "2026-11-30",
          status: "open",
          version: 1,
        },
      ]) as never,
    );
    vi.mocked(hooks.useAccountingJournals).mockReturnValue(query([]) as never);
    vi.mocked(hooks.useAccountingOperations).mockReturnValue(
      query([]) as never,
    );
    vi.mocked(hooks.useAccountingMutations).mockReturnValue({
      createChart: { mutateAsync: vi.fn(), isPending: false },
      createAccount: { mutateAsync: vi.fn(), isPending: false },
      assignControl: { mutateAsync: vi.fn(), isPending: false },
      createPeriod: { mutateAsync: vi.fn(), isPending: false },
      createJournal: { mutateAsync: vi.fn(), isPending: false },
      createOperation: { mutateAsync: vi.fn(), isPending: false },
      status: { mutateAsync: vi.fn(), isPending: false },
    } as never);
  });
  it("exposes the complete current accounting command center", () => {
    render(
      <MemoryRouter>
        <AccountingRoute />
      </MemoryRouter>,
    );
    expect(
      screen.getByRole("heading", { name: /accounting command center/i }),
    ).toBeInTheDocument();
    expect(screen.getByText("Chart of Accounts")).toBeInTheDocument();
    expect(screen.getByText("Controlled journal entry")).toBeInTheDocument();
    expect(
      screen.getByText("Current accounting operation"),
    ).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "deposit" })).toBeInTheDocument();
    expect(
      screen.getByRole("option", { name: "fixed asset" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("option", { name: "tax accrual" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Period close" })).toHaveAttribute(
      "href",
      "/accounting/close",
    );
  });
  it("fails closed without accounting read authority", () => {
    permissions = new Set();
    render(
      <MemoryRouter>
        <AccountingRoute />
      </MemoryRouter>,
    );
    expect(
      screen.getByText(/not authorized to use Accounting/i),
    ).toBeInTheDocument();
  });
  it("shows setup only to period-management authority", () => {
    const { unmount } = render(
      <MemoryRouter>
        <AccountingRoute />
      </MemoryRouter>,
    );
    expect(
      screen.getByRole("heading", { name: "Accounting setup" }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Source company identity")).toBeRequired();
    expect(screen.getByLabelText("Source account identity")).toBeRequired();

    unmount();
    permissions.delete("COMPANY_ACCOUNTING_PERIOD_MANAGE");
    render(
      <MemoryRouter>
        <AccountingRoute />
      </MemoryRouter>,
    );
    expect(
      screen.queryByRole("heading", { name: "Accounting setup" }),
    ).not.toBeInTheDocument();
  });
  it("archives an account only with an explicit effective date", async () => {
    const status = vi.fn();
    vi.mocked(hooks.useAccountingMutations).mockReturnValue({
      createChart: { mutateAsync: vi.fn(), isPending: false },
      createAccount: { mutateAsync: vi.fn(), isPending: false },
      assignControl: { mutateAsync: vi.fn(), isPending: false },
      createPeriod: { mutateAsync: vi.fn(), isPending: false },
      createJournal: { mutateAsync: vi.fn(), isPending: false },
      createOperation: { mutateAsync: vi.fn(), isPending: false },
      status: { mutate: status, isPending: false },
    } as never);
    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AccountingRoute />
      </MemoryRouter>,
    );

    const effectiveDate = screen.getByLabelText(
      "Account archival effective date",
    );
    await user.clear(effectiveDate);
    await user.type(effectiveDate, "2026-12-31");
    await user.click(screen.getAllByRole("button", { name: "Archive" })[0]);

    expect(status).toHaveBeenCalledWith({
      id: "cash",
      status: "archived",
      effectiveOn: "2026-12-31",
    });
    expect(screen.queryByRole("button", { name: "Activate" })).not.toBeInTheDocument();
  });
  it("submits exact period dates and refreshes through the mutation contract", async () => {
    const createPeriod = vi.fn().mockResolvedValue({ id: "period-2" });
    vi.mocked(hooks.useAccountingMutations).mockReturnValue({
      createChart: { mutateAsync: vi.fn(), isPending: false },
      createAccount: { mutateAsync: vi.fn(), isPending: false },
      assignControl: { mutateAsync: vi.fn(), isPending: false },
      createPeriod: { mutateAsync: createPeriod, isPending: false },
      createJournal: { mutateAsync: vi.fn(), isPending: false },
      createOperation: { mutateAsync: vi.fn(), isPending: false },
      status: { mutateAsync: vi.fn(), isPending: false },
    } as never);
    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AccountingRoute />
      </MemoryRouter>,
    );
    await user.type(screen.getByLabelText("Period name"), "December 2026");
    await user.type(screen.getByLabelText("Period start date"), "2026-12-01");
    await user.type(screen.getByLabelText("Period end date"), "2026-12-31");
    await user.click(screen.getByRole("button", { name: "Create period" }));
    expect(createPeriod).toHaveBeenCalledWith({
      name: "December 2026",
      start_date: "2026-12-01",
      end_date: "2026-12-31",
    });
    expect(
      await screen.findByText("Accounting period created."),
    ).toBeInTheDocument();
  });
  it("requires finance approval authority for prepared journals", () => {
    permissions = new Set([
      "COMPANY_ACCOUNTING_READ",
      "COMPANY_ACCOUNTING_FINANCE_APPROVE",
    ]);
    vi.mocked(hooks.useAccountingJournals).mockReturnValue(
      query([
        {
          id: "journal-1",
          company_id: "company",
          period_id: "period",
          journal_type: "automated",
          status: "prepared",
          effective_date: "2026-11-15",
          currency: "USD",
          description: "Source-linked revenue",
          total_debits: "100.00",
          total_credits: "100.00",
          source_system: "twelvehats",
          source_type: "invoice",
          source_identity: "invoice:1:event:1",
          source_digest: "a".repeat(64),
          posting_rule_version: "invoice-v1",
          prepared_by_user_id: "preparer",
          approved_by_user_id: null,
          posted_at: null,
          reversal_of_id: null,
          version: 2,
          lines: [],
        },
      ]) as never,
    );
    render(
      <MemoryRouter>
        <AccountingRoute />
      </MemoryRouter>,
    );
    expect(screen.getByRole("button", { name: "Approve" })).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Post" }),
    ).not.toBeInTheDocument();
  });
});
