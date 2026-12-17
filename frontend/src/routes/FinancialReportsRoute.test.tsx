import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, useNavigate } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useFinancialReport } from "../hooks/useFinancialReporting";
import { FinancialReportsRoute } from "./FinancialReportsRoute";

function BrowserBackButton() {
  const navigate = useNavigate();
  return <><button onClick={() => navigate(-1)}>Browser back</button><button onClick={() => navigate(1)}>Browser forward</button></>;
}

function renderFinancialReports(initialEntry = "/financial-reports") {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <FinancialReportsRoute />
      <BrowserBackButton />
    </MemoryRouter>,
  );
}

let allowed = false;
let reportRows: Array<Record<string, string>> = [];
let reportErrorStatus: number | null = null;
let reportOverride: Record<string, unknown> | null = null;
const manifestEvidence = {
  company_id: "company-1",
  branch_id: null,
  chart_version_id: "chart-1",
  chart_version: 7,
  accounting_policy_versions: ["posting-v3"],
  timezone: "America/New_York",
  start_date: null,
  as_of_date: "2026-12-16",
  period_id: "period-1",
  period_status: "open",
  contributing_line_count: 1,
  generated_at: "2026-12-16T15:00:00Z",
  requested_by_user_id: "user-1",
};
const ledgerProvenance = (lineId: string, ordinal: number) => ({
  journal_version: 4,
  ordinal,
  account_id: "account-1",
  branch_id: "branch-1",
  period_id: "period-1",
  period_name: "December 2026",
  posted_at: "2026-12-16T14:30:00Z",
  journal_type: "standard",
  journal_description: "Synthetic journal",
  line_description: "Synthetic line",
  prepared_by_user_id: "preparer-1",
  approved_by_user_id: "approver-1",
  source_system: "twelvehats",
  source_digest: "c".repeat(64),
  posting_rule_version: "posting-v3",
  correlation_id: "correlation-1",
  canonical_evidence: { line_id: lineId, line_version: { contract: "ledger-line-evidence/v1" } },
});
vi.mock("../auth", () => ({
  useHasPermission: () => allowed,
  useAuth: () => ({
    activeCompany: {
      timezone: "America/New_York",
      branches: [{ id: "branch-1", name: "Main Branch", code: "MAIN" }],
    },
  }),
}));
vi.mock("../hooks/useFinancialReporting", () => ({
  useFinancialReport: vi.fn(() =>
    reportErrorStatus === null
      ? {
          isPending: false,
          isError: false,
          data: reportOverride ?? {
            scope: {
              scope_label: "Company",
              branch_id: null,
              includes_company_unassigned: true,
            },
            manifest: {
              report_name: "trial_balance",
              definition_version: "acc-rpt-1.0",
              currency: "USD",
              accounting_basis: "accrual",
              ...manifestEvidence,
              ledger_cutoff: "a".repeat(64),
              checksum: "b".repeat(64),
            },
            quality: {
              integrity: "passed",
              completeness: "complete",
              freshness: "current",
              reconciliation: "reconciled",
              control_state: "matched",
              control_version: 3,
              control_digest: "c".repeat(64),
              active_exception_count: 2,
              review: "unreviewed",
            },
            rows: reportRows,
            total_beginning_balance: "0",
            total_debits: "0",
            total_credits: "0",
            total_ending_balance: "0",
          },
        }
      : {
          isPending: false,
          isError: true,
          data: undefined,
          error: {
            isAxiosError: true,
            response: { status: reportErrorStatus },
          },
        },
  ),
}));
vi.mock("../hooks/useQboAccountingEvidence", () => ({
  useQboAccountingEvidence: vi.fn(() => ({
    isPending: false,
    isError: true,
    data: undefined,
    refetch: vi.fn(),
  })),
  useQboSourceBackedProfitAndLoss: vi.fn(() => ({
    isPending: false,
    isError: true,
    data: undefined,
    refetch: vi.fn(),
  })),
  useQboHistoricalCatalog: vi.fn(() => ({
    isPending: false,
    isLoading: false,
    isError: true,
    isSuccess: false,
    data: undefined,
  })),
  useQboHistoricalReport: vi.fn(() => ({
    isPending: false,
    isLoading: false,
    isError: true,
    isSuccess: false,
    data: undefined,
  })),
  useQboHistoricalRecords: vi.fn(() => ({
    isPending: false,
    isLoading: false,
    isError: true,
    isSuccess: false,
    data: undefined,
  })),
}));

