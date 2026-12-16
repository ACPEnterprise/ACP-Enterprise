#!/usr/bin/env node

import { readFileSync } from "node:fs";

const SCHEMA = "twelvehats.synthetic-demo-intelligence-browser.v1";

const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
const isSha = (value) => typeof value === "string" && /^[0-9a-f]{40}$/i.test(value);
const hasText = (value) => typeof value === "string" && value.length > 0;

export function validateReceipt(receipt, expectedServingSha) {
  const errors = [];
  const requireValue = (condition, message) => { if (!condition) errors.push(message); };
  const chain = receipt?.intelligence_chain;
  const tenant = receipt?.tenant_isolation;
  const navigation = chain?.lia?.navigation;

  requireValue(isObject(receipt), "receipt must be an object");
  requireValue(receipt?.schema === SCHEMA, "receipt schema is not the governed synthetic intelligence schema");
  requireValue(receipt?.status !== "FAIL", "receipt records a failed run");
  requireValue(receipt?.authenticated === true, "receipt is not authenticated");
  requireValue(receipt?.synthetic_only === true, "receipt is not explicitly synthetic-only");
  requireValue(isSha(receipt?.serving_sha), "receipt serving_sha is not an exact commit SHA");
  requireValue(receipt?.serving_sha === expectedServingSha, "receipt serving_sha does not match the expected commit SHA");
  requireValue(hasText(receipt?.company_id) && hasText(receipt?.company_name), "receipt is missing the selected tenant identity");

  requireValue(isObject(tenant), "tenant isolation observations are missing");
  requireValue(tenant?.status === "PASS", "tenant isolation did not pass");
  requireValue([200, 204].includes(tenant?.demo_context_status), "demo tenant context was not accepted");
  requireValue([401, 403].includes(tenant?.foreign_context_status), "foreign tenant context was not denied");

  requireValue(isObject(chain), "Beacon → Luminary → LIA chain is missing");
  requireValue(chain?.status === "PASS", "intelligence chain did not pass");
  requireValue(hasText(chain?.beacon?.signal_id) && hasText(chain?.beacon?.condition_key) && hasText(chain?.beacon?.evidence_digest), "Beacon evidence identity is incomplete");
  requireValue(hasText(chain?.luminary?.briefing_id) && hasText(chain?.luminary?.briefing_digest), "Luminary briefing identity is incomplete");
  requireValue(hasText(chain?.luminary?.finding_id) && hasText(chain?.luminary?.finding_digest), "Luminary finding identity is incomplete");
  requireValue(hasText(chain?.lia?.request_id) && hasText(chain?.lia?.conversation_id) && hasText(chain?.lia?.evidence_digest), "LIA evidence identity is incomplete");
  requireValue(Number.isInteger(chain?.lia?.beacon_context_evidence_count) && chain.lia.beacon_context_evidence_count > 0, "LIA receipt does not prove Beacon evidence entered composition");

  requireValue(Array.isArray(navigation), "LIA navigation observations are missing");
  for (const [index, item] of (navigation ?? []).entries()) {
    requireValue(isObject(item), `navigation[${index}] is not an object`);
    if (item?.available === false) {
      requireValue(!item?.internal_path, `navigation[${index}] exposes a path while unavailable`);
    } else {
      requireValue(hasText(item?.internal_path), `navigation[${index}] lacks a usable path`);
      requireValue(hasText(item?.required_permission), `navigation[${index}] lacks server permission metadata`);
    }
  }

  requireValue(receipt?.all_county_operational_acceptance === false, "receipt must not claim real All County acceptance");
  return errors;
}

if (process.argv[1] === new URL(import.meta.url).pathname) {
  const [, , receiptPath, expectedServingSha] = process.argv;
  if (!receiptPath || !isSha(expectedServingSha)) {
    console.error("usage: node verify-synthetic-intelligence-receipt.mjs RECEIPT_PATH EXPECTED_SERVING_SHA");
    process.exitCode = 2;
  } else {
    let receipt;
    try {
      receipt = JSON.parse(readFileSync(receiptPath, "utf8"));
    } catch (error) {
      console.error(`unable to read receipt: ${error.message}`);
      process.exitCode = 1;
    }
    if (receipt) {
      const errors = validateReceipt(receipt, expectedServingSha);
      if (errors.length) {
        console.error(errors.map((error) => `- ${error}`).join("\n"));
        process.exitCode = 1;
      } else {
        console.log(JSON.stringify({ status: "PASS", receipt: receiptPath, serving_sha: expectedServingSha }));
      }
    }
  }
}
