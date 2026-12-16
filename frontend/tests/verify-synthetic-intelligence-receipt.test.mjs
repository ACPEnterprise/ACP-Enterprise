import test from "node:test";
import assert from "node:assert/strict";
import { validateReceipt } from "./verify-synthetic-intelligence-receipt.mjs";

const sha = "c8a121b00269d899f145c295233f9bec660ca33c";
const validReceipt = () => ({
  schema: "twelvehats.synthetic-demo-intelligence-browser.v1",
  authenticated: true,
  synthetic_only: true,
  serving_sha: sha,
  company_id: "demo-company",
  company_name: "Synthetic Demo",
  tenant_isolation: { demo_context_status: 200, foreign_context_status: 403, status: "PASS" },
  intelligence_chain: {
    beacon: { signal_id: "beacon-1", condition_key: "condition-1", evidence_digest: "digest-b" },
    luminary: { briefing_id: "briefing-1", briefing_digest: "digest-lb", finding_id: "finding-1", finding_digest: "digest-lf" },
    lia: { request_id: "request-1", conversation_id: "conversation-1", evidence_digest: "digest-lia", beacon_context_evidence_count: 1, navigation: [{ available: true, internal_path: "/command-center", required_permission: "COMPANY_AUDIT_READ" }] },
    status: "PASS",
  },
  all_county_operational_acceptance: false,
});

test("accepts a complete exact-SHA synthetic receipt", () => {
  assert.deepEqual(validateReceipt(validReceipt(), sha), []);
});

test("rejects an available destination without permission metadata", () => {
  const receipt = validReceipt();
  receipt.intelligence_chain.lia.navigation[0].required_permission = undefined;
  assert.match(validateReceipt(receipt, sha).join("\n"), /permission metadata/);
});

test("rejects a receipt for a different serving SHA", () => {
  assert.match(validateReceipt(validReceipt(), "0000000000000000000000000000000000000000").join("\n"), /does not match/);
});