describe("FinancialReportsRoute", () => {
  beforeEach(() => {
    allowed = false;
    reportErrorStatus = null;
    reportOverride = null;
    reportRows = [
      {
        account_id: "account-1",
        code: "1100",
        name: "Accounts Receivable",
        classification: "asset",
        beginning_balance: "125.5",
        debits: "20",
        credits: "5",
        ending_balance: "140.5",
        display_balance: "140.5",
      },
    ];
  });

  it("selects the company year even when UTC has entered the next year", () => {
    allowed = true;
    vi.useFakeTimers({ toFake: ["Date"] });
    try {
      vi.setSystemTime(new Date("2027-01-01T03:00:00Z"));
      renderFinancialReports();
      expect(useFinancialReport).toHaveBeenLastCalledWith(
        expect.objectContaining({ startDate: "2026-01-01", endDate: "2026-12-31" }), true,
      );
    } finally {
      vi.useRealTimers();
    }
  });

  it("defaults a historical link to the start of the requested year", () => {
    allowed = true;
    renderFinancialReports("/financial-reports?report=general-ledger&end=2024-03-31");
    expect(useFinancialReport).toHaveBeenLastCalledWith(
      expect.objectContaining({ startDate: "2024-01-01", endDate: "2024-03-31" }), true,
    );
  });

  it("fails closed without report-read permission", () => {
    renderFinancialReports();
    expect(
      screen.getByText(/not authorized to read financial statements/i),
    ).toBeVisible();
    expect(useFinancialReport).toHaveBeenCalledWith(expect.any(Object), false);
  });

  it("shows scope, cutoff, and independent quality states", () => {
    allowed = true;
    renderFinancialReports();
    expect(useFinancialReport).toHaveBeenCalledWith(expect.any(Object), true);
    expect(screen.getByText(/Company · USD · accrual · cutoff/)).toBeVisible();
    expect(screen.getByText("Integrity: passed")).toBeVisible();
    expect(screen.getByText("Source ledger verified")).toBeVisible();
    expect(screen.getByText(/Control v3/)).toHaveTextContent("c".repeat(64));
    expect(screen.getByText(/Active exceptions across the company/)).toHaveTextContent("2");
    expect(screen.getByText("Reconciliation: reconciled")).toBeVisible();
    expect(screen.getByText(/Definition acc-rpt-1.0/)).toBeVisible();
    expect(screen.getByText("Audit & source evidence")).toBeVisible();
    expect(
      screen.getByRole("option", { name: "Main Branch (MAIN)" }),
    ).toBeVisible();
    expect(screen.queryByLabelText(/Branch ID/i)).not.toBeInTheDocument();
    expect(screen.getByText("USD 125.50")).toBeVisible();
    expect(screen.getByText("USD 140.50")).toBeVisible();
    expect(screen.getByText("Total")).toBeVisible();
    expect(screen.getByLabelText("Trial Balance total debits")).toHaveTextContent("USD 0.00");
    expect(screen.getByLabelText("Trial Balance total credits")).toHaveTextContent("USD 0.00");
    expect(
      screen.getByRole("link", { name: "Open Cash Flow" }),
    ).toHaveAttribute("href", "/accounting/banking?section=cash-flow");
  });

  it("retains report detail when the source comparison fails", () => {
    allowed = true;
    reportOverride = {
      scope: { scope_label: "Company" },
      manifest: {
        ...manifestEvidence,
        report_name: "trial_balance",
        currency: "USD",
        accounting_basis: "accrual",
        ledger_cutoff: "a".repeat(64),
        checksum: "b".repeat(64),
      },
      quality: { control_state: "difference", reconciliation: "review_required" },
      rows: reportRows,
      total_debits: "20",
      total_credits: "5",
    };
    renderFinancialReports();
    expect(screen.getByText("Source review required")).toBeVisible();
    expect(screen.getByText(/posted movements differ/)).toBeVisible();
    expect(screen.queryByText("Source ledger verified")).not.toBeInTheDocument();
    expect(screen.getByText("USD 140.50")).toBeVisible();
  });

  it("renders Profit & Loss revenue and expense totals", () => {
    allowed = true;
    reportOverride = {
      scope: { scope_label: "Main Branch", branch_id: "branch-1", includes_company_unassigned: false },
      manifest: {
        report_name: "income_statement",
        definition_version: "acc-rpt-1.1",
        currency: "USD",
        accounting_basis: "accrual",
        ...manifestEvidence,
        ledger_cutoff: "a".repeat(64),
        checksum: "b".repeat(64),
      },
      quality: {
        integrity: "passed",
        completeness: "complete",
        freshness: "current",
        reconciliation: "not_applicable",
        review: "unreviewed",
      },
      revenue: [{ account_id: "revenue-1", code: "4000", name: "Revenue", classification: "revenue", amount: "175.25" }],
      expenses: [],
      total_revenue: "175.25",
      total_expenses: "0.00",
      net_income: "175.25",
    };
    renderFinancialReports("/financial-reports?report=income-statement&branch=branch-1");
    expect(screen.getByText("Total revenue")).toBeVisible();
    expect(screen.getByText("Total expenses")).toBeVisible();
    expect(screen.getAllByText("USD 175.25")).toHaveLength(3);
    expect(screen.getByText("USD 0.00")).toBeVisible();
    expect(screen.getByLabelText("Profit and Loss total revenue")).toHaveTextContent("USD 175.25");
    expect(screen.getByLabelText("Profit and Loss total expenses")).toHaveTextContent("USD 0.00");
    expect(screen.getByLabelText("Profit and Loss net income")).toHaveTextContent("USD 175.25");
  });

  it("labels the two Balance Sheet control totals independently", () => {
    allowed = true;
    reportOverride = {
      scope: { scope_label: "Main Branch", branch_id: "branch-1", includes_company_unassigned: false },
      manifest: {
        report_name: "balance_sheet",
        definition_version: "acc-rpt-1.1",
        currency: "USD",
        accounting_basis: "accrual",
        ...manifestEvidence,
        ledger_cutoff: "a".repeat(64),
        checksum: "b".repeat(64),
      },
      quality: {
        integrity: "passed",
        completeness: "complete",
        freshness: "current",
        reconciliation: "reconciled",
        review: "unreviewed",
      },
      assets: [{ account_id: "asset-1", code: "1100", name: "Receivable", classification: "asset", amount: "175.25" }],
      liabilities: [],
      equity: [],
      total_assets: "175.25",
      total_liabilities: "0.00",
      total_equity: "0.00",
      current_earnings: "175.25",
      liabilities_equity_and_current_earnings: "175.25",
    };
    renderFinancialReports("/financial-reports?report=balance-sheet&branch=branch-1");
    expect(screen.getByLabelText("Balance Sheet total assets")).toHaveTextContent("USD 175.25");
    expect(screen.getByLabelText("Balance Sheet liabilities, equity, and current earnings")).toHaveTextContent("USD 175.25");
  });

  it("labels General Ledger account, source, debit, and credit on the same row", () => {
    allowed = true;
    reportOverride = {
      scope: { scope_label: "Main Branch", branch_id: "branch-1", includes_company_unassigned: false },
      manifest: {
        report_name: "general_ledger",
        definition_version: "acc-rpt-1.1",
        currency: "USD",
        accounting_basis: "accrual",
        ...manifestEvidence,
        ledger_cutoff: "a".repeat(64),
        checksum: "b".repeat(64),
      },
      quality: {
        integrity: "passed",
        completeness: "complete",
        freshness: "current",
        reconciliation: "not_applicable",
        review: "unreviewed",
      },
      beginning_balance: "0.00",
      total_debits: "135.25",
      total_credits: "0.00",
      ending_balance: "135.25",
      rows: [
        {
          line_id: "line-1",
          journal_id: "journal-1",
          ...ledgerProvenance("line-1", 1),
          account_code: "1100",
          account_name: "Synthetic receivable",
          effective_date: "2026-12-16",
          debit: "125.25",
          credit: "0.00",
          running_balance: "125.25",
          source_type: "service_sale",
          source_identity: "fixture-1",
          reversal_of_id: null,
        },
        {
          line_id: "line-2",
          journal_id: "journal-2",
          ...ledgerProvenance("line-2", 2),
          account_code: "1100",
          account_name: "Synthetic receivable",
          effective_date: "2026-12-16",
          debit: "10.00",
          credit: "0.00",
          running_balance: "135.25",
          source_type: "service_sale",
          source_identity: "unrelated-fixture",
          reversal_of_id: null,
        },
      ],
    };
    renderFinancialReports("/financial-reports?report=general-ledger&account=account-1&branch=branch-1");
    expect(screen.getByLabelText("Account for 1100 source fixture-1")).toHaveTextContent("1100 · Synthetic receivable");
    expect(screen.getByLabelText("Source for 1100 source fixture-1")).toHaveTextContent("twelvehats · service_sale · fixture-1");
    expect(screen.getByLabelText("Debit for 1100 source fixture-1")).toHaveTextContent("USD 125.25");
    expect(screen.getByLabelText("Credit for 1100 source fixture-1")).toHaveTextContent("USD 0.00");
    fireEvent.click(screen.getAllByText("Canonical audit evidence")[0]);
    expect(screen.getAllByText(/journal-1 · version 4/)[0]).toBeVisible();
    expect(screen.getAllByText("preparer-1")[0]).toBeVisible();
    expect(screen.getAllByText("approver-1")[0]).toBeVisible();
    expect(screen.getAllByText("posting-v3")[0]).toBeVisible();
    expect(screen.getAllByText("correlation-1")[0]).toBeVisible();
  });

  it("downloads deterministic canonical report evidence", () => {
    allowed = true;
    const createObjectURL = vi.fn(() => "blob:canonical-report");
    const revokeObjectURL = vi.fn();
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: createObjectURL });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: revokeObjectURL });
    let downloaded = "";
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      downloaded = this.download;
    });
    renderFinancialReports();
    fireEvent.click(screen.getByRole("button", { name: "Download canonical JSON evidence" }));
    expect(createObjectURL).toHaveBeenCalledWith(expect.any(Blob));
    expect(downloaded).toBe(`trial_balance-2026-12-16-${"b".repeat(12)}.json`);
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:canonical-report");
    click.mockRestore();
  });

  it("honors the Chart of Accounts General Ledger drilldown", () => {
    allowed = true;
    renderFinancialReports(
      "/financial-reports?report=general-ledger&account=account-1",
    );
    expect(screen.getByRole("combobox", { name: "Report" })).toHaveValue(
      "general-ledger",
    );
    expect(useFinancialReport).toHaveBeenCalledWith(
      expect.objectContaining({
        report: "general-ledger",
        accountId: "account-1",
      }),
      true,
    );
    expect(screen.getByText(/Account drilldown is active/i)).toBeVisible();
    expect(
      screen.getByRole("link", { name: "Clear account filter" }),
    ).toHaveAttribute("href", "/financial-reports?report=general-ledger");
    fireEvent.click(screen.getByRole("link", { name: "Clear account filter" }));
    expect(useFinancialReport).toHaveBeenLastCalledWith(
      expect.objectContaining({
        report: "general-ledger",
        accountId: "",
      }),
      true,
    );
    fireEvent.click(screen.getByRole("button", { name: "Browser back" }));
    expect(useFinancialReport).toHaveBeenLastCalledWith(
      expect.objectContaining({
        report: "general-ledger",
        accountId: "account-1",
      }),
      true,
    );
    fireEvent.click(screen.getByRole("button", { name: "Browser forward" }));
    expect(useFinancialReport).toHaveBeenLastCalledWith(
      expect.objectContaining({
        report: "general-ledger",
        accountId: "",
      }),
      true,
    );
  });

  it("restores generated General Ledger scope from a reloadable URL", () => {
    allowed = true;
    renderFinancialReports(
      "/financial-reports?report=general-ledger&account=account-1&start=2026-02-10&end=2026-03-20&branch=branch-1",
    );
    expect(screen.getByLabelText("Start date")).toHaveValue("2026-02-10");
    expect(screen.getByLabelText("End date")).toHaveValue("2026-03-20");
    expect(screen.getByLabelText("Branch")).toHaveValue("branch-1");
    expect(useFinancialReport).toHaveBeenLastCalledWith(
      {
        report: "general-ledger",
        accountId: "account-1",
        startDate: "2026-02-10",
        endDate: "2026-03-20",
        branchId: "branch-1",
      },
      true,
    );
    expect(
      screen.getByRole("link", { name: "Clear account filter" }),
    ).toHaveAttribute(
      "href",
      "/financial-reports?report=general-ledger&start=2026-02-10&end=2026-03-20&branch=branch-1",
    );
  });

  it("rejects reversed report periods before changing the authoritative request", () => {
    allowed = true;
    renderFinancialReports();
    const requestBefore = vi.mocked(useFinancialReport).mock.calls.at(-1)?.[0];
    fireEvent.change(screen.getByLabelText("Start date"), {
      target: { value: "2026-09-20" },
    });
    fireEvent.change(screen.getByLabelText("End date"), {
      target: { value: "2026-09-10" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Choose a start date on or before the end date",
    );
    expect(vi.mocked(useFinancialReport).mock.calls.at(-1)?.[0]).toEqual(
      requestBefore,
    );
  });

  it("does not execute a reversed report period supplied by URL", () => {
    allowed = true;
    renderFinancialReports(
      "/financial-reports?report=general-ledger&start=2026-09-20&end=2026-09-10",
    );
    expect(useFinancialReport).toHaveBeenLastCalledWith(
      expect.objectContaining({
        startDate: "2026-09-20",
        endDate: "2026-09-10",
      }),
      false,
    );
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Choose a start date on or before the end date",
    );
  });

  it("explains an empty native report without implying a loading failure", () => {
    allowed = true;
    reportRows = [];
    renderFinancialReports();
    expect(
      screen.getByText(
        /No posted account balances exist for this report scope/i,
      ),
    ).toBeVisible();
  });

  it("keeps a missing native ledger distinct from historical source evidence", () => {
    allowed = true;
    reportErrorStatus = 404;
    renderFinancialReports();
    expect(
      screen.getByText("Native accounting evidence is not admitted"),
    ).toBeVisible();
    expect(
      screen.getByText(
        /Historical QuickBooks source evidence is available separately/i,
      ),
    ).toBeVisible();
    expect(
      screen.getByText(/not substituted for native Accounting records/i),
    ).toBeVisible();
  });

  it("does not mislabel an empty account drilldown as missing native accounting", () => {
    allowed = true;
    reportErrorStatus = 404;
    renderFinancialReports(
      "/financial-reports?report=general-ledger&account=account-1",
    );
    expect(
      screen.getByText("No report available for this account and scope"),
    ).toBeVisible();
    expect(
      screen.getByText(/does not establish a zero balance/i),
    ).toBeVisible();
    expect(
      screen.queryByText("Native accounting evidence is not admitted"),
    ).not.toBeInTheDocument();
  });

  it("does not relabel other report failures as an admission state", () => {
    allowed = true;
    reportErrorStatus = 409;
    renderFinancialReports();
    expect(
      screen.getByText(/authoritative report could not be generated/i),
    ).toBeVisible();
    expect(
      screen.queryByText("Native accounting evidence is not admitted"),
    ).not.toBeInTheDocument();
  });

  it("rejects reversed report periods before changing the authoritative request", () => {
    allowed = true;
    renderFinancialReports();
    const requestBefore = vi.mocked(useFinancialReport).mock.calls.at(-1)?.[0];
    fireEvent.change(screen.getByLabelText("Start date"), {
      target: { value: "2026-09-20" },
    });
    fireEvent.change(screen.getByLabelText("End date"), {
      target: { value: "2026-09-10" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Choose a start date on or before the end date",
    );
    expect(vi.mocked(useFinancialReport).mock.calls.at(-1)?.[0]).toEqual(
      requestBefore,
    );
  });

  it("rejects reversed report periods before changing the authoritative request", () => {
    allowed = true;
    renderFinancialReports();
    const requestBefore = vi.mocked(useFinancialReport).mock.calls.at(-1)?.[0];
    fireEvent.change(screen.getByLabelText("Start date"), {
      target: { value: "2026-09-20" },
    });
    fireEvent.change(screen.getByLabelText("End date"), {
      target: { value: "2026-09-10" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Choose a start date on or before the end date",
    );
    expect(vi.mocked(useFinancialReport).mock.calls.at(-1)?.[0]).toEqual(
      requestBefore,
    );
  });
});
