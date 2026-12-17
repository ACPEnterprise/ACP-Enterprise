import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiClient } from "./client";
import {
  financialReportEvidenceJson,
  getFinancialReport,
  type GeneralLedger,
} from "./financialReporting";

vi.mock("./client", () => ({ apiClient: { get: vi.fn() } }));

describe("financial reporting API", () => {
  beforeEach(() => vi.clearAllMocks());

  it("requests an as-of trial balance from the native ledger", async () => {
    vi.mocked(apiClient.get).mockResolvedValue({ data: {} });
    await getFinancialReport({
      report: "trial-balance",
      startDate: "2026-01-01",
      endDate: "2026-08-27",
    });
    expect(apiClient.get).toHaveBeenCalledWith(
      "/api/v1/accounting/reports/trial-balance",
      { params: { as_of: "2026-08-27" } },
    );
  });

  it("preserves explicit range and Branch scope for GL detail", async () => {
    vi.mocked(apiClient.get).mockResolvedValue({ data: {} });
    await getFinancialReport({
      report: "general-ledger",
      startDate: "2026-01-01",
      endDate: "2026-08-27",
      branchId: "branch-1",
      accountId: "account-1",
    });
    expect(apiClient.get).toHaveBeenCalledWith(
      "/api/v1/accounting/reports/general-ledger",
      {
        params: {
          start_date: "2026-01-01",
          end_date: "2026-08-27",
          branch_id: "branch-1",
          account_id: "account-1",
        },
      },
    );
  });

  it("serializes canonical evidence deterministically without decimal coercion", () => {
    const report = {
      scope: { branch_id: null, includes_company_unassigned: true, scope_label: "Company" },
      manifest: {
        report_name: "general_ledger", definition_version: "acc-rpt-1.1",
        company_id: "company-1", branch_id: null, currency: "USD",
        accounting_basis: "accrual", chart_version_id: "chart-1", chart_version: 9,
        accounting_policy_versions: ["posting-v9"], timezone: "America/New_York",
        start_date: "2026-01-01", as_of_date: "2026-12-16", period_id: "period-1",
        period_status: "open", ledger_cutoff: "a".repeat(64), contributing_line_count: 1,
        generated_at: "2026-12-16T15:00:00Z", requested_by_user_id: "user-1",
        checksum: "b".repeat(64),
      },
      quality: {
        completeness: "complete", freshness: "current", reconciliation: "not_applicable",
        integrity: "passed", review: "unreviewed", variance: null,
        source_population_count: 1, active_exception_count: 0, latest_source_as_of: null,
      },
      account_id: null,
      beginning_balance: "9007199254740993.01",
      total_debits: "0.00",
      total_credits: "0.00",
      ending_balance: "9007199254740993.01",
      rows: [],
    } satisfies GeneralLedger;
    const first = financialReportEvidenceJson(report);
    const second = financialReportEvidenceJson(report);
    expect(first).toBe(second);
    expect(first).toContain('"beginning_balance": "9007199254740993.01"');
    expect(first.endsWith("\n")).toBe(true);
    expect(first).toContain('"account_id": null');
    expect(first.indexOf('"account_id"')).toBeLessThan(first.indexOf('"beginning_balance"'));
  });
});
