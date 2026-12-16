import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import {
  applyAPDisbursement,
  createAccountingVendor,
  getAPAging,
  recordAPDisbursementEvidence,
} from "./accountsPayable";

vi.mock("./client", () => ({ apiClient: { get: vi.fn(), post: vi.fn() } }));
describe("accounts payable API", () => {
  beforeEach(() => vi.clearAllMocks());
  it("requests immutable aging inputs at an explicit cutoff", async () => {
    vi.mocked(apiClient.get).mockResolvedValue({ data: [] });
    await getAPAging("2026-08-26");
    expect(apiClient.get).toHaveBeenCalledWith("/api/v1/accounts-payable/aging", { params: { as_of: "2026-08-26", offset: 0, limit: 100 } });
  });
  it("creates accounting vendor identity without sensitive fields", async () => {
    vi.mocked(apiClient.post).mockResolvedValue({ data: { id: "v" } });
    const input = { code: "V001", legal_name: "Vendor", display_name: "Vendor", provenance: "manual" };
    await createAccountingVendor(input);
    expect(apiClient.post).toHaveBeenCalledWith("/api/v1/accounts-payable/vendors", input);
  });
  it("records and applies evidence without provider or banking credentials", async () => {
    vi.mocked(apiClient.post).mockResolvedValue({ data: { id: "evidence-1" } });
    const input = {
      branch_id: "branch-1", vendor_id: "vendor-1", approver_user_id: "approver-1",
      amount: "80.00", currency: "USD", effective_date: "2026-12-16",
      method_category: "check_evidence", external_reference: "CHECK-100",
      source_system: "operator_evidence", source_identity: "source-1",
      evidence_digest: "a".repeat(64),
    };
    await recordAPDisbursementEvidence(input);
    expect(apiClient.post).toHaveBeenCalledWith("/api/v1/accounts-payable/disbursements", input);
    expect(JSON.stringify(input)).not.toMatch(/routing|account_number|token|credential/i);
    await applyAPDisbursement({ disbursementId: "evidence-1", bill_id: "bill-1", amount: "80.00", idempotency_key: "apply-1" });
    expect(apiClient.post).toHaveBeenLastCalledWith("/api/v1/accounts-payable/disbursements/evidence-1/applications", { bill_id: "bill-1", amount: "80.00", idempotency_key: "apply-1" });
  });
});
