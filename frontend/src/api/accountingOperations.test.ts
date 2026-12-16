import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  assignAccountingControl,
  createAccountingAccount,
  createAccountingChart,
  createAccountingPeriod,
} from "./accountingOperations";
import { apiClient } from "./client";

vi.mock("./client", () => ({
  apiClient: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
}));

describe("accounting setup API", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(apiClient.post).mockResolvedValue({ data: { id: "created" } });
  });

  it("preserves exact chart and account provenance request shapes", async () => {
    const chart = {
      name: "All County accrual",
      currency: "USD",
      accounting_basis: "accrual",
      source_checksum: "a".repeat(64),
      effective_at: "2026-12-01T00:00:00.000Z",
    };
    const account = {
      chart_version_id: "chart-1",
      code: "1000",
      name: "Operating checking",
      classification: "asset" as const,
      normal_balance: "debit" as const,
      effective_from: "2026-12-01",
      source_system: "quickbooks_online",
      source_company_id: "realm-1",
      source_account_id: "qbo-account-42",
      source_code: "1000",
      source_type: "Bank",
      source_subtype: "Checking",
      source_checksum: "b".repeat(64),
    };

    await createAccountingChart(chart);
    await createAccountingAccount(account);

    expect(apiClient.post).toHaveBeenNthCalledWith(
      1,
      "/api/v1/accounting/charts",
      chart,
    );
    expect(apiClient.post).toHaveBeenNthCalledWith(
      2,
      "/api/v1/accounting/accounts",
      account,
    );
  });

  it("uses the governed control and period endpoints without actor identities", async () => {
    const control = {
      account_id: "account-1",
      control_role: "accounts_receivable",
      qualifier: "USD",
      effective_from: "2026-12-01",
    };
    const period = {
      name: "December 2026",
      start_date: "2026-12-01",
      end_date: "2026-12-31",
    };

    await assignAccountingControl(control);
    await createAccountingPeriod(period);

    expect(apiClient.post).toHaveBeenNthCalledWith(
      1,
      "/api/v1/accounting/control-accounts",
      control,
    );
    expect(apiClient.post).toHaveBeenNthCalledWith(
      2,
      "/api/v1/accounting/periods",
      period,
    );
  });
});
