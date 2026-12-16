import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import { exportAccountingAudit, getAccountingAudit } from "./accountingAudit";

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
      { params: { start_at: start, end_at: end, limit: 100 } },
    );
    expect(apiClient.get).toHaveBeenNthCalledWith(
      2,
      "/api/v1/accounting/audit/export",
      { params: { start_at: start, end_at: end, limit: 1000 } },
    );
  });
});
