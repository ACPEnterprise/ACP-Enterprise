import assert from "node:assert/strict";
import test from "node:test";

import {
  accountingAcceptanceChecks,
  readCredentialsAfterRuntimeIdentity,
  requireCandidateSha,
  requireExactRenderedPath,
  requireRenderedFinancialProjection,
  requireRuntimeServingIdentity,
  requireVisibleFinancialValue,
} from "./real-browser-workflow-contract.mjs";

const SHA = "a".repeat(40);

test("accounting checks use the rendered financial-report contract", () => {
  const financial_report_expectations = Object.fromEntries(
    ["trial_balance", "balance_sheet", "income_statement", "general_ledger"].map((report_name) => [report_name, { report_name, rows: [], totals: {} }]),
  );
  const checks = accountingAcceptanceChecks({ receivable_account_id: "account-1", financial_report_expectations });
  const ledger = checks.find((item) => item.name === "financial-general-ledger");
  assert.deepEqual(ledger.expected, ["Financial reports", "General Ledger"]);
  assert.equal(
    ledger.path,
    "/financial-reports?report=general-ledger&account=account-1",
  );
});

test("labeled financial rows reject values placed in the wrong account, section, or field", () => {
  const cases = [
    {
      report_name: "trial_balance",
      currency: "USD",
      rows: [{ identity: "ar", section: "", account_code: "1100", account_name: "Receivable", fields: { beginning_balance: "0", debits: "125.25", credits: "0", ending_balance: "125.25" } }],
      totals: { total_beginning_balance: "0", total_debits: "125.25", total_credits: "0", total_ending_balance: "125.25" },
    },
    {
      report_name: "balance_sheet",
      currency: "USD",
      rows: [{ identity: "cash", section: "assets", account_code: "1000", account_name: "Cash", fields: { amount: "125.25" } }],
      totals: { total_assets: "125.25", total_liabilities: "0", total_equity: "0", current_earnings: "125.25", liabilities_equity_and_current_earnings: "125.25" },
    },
    {
      report_name: "income_statement",
      currency: "USD",
      rows: [{ identity: "sales", section: "revenue", account_code: "4000", account_name: "Sales", fields: { amount: "125.25" } }],
      totals: { total_revenue: "125.25", total_expenses: "0", net_income: "125.25" },
    },
    {
      report_name: "general_ledger",
      currency: "USD",
      rows: [{ identity: "line-1", section: "", account_code: "1100", account_name: "Receivable", fields: { debit: "125.25", credit: "0", running_balance: "125.25" } }],
      totals: { total_debits: "125.25", total_credits: "0", ending_balance: "125.25" },
    },
  ];
  for (const expected of cases) {
    assert.equal(requireRenderedFinancialProjection(expected, expected).report_name, expected.report_name);
    assert.throws(
      () => requireRenderedFinancialProjection(expected, {
        ...expected,
        rows: expected.rows.map((row) => ({ ...row, section: row.section === "assets" ? "liabilities" : "wrong-section" })),
      }),
      /section is invalid|does not match its labeled receipt/,
    );
    assert.throws(
      () => requireRenderedFinancialProjection(expected, {
        ...expected,
        rows: expected.rows.map((row) => ({ ...row, account_name: "Wrong account" })),
      }),
      /does not match its labeled receipt/,
    );
  }
});

test("visible financial values bind raw decimal, currency, and visibility", () => {
  assert.equal(
    requireVisibleFinancialValue(
      { raw: "125.25", text: "$125.25", visible: true },
      "USD",
    ),
    "125.25",
  );
  assert.throws(
    () => requireVisibleFinancialValue(
      { raw: "125.25", text: "€125.25", visible: true },
      "USD",
    ),
    /raw amount and currency/,
  );
  assert.throws(
    () => requireVisibleFinancialValue(
      { raw: "125.25", text: "$925.25", visible: true },
      "USD",
    ),
    /raw amount and currency/,
  );
  assert.throws(
    () => requireVisibleFinancialValue(
      { raw: "125.25", text: "$125.25", visible: false },
      "USD",
    ),
    /not visibly rendered/,
  );
});

test("empty projections and missing report totals fail closed", () => {
  const empty = {
    report_name: "income_statement",
    currency: "USD",
    rows: [],
    totals: { total_revenue: "0", total_expenses: "0", net_income: "0" },
  };
  assert.throws(() => requireRenderedFinancialProjection(empty, empty), /projection is empty/);
  const expected = {
    ...empty,
    rows: [{ identity: "sales", section: "revenue", account_code: "4000", account_name: "Sales", fields: { amount: "1" } }],
  };
  assert.throws(
    () => requireRenderedFinancialProjection(expected, { ...expected, totals: { net_income: "1" } }),
    /total labels are incomplete/,
  );
});

const IDENTITY = {
  healthEnvironment: "preview",
  healthSha: SHA,
  healthStatus: "alive",
  markerEnvironment: "preview",
  markerSha: SHA,
};

test("candidate, preview marker, and health identity must be exact and equal", () => {
  assert.equal(requireCandidateSha(SHA), SHA);
  assert.deepEqual(requireRuntimeServingIdentity(SHA, IDENTITY), {
    environment: "preview",
    servingSha: SHA,
  });
  assert.throws(() => requireCandidateSha("a".repeat(39)), /exact lowercase Git SHA/);
  assert.throws(() => requireRuntimeServingIdentity(SHA, undefined), /did not expose/);
  assert.throws(
    () => requireRuntimeServingIdentity(SHA, { ...IDENTITY, markerSha: "b".repeat(40) }),
    /does not match candidate/,
  );
  assert.throws(
    () => requireRuntimeServingIdentity(SHA, { ...IDENTITY, markerEnvironment: "production" }),
    /not the authorized preview/,
  );
  assert.throws(
    () => requireRuntimeServingIdentity(SHA, { ...IDENTITY, healthSha: "b".repeat(40) }),
    /does not match the health preflight SHA/,
  );
});

test("credential bytes are unavailable until exact preview runtime identity passes", () => {
  let reads = 0;
  const io = {
    stat: () => ({ mode: 0o100600 }),
    read: () => {
      reads += 1;
      return JSON.stringify({ email: "synthetic@example.test", password: "synthetic" });
    },
  };
  assert.throws(
    () => readCredentialsAfterRuntimeIdentity(null, "/private/credentials", io),
    /cannot be read before/,
  );
  assert.equal(reads, 0);
  assert.equal(
    readCredentialsAfterRuntimeIdentity(
      { environment: "preview", servingSha: SHA },
      "/private/credentials",
      io,
    ).email,
    "synthetic@example.test",
  );
  assert.equal(reads, 1);
});

test("rendered path must equal the requested scoped path", () => {
  const requested = "/financial-reports?report=general-ledger&account=account-1";
  assert.equal(requireExactRenderedPath(requested, requested), requested);
  assert.throws(
    () => requireExactRenderedPath(requested, "/financial-reports"),
    /does not match requested path/,
  );
});
