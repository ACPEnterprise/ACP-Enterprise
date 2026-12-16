import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { BankingRoute, money } from "./BankingRoute";
import * as banking from "../api/banking";

let currentUserId = "preparer-user";
let deniedPermission = "";
let accountCurrency = "USD";

it("formats Numeric(18,2) currency without Number precision loss", () => {
  expect(money("9007199254740991.19", "USD")).toBe(
    "$9,007,199,254,740,991.19",
  );
});
vi.mock("../auth", () => ({
  useHasPermission: (permission: string) => permission !== deniedPermission,
  useAuth: () => ({ user: { id: currentUserId } }),
}));
vi.mock("../api/banking", () => ({
  getBankingSummary: vi.fn(),
  getBankTransactions: vi.fn(),
  previewBankImport: vi.fn(),
  confirmBankImport: vi.fn(),
  getMatchReview: vi.fn(),
  matchBankTransaction: vi.fn(),
  getBankDrilldown: vi.fn(),
  previewReconciliation: vi.fn(),
  getReconciliationHistory: vi.fn(),
  getReconciliations: vi.fn(),
  prepareReconciliation: vi.fn(),
  submitReconciliation: vi.fn(),
  closeReconciliation: vi.fn(),
  getCashFlow: vi.fn(),
  parseBankStatement: vi.fn(),
  createBankLinkToken: vi.fn(),
  exchangeBankPublicToken: vi.fn(),
  getBankProviderConnections: vi.fn(),
  getBankProviderCoverage: vi.fn(),
  bindBankProviderAccounts: vi.fn(),
  synchronizeBankProvider: vi.fn(),
  createBankRecoveryLinkToken: vi.fn(),
  completeBankRecovery: vi.fn(),
  revokeBankProviderConnection: vi.fn(),
}));

const transaction = {
  id: "txn-1",
  bank_account_id: "bank-1",
  external_transaction_id: "ext-1",
  posted_date: "2026-09-15",
  effective_date: null,
  amount: "125.00",
  currency: "USD",
  direction: "inflow",
  kind: "customer_payment",
  description: "Customer deposit",
  memo: null,
  state: "unmatched",
  source_as_of: "2026-09-15T12:00:00Z",
};

const reconciliationRecord = (status: string, version: number) => ({
  id: "reconciliation-1",
  statement_identity: "September statement",
  period_start: "2026-09-01",
  period_end: "2026-09-30",
  ending_balance: "1125.00",
  book_balance: "1125.00",
  cleared_total: "125.00",
  outstanding_total: "0.00",
  difference: "0.00",
  status,
  cleared_transaction_ids: ["txn-1"],
  outstanding_items: [],
  source_evidence: { source_digest: "a".repeat(64) },
  preparer_user_id: "preparer-user",
  reviewer_user_id: status === "closed" ? "reviewer-user" : null,
  prepared_at: "2026-10-02T12:00:00Z",
  submitted_at: version >= 2 ? "2026-10-02T12:05:00Z" : null,
  closed_at: status === "closed" ? "2026-10-02T12:10:00Z" : null,
  evidence_digest: "c".repeat(64),
  version,
  prepared_by: { display_name: "Pat Preparer", occurred_at: "2026-10-02T12:00:00Z" },
  reviewed_by: status === "closed" ? { display_name: "Riley Reviewer", occurred_at: "2026-10-02T12:10:00Z" } : null,
});

const zeroPreview = {
  bank_account_id: "bank-1",
  statement_identity: "September statement",
  period_start: "2026-09-01",
  period_end: "2026-09-30",
  beginning_balance: "1000.00",
  ending_balance: "1125.00",
  book_balance: "1125.00",
  cleared_total: "125.00",
  outstanding_total: "0.00",
  difference: "0.00",
  unresolved_exceptions: 0,
  can_close: true,
  blocker_reasons: [],
};

