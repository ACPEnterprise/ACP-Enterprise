import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { requireRenderedFinancialProjection } from "./real-browser-workflow-contract.mjs";

const fixture = JSON.parse(
  readFileSync(
    new URL("./fixtures/accounting-financial-report-expectations.v1.json", import.meta.url),
    "utf8",
  ),
);

test("Python financial expectation fixture satisfies the browser contract", () => {
  assert.deepEqual(Object.keys(fixture).sort(), [
    "balance_sheet",
    "general_ledger",
    "income_statement",
    "trial_balance",
  ]);
  for (const [name, expectation] of Object.entries(fixture)) {
    assert.equal(
      requireRenderedFinancialProjection(expectation, expectation).report_name,
      name,
    );
  }
});
