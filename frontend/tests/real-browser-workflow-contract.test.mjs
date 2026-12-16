import assert from "node:assert/strict";
import test from "node:test";

import {
  accountingAcceptanceChecks,
  requireCandidateSha,
  requireExactRenderedPath,
  requireRuntimeServingIdentity,
} from "./real-browser-workflow-contract.mjs";

const SHA = "a".repeat(40);

test("accounting checks use the rendered financial-report contract", () => {
  const checks = accountingAcceptanceChecks({ receivable_account_id: "account-1" });
  const ledger = checks.find((item) => item.name === "account-scoped-general-ledger");
  assert.deepEqual(ledger.expected, [
    "Financial reports",
    "General Ledger",
    "Account drilldown is active",
    "Synthetic receivable",
    "USD 125.25",
  ]);
  assert.equal(
    ledger.path,
    "/financial-reports?report=general-ledger&account=account-1",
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

test("rendered path must equal the requested scoped path", () => {
  const requested = "/financial-reports?report=general-ledger&account=account-1";
  assert.equal(requireExactRenderedPath(requested, requested), requested);
  assert.throws(
    () => requireExactRenderedPath(requested, "/financial-reports"),
    /does not match requested path/,
  );
});
