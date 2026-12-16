import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiClient } from "./client";
import { applyQboSafeMajority, decideQboReview, getQboApplicationLedger, getQboReviewQueue } from "./qboNativeApplication";

vi.mock("./client", () => ({ apiClient: { get: vi.fn(), post: vi.fn() } }));

describe("QBO native application API", () => {
  beforeEach(() => vi.clearAllMocks());

  it("uses the governed ledger, review queue, and explicit application command", async () => {
    const authority = {
      expected_source_manifest_sha256: "a".repeat(64), expected_bounded_snapshot_sha256: "b".repeat(64),
      admission_plan_sha256: "c".repeat(64), admission_plan_digest: "d".repeat(64),
      family_plan_digest: "e".repeat(64), accountant_register_sha256: "f".repeat(64),
      accountant_register_digest: "1".repeat(64), reconciliation_register_sha256: "2".repeat(64),
      archive_controls_sha256: "3".repeat(64), package_receipt_sha256: "4".repeat(64),
    };
    vi.mocked(apiClient.get).mockResolvedValue({ data: { items: [] } });
    vi.mocked(apiClient.post).mockResolvedValue({ data: { processed: 0 } });
    await getQboApplicationLedger();
    await getQboReviewQueue();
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
