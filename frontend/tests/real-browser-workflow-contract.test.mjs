import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  accountingAcceptanceChecks,
  financialExpectationsDigest,
  formatExactFinancialAmount,
  readCredentialsAfterRuntimeIdentity,
  requireCandidateSha,
  requireContributingTextVisibility,
  requireExactRenderedPath,
  requireFinancialVisibility,
  requireRenderedFinancialProjection,
  requireSingleVisibleFinancialRoot,
  requireCanonicalFinancialDecimal,
  requireRuntimeServingIdentity,
  requireVisibleFinancialValue,
} from "./real-browser-workflow-contract.mjs";

const SHA = "a".repeat(40);
const CHECKSUM = "b".repeat(64);

function sealedAccountingReceipt() {
  const sourceManifest = (reportName) => ({
    checksum: CHECKSUM,
    ledger_cutoff: "c".repeat(64),
    company_id: "company-1",
    branch_id: "branch-1",
    account_id: reportName === "general_ledger" ? "account-1" : null,
    as_of_date: "2026-12-16",
    start_date: reportName === "income_statement" || reportName === "general_ledger" ? "2026-01-01" : null,
    currency: "USD",
    accounting_basis: "accrual",
    scope: { company_id: "company-1", branch_id: "branch-1", scope_label: "Main", includes_company_unassigned: false },
  });
  const financial_report_expectations = {
    trial_balance: {
      report_name: "trial_balance", currency: "USD",
      rows: [{ identity: "ar", section: "", account_code: "1100", account_name: "Receivable", fields: { beginning_balance: "0.00", debits: "125.25", credits: "0.00", ending_balance: "125.25" } }],
      totals: { total_beginning_balance: "0.00", total_debits: "125.25", total_credits: "125.25", total_ending_balance: "0.00" },
      source_manifest: sourceManifest("trial_balance"),
    },
    balance_sheet: {
      report_name: "balance_sheet", currency: "USD",
      rows: [{ identity: "ar", section: "assets", account_code: "1100", account_name: "Receivable", fields: { amount: "125.25" } }],
      totals: { current_earnings: "125.25", total_assets: "125.25", total_liabilities: "0.00", total_equity: "0.00", liabilities_equity_and_current_earnings: "125.25" },
      source_manifest: sourceManifest("balance_sheet"),
    },
    income_statement: {
      report_name: "income_statement", currency: "USD",
      rows: [{ identity: "revenue", section: "revenue", account_code: "4000", account_name: "Café Revenue", fields: { amount: "125.25" } }],
      totals: { total_revenue: "125.25", total_expenses: "0.00", net_income: "125.25" },
      source_manifest: sourceManifest("income_statement"),
    },
    general_ledger: {
      report_name: "general_ledger", currency: "USD",
      rows: [{ identity: "line-1", section: "", account_code: "1100", account_name: "Receivable", fields: { debit: "125.25", credit: "0.00", running_balance: "125.25" } }],
      totals: { ending_balance: "125.25", total_credits: "0.00", total_debits: "125.25" },
      source_manifest: sourceManifest("general_ledger"),
    },
  };
  const scope = {
    candidate_sha: SHA, serving_sha: SHA, environment: "preview", company_id: "company-1", branch_id: "branch-1", receivable_account_id: "account-1",
    as_of: "2026-12-16", start_date: "2026-01-01",
    manifest_checksums: Object.fromEntries(Object.keys(financial_report_expectations).map((name) => [name, CHECKSUM])),
    ledger_cutoffs: Object.fromEntries(Object.keys(financial_report_expectations).map((name) => [name, "c".repeat(64)])),
  };
  return {
    candidate_sha: SHA, serving_sha: SHA, environment: "preview", company_id: "company-1", branch_id: "branch-1", receivable_account_id: "account-1",
    statement_checksums: scope.manifest_checksums,
    financial_report_expectations,
    financial_report_expectations_seal: {
      contract: "twelvehats.accounting-financial-expectations-seal/v1",
      canonicalization: "json-sort-keys-compact-utf8-sha256",
      ...scope,
      expectations_digest: financialExpectationsDigest(scope, financial_report_expectations),
    },
  };
}

const RUNTIME_SCOPE = { candidate_sha: SHA, serving_sha: SHA, environment: "preview", company_id: "company-1", branch_id: "branch-1" };

