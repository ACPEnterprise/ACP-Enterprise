import { describe, expect, it } from "vitest";
import {
  requireAccountingAuthorization,
  requireAccountingWorkspaceChecks,
  requireAuthorizedRuntimeHealth,
  requireFixtureScope,
  requireFinancialReportEvidence,
  requireGovernedAccountingRoles,
  requireLogoutIsolation,
  requireRenderedLocation,
  requireRenderedEvidence,
  requireServingSha,
} from "./real-browser-workflow-contract.mjs";

const SHA = "a".repeat(40);

describe("real browser workflow evidence contract", () => {
  it("requires an exact lowercase serving SHA", () => {
    expect(requireServingSha(SHA)).toBe(SHA);
    for (const invalid of [undefined, "", "a".repeat(39), "A".repeat(40), `${SHA}0`]) {
      expect(() => requireServingSha(invalid)).toThrow(/exact lowercase Git SHA/);
    }
  });

  it("requires an explicit fixture Company and Branch", () => {
    expect(requireFixtureScope({ company_id: "company-1", branch_id: "branch-1" })).toEqual({
      companyId: "company-1",
      branchId: "branch-1",
    });
    for (const invalid of [{}, { company_id: "company-1" }, { company_id: "", branch_id: "branch-1" }]) {
      expect(() => requireFixtureScope(invalid)).toThrow(/Company and Branch/);
    }
  });

  it("accepts only healthy, exact-SHA, non-production runtime identity", () => {
    const valid = { status: "healthy", version: SHA, environment: "qualification" };
    expect(requireAuthorizedRuntimeHealth(valid, SHA, valid)).toBe(valid);
    for (const invalid of [
      { ...valid, status: "degraded" },
      { ...valid, version: "b".repeat(40) },
      { ...valid, environment: "production" },
      { ...valid, environment: "Production" },
      { ...valid, environment: "production " },
      { ...valid, environment: "   " },
      { ...valid, environment: "" },
      { status: "healthy", version: SHA },
    ]) {
      expect(() => requireAuthorizedRuntimeHealth(invalid, SHA, valid)).toThrow(/authorized non-production/);
    }
    expect(() => requireAuthorizedRuntimeHealth(valid, SHA, { ...valid, environment: "preview" })).toThrow(/fixture receipt/);
  });

  it("binds the final rendered pathname and query to the requested scope", () => {
    const requested = "/financial-reports?report=general-ledger&account=account-1";
    expect(requireRenderedLocation(requested, requested, "http://127.0.0.1:18182", "GL scope")).toBe(requested);
    expect(() => requireRenderedLocation(
      "/financial-reports?report=general-ledger",
      requested,
      "http://127.0.0.1:18182",
      "GL scope",
    )).toThrow(/account=account-1/);
  });

  it("binds accounting authorization to the runtime and fixture tenant", () => {
    const health = { status: "healthy", version: SHA, environment: "preview" };
    const receipt = { company_id: "company-1", branch_id: "branch-1", serving_sha: SHA };
    const authorization = {
      environment: "isolated_synthetic",
      allow_financial_fixture_mutation: true,
      expected_serving_sha: SHA,
      expected_runtime_environment: "preview",
      company_id: "company-1",
      branch_id: "branch-1",
    };
    expect(requireAccountingAuthorization(authorization, receipt, health, SHA)).toBe(true);
    for (const invalid of [
      { ...authorization, environment: "production" },
      { ...authorization, allow_financial_fixture_mutation: false },
      { ...authorization, expected_serving_sha: "b".repeat(40) },
      { ...authorization, expected_runtime_environment: "production" },
      { ...authorization, company_id: "company-2" },
      { ...authorization, branch_id: "branch-2" },
    ]) {
      expect(() => requireAccountingAuthorization(invalid, receipt, health, SHA)).toThrow(/do not match/);
    }
    expect(() => requireAccountingAuthorization(authorization, { ...receipt, serving_sha: "b".repeat(40) }, health, SHA)).toThrow(/do not match/);
    expect(() => requireAccountingAuthorization(
      { ...authorization, company_id: undefined },
      { ...receipt, company_id: undefined },
      health,
      SHA,
    )).toThrow(/do not match/);
    expect(() => requireAccountingAuthorization(
      { ...authorization, branch_id: "" },
      { ...receipt, branch_id: "" },
      health,
      SHA,
    )).toThrow(/do not match/);
  });

  it("requires exact decimal statement evidence for rendered accounting", () => {
    const receipt = {
      financial_reports: {
        currency: "USD",
        trial_balance: { total_debits: "1175.25", total_credits: "1175.25" },
        balance_sheet: { total_assets: "175.25", liabilities_equity_and_current_earnings: "175.25" },
        income_statement: { total_revenue: "175.25", total_expenses: "0.00", net_income: "175.25" },
        general_ledger: {
          account_code: "1100",
          account_name: "Synthetic receivable",
          source_type: "service_sale",
          source_identity: "fixture-1",
          fixture_debit: "125.25",
          fixture_credit: "0.00",
        },
      },
    };
    expect(requireFinancialReportEvidence(receipt).rendered).toMatchObject({
      trialDebits: "USD 1,175.25",
      totalAssets: "USD 175.25",
      netIncome: "USD 175.25",
      ledgerFixtureDebit: "USD 125.25",
    });
    expect(() => requireFinancialReportEvidence({})).toThrow(/exact rendered/);
    expect(() => requireFinancialReportEvidence({
      ...receipt,
      financial_reports: { ...receipt.financial_reports, currency: "US dollars" },
    })).toThrow(/exact rendered/);
    expect(() => requireFinancialReportEvidence({
      ...receipt,
      financial_reports: {
        ...receipt.financial_reports,
        trial_balance: { total_debits: "175.2", total_credits: "175.25" },
      },
    })).toThrow(/exact rendered/);
  });

  it("rejects swapped, duplicated, or misplaced labeled values", () => {
    const expected = [
      { label: "Trial Balance total debits", text: "USD 125.25" },
      { label: "Trial Balance total credits", text: "USD 0.00" },
    ];
    expect(requireRenderedEvidence([
      { label: "Trial Balance total debits", text: "USD 125.25", count: 1, visible: true },
      { label: "Trial Balance total credits", text: "USD 0.00", count: 1, visible: true },
    ], expected, "trial balance")).toBe(true);
    expect(() => requireRenderedEvidence([
      { label: "Trial Balance total debits", text: "USD 0.00", count: 1, visible: true },
      { label: "Trial Balance total credits", text: "USD 125.25", count: 1, visible: true },
    ], expected, "trial balance")).toThrow(/total debits/);
    expect(() => requireRenderedEvidence([
      { label: "Trial Balance total debits", text: "USD 125.25", count: 2, visible: true },
      { label: "Trial Balance total credits", text: "USD 0.00", count: 1, visible: true },
    ], expected, "trial balance")).toThrow(/total debits/);
    expect(() => requireRenderedEvidence([
      { label: "Trial Balance total debits", text: "USD 125.25", count: 1, visible: false },
      { label: "Trial Balance total credits", text: "USD 0.00", count: 1, visible: true },
    ], expected, "trial balance")).toThrow(/total debits/);
  });

  it("requires every governed accounting workspace exactly once in read-only mode", () => {
    const checks = [
      "/accounting/close",
      "/accounting/exceptions",
      "/accounting/ar-reconciliation",
      "/accounting/ap-reconciliation",
      "/accounting/source-posting",
      "/accounting/audit",
    ].map((path) => ({ path, read_only: true, mutation_enabled: false, expected: ["Heading", "Boundary"] }));
    expect(requireAccountingWorkspaceChecks(checks)).toBe(true);
    expect(() => requireAccountingWorkspaceChecks(checks.slice(1))).toThrow(/every governed route/);
    expect(() => requireAccountingWorkspaceChecks([
      ...checks.slice(0, -1),
      { ...checks.at(-1), mutation_enabled: true },
    ])).toThrow(/read-only contract/);
    expect(() => requireAccountingWorkspaceChecks([
      ...checks,
      { ...checks[0] },
    ])).toThrow(/every governed route/);
  });

  it("requires distinct preparer, approver, and poster authority for governed mutation campaigns", () => {
    const roles = {
      preparer: { actor_id: "preparer", permission_codes: ["COMPANY_ACCOUNTING_JOURNAL_PREPARE"] },
      approver: { actor_id: "approver", permission_codes: ["COMPANY_ACCOUNTING_FINANCE_APPROVE"] },
      poster: { actor_id: "poster", permission_codes: ["COMPANY_ACCOUNTING_JOURNAL_POST"] },
    };
    expect(requireGovernedAccountingRoles(roles)).toBe(true);
    expect(() => requireGovernedAccountingRoles({
      ...roles,
      poster: { ...roles.poster, actor_id: "approver" },
    })).toThrow(/must be distinct/);
    expect(() => requireGovernedAccountingRoles({
      ...roles,
      approver: { ...roles.approver, permission_codes: [] },
    })).toThrow(/approver authority/);
  });

  it("binds logout isolation and reauthentication to the fixture Company", () => {
    const receipt = { company_id: "company-1" };
    const observation = {
      signed_out_path: "/login",
      protected_financial_text_visible: false,
      reauthenticated_company_id: "company-1",
      reauthenticated_path: "/accounting",
    };
    expect(requireLogoutIsolation(observation, receipt)).toBe(true);
    expect(() => requireLogoutIsolation({
      ...observation,
      protected_financial_text_visible: true,
    }, receipt)).toThrow(/cache isolation/);
    expect(() => requireLogoutIsolation({
      ...observation,
      reauthenticated_company_id: "company-2",
    }, receipt)).toThrow(/persistence/);
  });
});
