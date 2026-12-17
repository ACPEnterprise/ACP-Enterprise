import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import {
  exportAccountingAudit,
  exportAccountingAuditHistory,
  getAccountingAudit,
} from "./accountingAudit";

vi.mock("./client", () => ({ apiClient: { get: vi.fn() } }));

describe("accounting audit API", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(apiClient.get).mockResolvedValue({ data: { entries: [] } });
  });

  it("uses bounded exact UTC filters for page and export", async () => {
    const start = "2026-12-01T00:00:00.000Z";
    const end = "2026-12-16T23:59:59.999Z";
    await getAccountingAudit(start, end);
    await exportAccountingAudit(start, end);
    expect(apiClient.get).toHaveBeenNthCalledWith(
      1,
      "/api/v1/accounting/audit",
      {
        params: {
          start_at: start,
          end_at: end,
          before_at: undefined,
          before_id: undefined,
          limit: 100,
        },
      },
    );
    expect(apiClient.get).toHaveBeenNthCalledWith(
      2,
      "/api/v1/accounting/audit/export",
      { params: { start_at: start, end_at: end, limit: 1000 } },
    );
  });

  it("forwards the exact compound cursor for older audit pages", async () => {
    await getAccountingAudit("2026-01-01T00:00:00.000Z", "2026-02-01T00:00:00.000Z", {
      beforeAt: "2026-01-15T12:00:00.000Z",
      beforeId: "audit-100",
    });
    expect(apiClient.get).toHaveBeenCalledWith(
      "/api/v1/accounting/audit",
      expect.objectContaining({
        params: expect.objectContaining({
          before_at: "2026-01-15T12:00:00.000Z",
          before_id: "audit-100",
        }),
      }),
    );
  });

  it("exports every page in sealed bounded chunks without silently truncating", async () => {
    const firstEntries = Array.from({ length: 100 }, (_, index) => ({
      id: `audit-${index}`,
    }));
    vi.mocked(apiClient.get)
      .mockResolvedValueOnce({
        data: {
          entries: firstEntries,
          evidence_digest: "a".repeat(64),
          next_before_at: "2026-01-15T12:00:00.000Z",
          next_before_id: "audit-99",
        },
      })
      .mockResolvedValueOnce({
        data: {
          entries: [{ id: "audit-100" }],
          evidence_digest: "b".repeat(64),
          next_before_at: null,
          next_before_id: null,
        },
      });

    const manifest = await exportAccountingAuditHistory(
      "2026-01-01T00:00:00.000Z",
      "2026-02-01T00:00:00.000Z",
      "company-1",
    );

    expect(manifest.complete).toBe(true);
    expect(manifest.row_count).toBe(101);
    expect(manifest.chunk_count).toBe(1);
    expect(manifest.chunks[0]?.page_evidence_digests).toEqual([
      "a".repeat(64),
      "b".repeat(64),
    ]);
    expect(manifest.evidence_digest).toMatch(/^[0-9a-f]{64}$/);
    expect(apiClient.get).toHaveBeenNthCalledWith(
      2,
      "/api/v1/accounting/audit",
      expect.objectContaining({
        params: expect.objectContaining({
          before_at: "2026-01-15T12:00:00.000Z",
          before_id: "audit-99",
        }),
      }),
    );
  });

  it("fails closed on a cursor that does not bind a complete page", async () => {
    vi.mocked(apiClient.get).mockResolvedValue({
      data: {
        entries: [],
        evidence_digest: "c".repeat(64),
        next_before_at: "2026-01-15T12:00:00.000Z",
        next_before_id: "audit-loop",
      },
    });
    await expect(
      exportAccountingAuditHistory(
        "2026-01-01T00:00:00.000Z",
        "2026-02-01T00:00:00.000Z",
        "company-1",
      ),
    ).rejects.toThrow(/does not bind a full page/i);
  });

  it("partitions periods longer than the server window without omitting history", async () => {
    vi.mocked(apiClient.get)
      .mockResolvedValueOnce({
        data: {
          entries: [{ id: "audit-window-1" }],
          evidence_digest: "d".repeat(64),
          next_before_at: null,
          next_before_id: null,
        },
      })
      .mockResolvedValueOnce({
        data: {
          entries: [{ id: "audit-window-2" }],
          evidence_digest: "e".repeat(64),
          next_before_at: null,
          next_before_id: null,
        },
      });

    const manifest = await exportAccountingAuditHistory(
      "2025-01-01T00:00:00.000Z",
      "2026-01-03T00:00:00.000Z",
      "company-1",
    );

    expect(manifest.row_count).toBe(2);
    expect(manifest.chunk_count).toBe(2);
    expect(apiClient.get).toHaveBeenCalledTimes(2);
    const firstParams = vi.mocked(apiClient.get).mock.calls[0]?.[1]?.params as
      | Record<string, string>
      | undefined;
    const secondParams = vi.mocked(apiClient.get).mock.calls[1]?.[1]?.params as
      | Record<string, string>
      | undefined;
    const firstEnd = firstParams?.end_at;
    const secondStart = secondParams?.start_at;
    expect(firstEnd).toBe(secondStart);
  });
});