test("accounting checks use the rendered financial-report contract", () => {
  const checks = accountingAcceptanceChecks(sealedAccountingReceipt(), RUNTIME_SCOPE);
  const ledger = checks.find((item) => item.name === "financial-general-ledger");
  assert.deepEqual(ledger.expected, ["Financial reports", "General Ledger"]);
  assert.equal(
    ledger.path,
    "/financial-reports?report=general-ledger&branch=branch-1&account=account-1",
  );
});

test("financial expectations require an exact canonical runtime and tenant seal", () => {
  const original = sealedAccountingReceipt();
  assert.throws(
    () => accountingAcceptanceChecks(
      { ...original, financial_report_expectations_seal: undefined },
      RUNTIME_SCOPE,
    ),
    /lacks sealed financial expectations/,
  );
  for (const [field, value] of [
    ["expectations_digest", "c".repeat(64)],
    ["company_id", "company-2"],
    ["branch_id", "branch-2"],
    ["receivable_account_id", "account-2"],
    ["serving_sha", "c".repeat(40)],
  ]) {
    const changed = structuredClone(original);
    changed.financial_report_expectations_seal[field] = value;
    assert.throws(
      () => accountingAcceptanceChecks(changed, RUNTIME_SCOPE),
      /seal|scope|runtime receipt/,
    );
  }
  const changedChecksum = structuredClone(original);
  changedChecksum.financial_report_expectations.trial_balance.source_manifest.checksum = "c".repeat(64);
  assert.throws(
    () => accountingAcceptanceChecks(changedChecksum, RUNTIME_SCOPE),
    /checksum binding|canonical seal/,
  );
  const changedLedgerAccount = structuredClone(original);
  changedLedgerAccount.financial_report_expectations.general_ledger.source_manifest.account_id = "account-2";
  assert.throws(
    () => accountingAcceptanceChecks(changedLedgerAccount, RUNTIME_SCOPE),
    /account scope/,
  );
  const timestampCutoff = structuredClone(original);
  timestampCutoff.financial_report_expectations.trial_balance.source_manifest.ledger_cutoff = "2026-12-16T12:00:00+00:00";
  timestampCutoff.financial_report_expectations_seal.ledger_cutoffs.trial_balance = "2026-12-16T12:00:00+00:00";
  assert.throws(
    () => accountingAcceptanceChecks(timestampCutoff, RUNTIME_SCOPE),
    /cutoff binding/,
  );
});

