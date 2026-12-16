import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiClient } from "./client";
import { applyQboSafeMajority, decideQboReview, getQboApplicationLedger, getQboReviewQueue } from "./qboNativeApplication";

vi.mock("./client", () => ({ apiClient: { get: vi.fn(), post: vi.fn() } }));

describe("QBO native application API", () => {
  beforeEach(() => vi.clearAllMocks());

  it("uses the governed ledger, review queue, and explicit application command", async () => {
    vi.mocked(apiClient.get).mockResolvedValue({ data: { items: [] } });
    vi.mocked(apiClient.post).mockResolvedValue({ data: { processed: 0 } });
    await getQboApplicationLedger();
    await getQboReviewQueue();
    const authority = {
      source_manifest_sha256: "a".repeat(64),
      bounded_snapshot_sha256: "1".repeat(64),
      admission_plan_sha256: "b".repeat(64),
      admission_plan_digest: "c".repeat(64),
      family_plan_digest: "6".repeat(64),
      accountant_register_sha256: "d".repeat(64),
      accountant_register_digest: "e".repeat(64),
      reconciliation_register_sha256: "7".repeat(64),
      archive_controls_sha256: "8".repeat(64),
      population_authority_version: "all-county-qbo-population/v1",
      population_authority_digest: "9".repeat(64),
      population_authority_sha256: "0".repeat(64),
      package_receipt_sha256: "f".repeat(64),
    };
    await applyQboSafeMajority(authority);
    await decideQboReview("review-1", { action: "DEFER_EXTERNAL", reason: "Await bank evidence" });
    expect(apiClient.get).toHaveBeenNthCalledWith(1, "/api/v1/accounting/source-evidence/qbo/native-application");
    expect(apiClient.get).toHaveBeenNthCalledWith(2, "/api/v1/accounting/source-evidence/qbo/native-application/review-queue");
    expect(apiClient.post).toHaveBeenCalledWith("/api/v1/accounting/source-evidence/qbo/native-application", authority);
    expect(apiClient.post).toHaveBeenCalledWith(
      "/api/v1/accounting/source-evidence/qbo/native-application/review-queue/review-1/decisions",
      { action: "DEFER_EXTERNAL", reason: "Await bank evidence" },
    );
  });
});
