import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import {
  approveSourcePosting,
  approveSourcePostingRule,
  createSourcePostingRule,
  finalizeSourcePosting,
  getSourcePostingJournal,
  getSourcePostingReceipt,
  prepareSourcePosting,
} from "./accountingSourcePosting";

vi.mock("./client", () => ({ apiClient: { get: vi.fn(), post: vi.fn() } }));

describe("governed source posting API", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(apiClient.post).mockResolvedValue({ data: { id: "result" } });
    vi.mocked(apiClient.get).mockResolvedValue({ data: { id: "receipt" } });
  });

  it("preserves the exact rule authority request and separate approval", async () => {
    const draft = {
      rule_version: "ap-bill-v1",
      source_type: "bill" as const,
      event_type: "accounts_payable.bill_approved" as const,
      currency: "USD",
      effective_start: "2026-12-01",
      effective_end: null,
      decision_evidence_digest: "a".repeat(64),
      legs: [
        { component: "expense", account_id: "expense", posting_side: "debit" as const, description: "Bill expense" },
        { component: "payable", account_id: "payable", posting_side: "credit" as const, description: "AP control" },
      ],
    };
    await createSourcePostingRule(draft);
    await approveSourcePostingRule("rule-1");
    expect(apiClient.post).toHaveBeenNthCalledWith(1, "/api/v1/accounting/source-posting-rules", draft);
    expect(apiClient.post).toHaveBeenNthCalledWith(2, "/api/v1/accounting/source-posting-rules/rule-1/approve");
  });

  it("uses exact source identities through prepare, approval, and receipt finalization", async () => {
    const source = { source_type: "payment_refund" as const, source_id: "refund-1", source_event_id: "event-1" };
    const lookup = { ...source, period_id: "period-1" };
    await getSourcePostingJournal(lookup);
    expect(apiClient.get).toHaveBeenCalledWith("/api/v1/accounting/source-postings/journal", { params: lookup });
    expect(apiClient.post).not.toHaveBeenCalled();
    await prepareSourcePosting({ ...source, period_id: "period-1" });
    await approveSourcePosting({ ...source, journal_id: "journal-1", expected_version: 2, reason: "Exact refund evidence reviewed." });
    await finalizeSourcePosting({ ...source, journal_id: "journal-1" });
    await getSourcePostingReceipt(source);
    expect(apiClient.post).toHaveBeenNthCalledWith(1, "/api/v1/accounting/source-postings/prepare", { ...source, period_id: "period-1" });
    expect(apiClient.post).toHaveBeenNthCalledWith(2, "/api/v1/accounting/source-postings/approve", { ...source, journal_id: "journal-1", expected_version: 2, reason: "Exact refund evidence reviewed." });
    expect(apiClient.post).toHaveBeenNthCalledWith(3, "/api/v1/accounting/source-postings/finalize", { ...source, journal_id: "journal-1" });
    expect(apiClient.get).toHaveBeenCalledWith("/api/v1/accounting/source-postings/receipt", { params: source });
  });
});