test("labeled financial rows reject values placed in the wrong account, section, or field", () => {
  const cases = [
    {
      report_name: "trial_balance",
      currency: "USD",
      rows: [{ identity: "ar", section: "", account_code: "1100", account_name: "Receivable", fields: { beginning_balance: "0.00", debits: "125.25", credits: "0.00", ending_balance: "125.25" } }],
      totals: { total_beginning_balance: "0.00", total_debits: "125.25", total_credits: "0.00", total_ending_balance: "125.25" },
    },
    {
      report_name: "balance_sheet",
      currency: "USD",
      rows: [{ identity: "cash", section: "assets", account_code: "1000", account_name: "Cash", fields: { amount: "125.25" } }],
      totals: { total_assets: "125.25", total_liabilities: "0.00", total_equity: "0.00", current_earnings: "125.25", liabilities_equity_and_current_earnings: "125.25" },
    },
    {
      report_name: "income_statement",
      currency: "USD",
      rows: [{ identity: "sales", section: "revenue", account_code: "4000", account_name: "Sales", fields: { amount: "125.25" } }],
      totals: { total_revenue: "125.25", total_expenses: "0.00", net_income: "125.25" },
    },
    {
      report_name: "general_ledger",
      currency: "USD",
      rows: [{ identity: "line-1", section: "", account_code: "1100", account_name: "Receivable", fields: { debit: "125.25", credit: "0.00", running_balance: "125.25" } }],
      totals: { total_debits: "125.25", total_credits: "0.00", ending_balance: "125.25" },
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
  assert.throws(
    () => requireVisibleFinancialValue(
      { raw: "Unavailable", text: "Unavailable", visible: true },
      "USD",
    ),
    /not canonical Numeric/,
  );
  assert.throws(
    () => requireVisibleFinancialValue(
      { raw: "", text: "$0.00", visible: true },
      "USD",
    ),
    /not canonical Numeric/,
  );
});

test("Numeric(18,2) formatting preserves cents beyond Number safe integer", () => {
  assert.equal(
    formatExactFinancialAmount("9007199254740992.01", "USD"),
    "$9,007,199,254,740,992.01",
  );
  assert.equal(formatExactFinancialAmount("-125.25", "USD"), "-$125.25");
  assert.equal(formatExactFinancialAmount("1234.56", "EUR"), "€1,234.56");
  for (const currency of ["JPY", "BHD"]) {
    assert.throws(
      () => formatExactFinancialAmount("40.00", currency),
      /unsupported by fixed-cent reporting/,
    );
  }
  assert.throws(
    () => requireVisibleFinancialValue(
      { raw: "40.00", text: "$40.00$", visible: true },
      "USD",
    ),
    /raw amount and currency/,
  );
  assert.throws(
    () => requireVisibleFinancialValue(
      { raw: "40.00", text: "40.00€", visible: true },
      "EUR",
    ),
    /raw amount and currency/,
  );
  assert.throws(
    () => requireVisibleFinancialValue(
      { raw: "40.00", text: "¥40.00¥0", visible: true },
      "JPY",
    ),
    /unsupported by fixed-cent reporting/,
  );
  for (const invalid of ["", " 1.00", "1", "1.0", "01.00", "+1.00", "1e2", "-0.00", "10000000000000000.00"]) {
    assert.throws(
      () => requireCanonicalFinancialDecimal(invalid),
      /not canonical Numeric/,
    );
  }
});

test("financial visibility rejects hidden or transparent ancestors", () => {
  const rect = { width: 10, height: 10 };
  assert.equal(
    requireFinancialVisibility(
      [{ display: "block", visibility: "visible", opacity: "1" }],
      rect,
    ),
    true,
  );
  for (const styles of [
    [{ display: "none", visibility: "visible", opacity: "1" }],
    [{ display: "block", visibility: "hidden", opacity: "1" }],
    [{ display: "block", visibility: "visible", opacity: "1" }, { display: "block", visibility: "visible", opacity: "0" }],
  ]) {
    assert.throws(
      () => requireFinancialVisibility(styles, rect),
      /not visibly rendered/,
    );
  }
  assert.throws(
    () => requireFinancialVisibility(
      [{ display: "block", visibility: "visible", opacity: "1" }],
      { width: 0, height: 10 },
    ),
    /not visibly rendered/,
  );
});

test("hidden child text cannot contribute to a visible financial value", () => {
  assert.equal(
    requireContributingTextVisibility([{ text: "$125.25", visible: true }]),
    true,
  );
  assert.throws(
    () => requireContributingTextVisibility([
      { text: "$", visible: true },
      { text: "125.25", visible: false },
    ]),
    /hidden contributor/,
  );
});

test("active route rejects zero or multiple visible financial report roots", () => {
  const active = { visible: true, report_name: "trial_balance" };
  assert.equal(requireSingleVisibleFinancialRoot([active]), active);
  assert.throws(
    () => requireSingleVisibleFinancialRoot([]),
    /exactly one visible financial report root/,
  );
  assert.throws(
    () => requireSingleVisibleFinancialRoot([
      active,
      { visible: true, report_name: "general_ledger" },
    ]),
    /exactly one visible financial report root/,
  );
  assert.equal(
    requireSingleVisibleFinancialRoot([
      active,
      { visible: false, report_name: "general_ledger" },
    ]),
    active,
  );
});

test("empty projections and missing report totals fail closed", () => {
  const empty = {
    report_name: "income_statement",
    currency: "USD",
    rows: [],
    totals: { total_revenue: "0.00", total_expenses: "0.00", net_income: "0.00" },
  };
  assert.throws(() => requireRenderedFinancialProjection(empty, empty), /projection is empty/);
  const expected = {
    ...empty,
    rows: [{ identity: "sales", section: "revenue", account_code: "4000", account_name: "Sales", fields: { amount: "1.00" } }],
  };
  assert.throws(
    () => requireRenderedFinancialProjection(expected, { ...expected, totals: { net_income: "1.00" } }),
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

test("workflow seals accounting runtime scope before reading credentials", () => {
  const source = readFileSync(
    new URL("./real-browser-workflow.mjs", import.meta.url),
    "utf8",
  );
  assert.ok(source.indexOf("const accountingChecks =") > source.indexOf("const runtimeIdentity ="));
  assert.ok(source.indexOf("const accountingChecks =") < source.indexOf("const credentials ="));
  assert.match(source, /OM2B_EXPECTED_COMPANY_ID/);
  assert.match(source, /OM2B_EXPECTED_BRANCH_ID/);
});

test("rendered path must equal the requested scoped path", () => {
  const requested = "/financial-reports?report=general-ledger&account=account-1";
  assert.equal(requireExactRenderedPath(requested, requested), requested);
  assert.throws(
    () => requireExactRenderedPath(requested, "/financial-reports"),
    /does not match requested path/,
  );
});
