import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, useNavigate } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useFinancialReport } from "../hooks/useFinancialReporting";
import { FinancialReportsRoute } from "./FinancialReportsRoute";

function BrowserControls() {
  const navigate = useNavigate();
  return <><button onClick={() => navigate(-1)}>Browser back</button><button onClick={() => navigate(1)}>Browser forward</button></>;
}

function renderFinancialReports(initialEntry = "/financial-reports") {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <FinancialReportsRoute />
      <BrowserControls />
    </MemoryRouter>,
  );
}

let allowed = false;
let reportRows: Array<Record<string, string>> = [];
let reportErrorStatus: number | null = null;
let reportCurrency = "USD";
vi.mock("../auth", () => ({
  useHasPermission: () => allowed,
  useAuth: () => ({
    activeCompany: {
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
          data: {
            scope: {
              scope_label: "Company",
              branch_id: null,
              includes_company_unassigned: true,
            },
            manifest: {
              report_name: "trial_balance",
              definition_version: "acc-rpt-1.0",
              currency: reportCurrency,
              accounting_basis: "accrual",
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
    reportCurrency = "USD";
    reportRows = [
      {
        account_id: "account-1",
        code: "1100",
        name: "Accounts Receivable",
        classification: "asset",
        beginning_balance: "125.50",
        debits: "20.00",
        credits: "5.00",
        ending_balance: "140.50",
        display_balance: "140.50",
      },
    ];
  });

  it("fails closed without report-read permission", () => {
    renderFinancialReports();
    expect(
      screen.getByText(/not authorized to read financial statements/i),
    ).toBeVisible();
    expect(useFinancialReport).toHaveBeenCalledWith(expect.any(Object), false);
  });

  it("binds a scoped General Ledger deep link to the native report request", () => {
    allowed = true;
    renderFinancialReports(
      "/financial-reports?report=general-ledger&account=account-1",
    );
    expect(vi.mocked(useFinancialReport)).toHaveBeenCalledWith(
      expect.objectContaining({
        accountId: "account-1",
        report: "general-ledger",
      }),
      true,
    );
  });

  it("restores exact General Ledger scope from a reloadable URL", () => {
    allowed = true;
    renderFinancialReports(
      "/financial-reports?report=general-ledger&account=account-1&start=2026-02-10&end=2026-03-20&branch=branch-1",
    );
    expect(screen.getByLabelText("Start date")).toHaveValue("2026-02-10");
    expect(screen.getByLabelText("End date")).toHaveValue("2026-03-20");
    expect(screen.getByLabelText("Branch")).toHaveValue("branch-1");
    expect(vi.mocked(useFinancialReport)).toHaveBeenLastCalledWith(
      {
        report: "general-ledger",
        accountId: "account-1",
        startDate: "2026-02-10",
        endDate: "2026-03-20",
        branchId: "branch-1",
      },
      true,
    );
  });

  it("honors URL end dates and browser navigation after clearing an account", async () => {
    allowed = true;
    renderFinancialReports(
      "/financial-reports?report=general-ledger&account=account-1&start=2026-01-01&end=2026-01-31&branch=branch-1",
    );
    fireEvent.click(screen.getByRole("link", { name: "Clear account filter" }));
    await waitFor(() => expect(vi.mocked(useFinancialReport)).toHaveBeenLastCalledWith(
      expect.objectContaining({ endDate: "2026-01-31", accountId: "" }),
      true,
    ));
    fireEvent.click(screen.getByRole("button", { name: "Browser back" }));
    await waitFor(() => expect(vi.mocked(useFinancialReport)).toHaveBeenLastCalledWith(
      expect.objectContaining({ endDate: "2026-01-31", accountId: "account-1", branchId: "branch-1" }),
      true,
    ));
    fireEvent.click(screen.getByRole("button", { name: "Browser forward" }));
    await waitFor(() => expect(vi.mocked(useFinancialReport)).toHaveBeenLastCalledWith(
      expect.objectContaining({ endDate: "2026-01-31", accountId: "" }),
      true,
    ));
  });

  it("shows scope, cutoff, and independent quality states", () => {
    allowed = true;
    renderFinancialReports();
    expect(useFinancialReport).toHaveBeenCalledWith(expect.any(Object), true);
    expect(screen.getByText(/Company · USD · accrual · cutoff/)).toBeVisible();
    expect(screen.getByText("Integrity: passed")).toBeVisible();
    expect(screen.getByText("Reconciliation: reconciled")).toBeVisible();
    expect(screen.getByText(/Definition acc-rpt-1.0/)).toBeVisible();
    expect(screen.getByText("Audit & source evidence")).toBeVisible();
    expect(
      screen.getByRole("option", { name: "Main Branch (MAIN)" }),
    ).toBeVisible();
    expect(screen.queryByLabelText(/Branch ID/i)).not.toBeInTheDocument();
    expect(screen.getByText("$125.50")).toBeVisible();
    expect(screen.getByText("$140.50")).toBeVisible();
    expect(
      screen.getByRole("link", { name: "Open Cash Flow" }),
    ).toHaveAttribute("href", "/accounting/banking?section=cash-flow");
  });

  it("renders supported two-decimal currencies with one exact affix", () => {
    allowed = true;
    reportCurrency = "EUR";
    renderFinancialReports();
    expect(screen.getByText("€125.50")).toBeVisible();
    expect(screen.queryByText(/€125\.50€/)).not.toBeInTheDocument();
  });

  it.each(["JPY", "BHD"])(
    "fails closed for %s because the native currency is not fixed-cent",
    (currency) => {
      allowed = true;
      reportCurrency = currency;
      reportRows[0] = {
        ...reportRows[0],
        beginning_balance: "40.00",
        debits: "40.00",
        credits: "40.00",
        ending_balance: "40.00",
      };
      renderFinancialReports();
      expect(screen.getAllByText("Unavailable").length).toBeGreaterThan(0);
      expect(screen.queryByText(/40\.00|¥40/)).not.toBeInTheDocument();
    },
  );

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