function renderRoute(initialEntry = "/accounting/banking") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <BankingRoute />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("BankingRoute", () => {
  beforeEach(() => {
    currentUserId = "preparer-user";
    deniedPermission = "";
    accountCurrency = "USD";
    vi.clearAllMocks();
    vi.mocked(banking.getBankProviderConnections).mockResolvedValue([]);
    vi.mocked(banking.getBankingSummary).mockResolvedValue([
      {
        account: {
          id: "bank-1",
          institution_name: "Example Bank",
          account_name: "Operating",
          account_type: "checking",
          masked_identity: "•••• 4321",
          currency: accountCurrency,
          status: "active",
          source_system: "statement_import",
          source_version: "1",
          source_digest: "b".repeat(64),
          source_as_of: "2026-09-30T12:00:00Z",
          opening_balance: "1000.00",
          opening_balance_date: "2026-09-01",
        },
        feed_health: "CURRENT",
        latest_source_as_of: "2026-09-30T12:00:00Z",
        stale_since: null,
        source_age_hours: 24,
        stale_after_hours: 72,
        imported_count: 10,
        matched_count: 7,
        unmatched_count: 2,
        review_required_count: 1,
        transfer_candidate_count: 1,
        active_reconciliation_state: "in_progress",
        current_difference: "25.00",
        last_reconciled_through: "2026-08-31",
        latest_closed_reconciliation: null,
      },
    ]);
    vi.mocked(banking.getBankTransactions).mockResolvedValue([transaction]);
    vi.mocked(banking.getMatchReview).mockResolvedValue([
      {
        transaction,
        match_id: null,
        match_state: "ambiguous",
        target_type: "payment",
        target_identity: "payment-1",
        reason_code: "multiple_candidates",
        deterministic: false,
      },
    ]);
    vi.mocked(banking.getReconciliationHistory).mockResolvedValue([]);
    vi.mocked(banking.getReconciliations).mockResolvedValue([]);
    vi.mocked(banking.getCashFlow).mockResolvedValue({
      period_start: "2026-09-01",
      period_end: "2026-09-30",
      basis: "posted_cash_movement",
      cutoff: "2026-09-30T23:59:59Z",
      currency: accountCurrency,
      completeness: "PARTIAL",
      beginning_cash: "1000.00",
      operating_activities: { amount: "250.00", journal_ids: ["journal-1"] },
      investing_activities: { amount: "0.00", journal_ids: [] },
      financing_activities: { amount: "0.00", journal_ids: [] },
      unclassified_amount: "25.00",
      unclassified_journal_ids: ["journal-2"],
      net_change: "250.00",
      ending_cash: "1250.00",
      canonical_bank_cash: null,
      difference: null,
      tie_status: "UNAVAILABLE",
    });
  });

  it("opens the Cash Flow section from the Financial Reports deep link", async () => {
    renderRoute("/accounting/banking?section=cash-flow");

    expect(await screen.findByRole("heading", { name: "Statement of Cash Flows" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Cash Flow" })).toHaveClass("bg-action-primary");
  });

  it("presents a normal account summary and canonical review states", async () => {
    renderRoute();

    expect(await screen.findByRole("heading", { name: "Banking" })).toBeVisible();
    expect(screen.getByRole("combobox", { name: "Bank account" })).toHaveDisplayValue(
      "Example Bank · Operating •••• 4321",
    );
    expect(screen.getByText("Feed current")).toBeVisible();
    expect(screen.getByText("25.00", { exact: false })).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "Needs Review" }));
    expect(await screen.findByText("Ambiguous")).toBeVisible();
    expect(screen.getByText("Multiple candidates")).toBeVisible();
    expect(screen.queryByRole("button", { name: /ignore|reject/i })).not.toBeInTheDocument();
  });

  it("shows provider-neutral stale and missing feed evidence for synthetic accounts", async () => {
    const current = (await banking.getBankingSummary())[0];
    vi.mocked(banking.getBankingSummary).mockResolvedValue([
      {
        ...current,
        account: {
          ...current.account,
          id: "capital-one",
          institution_name: "Capital One",
          account_name: "Operating",
        },
        feed_health: "STALE",
        latest_source_as_of: "2026-08-30T00:00:00Z",
        stale_since: "2026-09-02T00:00:00Z",
        source_age_hours: 1944,
        stale_after_hours: 72,
      },
      {
        ...current,
        account: {
          ...current.account,
          id: "chase",
          institution_name: "Chase",
          account_name: "Corporate card",
        },
        feed_health: "NO_EVIDENCE",
        latest_source_as_of: null,
        stale_since: null,
        source_age_hours: null,
        stale_after_hours: 72,
      },
    ]);
    renderRoute();

    expect(await screen.findByText("Feed stale")).toBeVisible();
    expect(screen.getByText(/Stale since/)).toBeVisible();
    fireEvent.change(screen.getByRole("combobox", { name: "Bank account" }), {
      target: { value: "chase" },
    });
    expect(await screen.findByText("No feed evidence")).toBeVisible();
    expect(screen.getByText("No transaction feed evidence has been imported")).toBeVisible();
  });

  it("keeps prepare unavailable for a non-zero difference", async () => {
    vi.mocked(banking.previewReconciliation).mockResolvedValue({
      bank_account_id: "bank-1",
      statement_identity: "September statement",
      period_start: "2026-09-01",
      period_end: "2026-09-30",
      beginning_balance: "1000.00",
      ending_balance: "1125.00",
      book_balance: "1100.00",
      cleared_total: "125.00",
      outstanding_total: "0.00",
      difference: "25.00",
      unresolved_exceptions: 0,
      can_close: false,
      blocker_reasons: ["NON_ZERO_DIFFERENCE"],
    });
    renderRoute();
    fireEvent.click(await screen.findByRole("button", { name: "Reconcile" }));
    fireEvent.change(screen.getByLabelText("Statement reference"), { target: { value: "September statement" } });
    fireEvent.change(screen.getByLabelText("Statement ending balance"), { target: { value: "1125.00" } });
    fireEvent.click(screen.getByRole("button", { name: "Calculate difference" }));

    expect(await screen.findByText("Non zero difference")).toBeVisible();
    expect(screen.getByRole("button", { name: "Prepare reconciliation" })).toBeDisabled();
  });

  it("previews before confirming and preserves canonical item dispositions", async () => {
    vi.mocked(banking.previewBankImport).mockResolvedValue({
      bank_account_id: "bank-1",
      statement_identity: "September statement",
      period_start: "2026-09-01",
      period_end: "2026-09-30",
      opening_balance: "1000.00",
      ending_balance: "1125.00",
      source_evidence: {},
      transaction_count: 1,
      new_count: 1,
      replay_count: 0,
      duplicate_count: 0,
      conflict_count: 0,
      invalid_count: 0,
      preview_digest: "a".repeat(64),
      dispositions: [
        {
          source_system: "sanitized_statement",
          source_identity: "entry-1",
          disposition: "NEW",
          reason: "No prior evidence",
        },
      ],
      transactions: [],
    });
    vi.mocked(banking.confirmBankImport).mockResolvedValue({
      preview_digest: "a".repeat(64),
      persisted_count: 1,
      replay_count: 0,
      quarantined_count: 0,
      dispositions: [],
    });
    renderRoute();
    fireEvent.click(await screen.findByRole("button", { name: "Import" }));
    const statement = {
      statement_identity: "September statement",
      period_start: "2026-09-01",
      period_end: "2026-09-30",
      opening_balance: "1000.00",
      ending_balance: "1125.00",
      transactions: [],
    };
    const file = new File([JSON.stringify(statement)], "statement.json", { type: "application/json" });
    Object.defineProperty(file, "text", { value: async () => JSON.stringify(statement) });
    fireEvent.change(screen.getByLabelText("Statement file"), { target: { files: [file] } });

    expect(await screen.findByText(/September statement/)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Preview import" }));
    expect(await screen.findByText(/No prior evidence/)).toBeVisible();
    expect(banking.confirmBankImport).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirm import" }));

    expect(await screen.findByText(/Imported 1/)).toBeVisible();
    expect(banking.confirmBankImport).toHaveBeenCalledWith(
      "bank-1",
      statement,
      "a".repeat(64),
    );
  });

  it("prepares and submits without actor IDs, then prevents preparer self-close", async () => {
    vi.mocked(banking.previewBankImport).mockResolvedValue({
      bank_account_id: "bank-1", statement_identity: "September statement",
      period_start: "2026-09-01", period_end: "2026-09-30",
      opening_balance: "1000.00", ending_balance: "1125.00",
      source_evidence: {},
      transaction_count: 1, new_count: 1, replay_count: 0, duplicate_count: 0,
      conflict_count: 0, invalid_count: 0, preview_digest: "a".repeat(64),
      dispositions: [], transactions: [],
    });
    vi.mocked(banking.previewReconciliation).mockResolvedValue(zeroPreview);
    vi.mocked(banking.prepareReconciliation).mockResolvedValue(reconciliationRecord("ready_to_submit", 1));
    vi.mocked(banking.submitReconciliation).mockResolvedValue(reconciliationRecord("submitted_for_review", 2));
    renderRoute();

    fireEvent.click(await screen.findByRole("button", { name: "Import" }));
    const statement = { statement_identity: "September statement", period_start: "2026-09-01", period_end: "2026-09-30", opening_balance: "1000.00", ending_balance: "1125.00", source_evidence: {}, transactions: [] };
    const file = new File([JSON.stringify(statement)], "statement.json", { type: "application/json" });
    Object.defineProperty(file, "text", { value: async () => JSON.stringify(statement) });
    fireEvent.change(screen.getByLabelText("Statement file"), { target: { files: [file] } });
    await screen.findByText(/September statement/);
    fireEvent.click(screen.getByRole("button", { name: "Preview import" }));
    await screen.findByText("Preview");
    fireEvent.click(screen.getByRole("button", { name: "Reconcile" }));
    fireEvent.change(screen.getByLabelText("Statement reference"), { target: { value: "September statement" } });
    fireEvent.change(screen.getByLabelText("Statement ending balance"), { target: { value: "1125.00" } });
    fireEvent.click(screen.getByRole("button", { name: "Calculate difference" }));
    await screen.findAllByText("$0.00");
    fireEvent.click(screen.getByRole("button", { name: "Prepare reconciliation" }));

    expect(await screen.findByText("Ready to submit")).toBeVisible();
    expect(screen.getByText("Pat Preparer")).toBeVisible();
    expect(banking.prepareReconciliation).toHaveBeenCalledWith(
      "bank-1",
      expect.objectContaining({
        source_evidence: {},
      }),
    );
    const prepared = vi.mocked(banking.prepareReconciliation).mock.calls[0]?.[1];
    expect(prepared).not.toEqual(expect.objectContaining({ preparer_user_id: expect.anything(), reviewer_user_id: expect.anything() }));
    fireEvent.click(screen.getByRole("button", { name: "Submit for review" }));
    expect(await screen.findByText("Submitted for review")).toBeVisible();
    expect(screen.getByText(/Waiting for review by another authorized finance user/i)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Close reconciliation" })).not.toBeInTheDocument();
    expect(banking.submitReconciliation).toHaveBeenCalledWith("bank-1", "reconciliation-1", 1);
  });

  it("lets a distinct finance reviewer close by version and shows immutable history", async () => {
    currentUserId = "reviewer-user";
    const submitted = reconciliationRecord("submitted_for_review", 2);
    const closed = reconciliationRecord("closed", 3);
    vi.mocked(banking.getReconciliations).mockResolvedValue([submitted]);
    vi.mocked(banking.previewReconciliation).mockResolvedValue(zeroPreview);
    vi.mocked(banking.closeReconciliation).mockResolvedValue(closed);
    vi.mocked(banking.getReconciliationHistory).mockResolvedValue([closed]);
    renderRoute();
    fireEvent.click(await screen.findByRole("button", { name: "Reconcile" }));
    fireEvent.change(screen.getByLabelText("Statement reference"), { target: { value: "September statement" } });
    fireEvent.change(screen.getByLabelText("Statement ending balance"), { target: { value: "1125.00" } });
    fireEvent.click(screen.getByRole("button", { name: "Calculate difference" }));

    expect(await screen.findByRole("button", { name: "Close reconciliation" })).toBeEnabled();
    expect(screen.getByText("Pat Preparer")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Close reconciliation" }));
    expect(await screen.findByText(/closed and read-only/i)).toBeVisible();
    expect(banking.closeReconciliation).toHaveBeenCalledWith("bank-1", "reconciliation-1", 2);
    fireEvent.click(screen.getByRole("button", { name: "History" }));
    expect(await screen.findByText("Riley Reviewer")).toBeVisible();
    expect(screen.queryByRole("button", { name: /reopen/i })).not.toBeInTheDocument();
  });

  it("refreshes stale state without silently retrying a financial close", async () => {
    currentUserId = "reviewer-user";
    vi.mocked(banking.getReconciliations).mockResolvedValue([
      reconciliationRecord("submitted_for_review", 2),
    ]);
    vi.mocked(banking.previewReconciliation).mockResolvedValue(zeroPreview);
    vi.mocked(banking.closeReconciliation).mockRejectedValue({
      isAxiosError: true,
      response: { status: 409 },
    });
    renderRoute();
    fireEvent.click(await screen.findByRole("button", { name: "Reconcile" }));
    fireEvent.change(screen.getByLabelText("Statement reference"), { target: { value: "September statement" } });
    fireEvent.change(screen.getByLabelText("Statement ending balance"), { target: { value: "1125.00" } });
    fireEvent.click(screen.getByRole("button", { name: "Calculate difference" }));
    fireEvent.click(await screen.findByRole("button", { name: "Close reconciliation" }));

    expect(await screen.findByText(/changed.*latest version/i)).toBeVisible();
    expect(banking.closeReconciliation).toHaveBeenCalledTimes(1);
  });

  it("does not expose Close without Finance approval", async () => {
    currentUserId = "reviewer-user";
    deniedPermission = "COMPANY_ACCOUNTING_FINANCE_APPROVE";
    vi.mocked(banking.getReconciliations).mockResolvedValue([
      reconciliationRecord("submitted_for_review", 2),
    ]);
    vi.mocked(banking.previewReconciliation).mockResolvedValue(zeroPreview);
    renderRoute();
    fireEvent.click(await screen.findByRole("button", { name: "Reconcile" }));
    fireEvent.change(screen.getByLabelText("Statement reference"), { target: { value: "September statement" } });
    fireEvent.change(screen.getByLabelText("Statement ending balance"), { target: { value: "1125.00" } });
    fireEvent.click(screen.getByRole("button", { name: "Calculate difference" }));

    expect(await screen.findByText(/Finance approval permission is required/i)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Close reconciliation" })).not.toBeInTheDocument();
  });

  it("renders reconciliation values in the selected account currency", async () => {
    const current = (await banking.getBankingSummary())[0];
    vi.mocked(banking.getBankingSummary).mockResolvedValueOnce([
      { ...current, account: { ...current.account, currency: "EUR" } },
    ]);
    vi.mocked(banking.previewReconciliation).mockResolvedValue(zeroPreview);
    renderRoute();
    fireEvent.click(await screen.findByRole("button", { name: "Reconcile" }));
    fireEvent.change(screen.getByLabelText("Statement reference"), {
      target: { value: "EUR statement" },
    });
    fireEvent.change(screen.getByLabelText("Statement ending balance"), {
      target: { value: "1125.00" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Calculate difference" }));
    expect((await screen.findAllByText("€1,125.00")).length).toBeGreaterThan(0);
    expect(screen.queryByText("$1,125.00")).not.toBeInTheDocument();
  });

  it("renders formal partial cash flow without turning missing authority into completeness", async () => {
    renderRoute();
    fireEvent.click(await screen.findByRole("button", { name: "Cash Flow" }));

    expect(await screen.findByText("Statement of Cash Flows")).toBeVisible();
    expect(await screen.findByText("Partial")).toBeVisible();
    expect(screen.getByText("$1,000.00")).toBeVisible();
    expect(screen.getByText("$1,250.00")).toBeVisible();
    expect(screen.getByText(/needs classification/i)).toHaveTextContent("$25.00");
    await waitFor(() => expect(banking.getCashFlow).toHaveBeenCalled());
  });

  it("renders every reconciliation amount in the selected account currency", async () => {
    const summary = await banking.getBankingSummary();
    vi.mocked(banking.getBankingSummary).mockResolvedValue(
      summary.map((item) => ({
        ...item,
        account: { ...item.account, currency: "EUR" },
      })),
    );
    vi.mocked(banking.previewReconciliation).mockResolvedValue(zeroPreview);
    renderRoute();
    fireEvent.click(await screen.findByRole("button", { name: "Reconcile" }));
    fireEvent.change(screen.getByLabelText("Statement reference"), {
      target: { value: "September statement" },
    });
    fireEvent.change(screen.getByLabelText("Statement ending balance"), {
      target: { value: "1125.00" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Calculate difference" }));
    expect(await screen.findByText("€1,000.00")).toBeVisible();
    expect(screen.getByText("Book balance").parentElement).toHaveTextContent(
      "€1,125.00",
    );
    expect(screen.getByText("Statement balance").parentElement).toHaveTextContent(
      "€1,125.00",
    );
    expect(screen.getAllByText("€125.00").length).toBeGreaterThan(0);
    expect(screen.getAllByText("€0.00").length).toBeGreaterThan(0);
  });

  it("invalidates a calculated preview when reconciliation inputs change", async () => {
    vi.mocked(banking.previewReconciliation).mockResolvedValue(zeroPreview);
    renderRoute();
    fireEvent.click(await screen.findByRole("button", { name: "Reconcile" }));
    fireEvent.change(screen.getByLabelText("Statement reference"), {
      target: { value: "September statement" },
    });
    fireEvent.change(screen.getByLabelText("Statement ending balance"), {
      target: { value: "1125.00" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Calculate difference" }));
    expect(await screen.findByText("Book balance")).toBeVisible();
    fireEvent.change(screen.getByLabelText("Statement ending balance"), {
      target: { value: "1126.00" },
    });
    expect(screen.queryByText("Book balance")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Prepare reconciliation" }),
    ).not.toBeInTheDocument();
  });
});
