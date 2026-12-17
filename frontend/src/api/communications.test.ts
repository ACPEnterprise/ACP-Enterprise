import { expect, it, vi } from "vitest";
import { apiClient } from "./client";
import { listCustomerCommunicationHistory } from "./communications";

vi.mock("./client", () => ({ apiClient: { get: vi.fn() } }));

it("passes the original microsecond cursor and customer through to older delivery history", async () => {
  const next = { created_at: "2026-12-01T23:59:59.123456Z", id: "last" };
  const get = vi.mocked(apiClient.get)
    .mockResolvedValueOnce({ data: { items: [], next_cursor: next, withheld_count: 1 } })
    .mockResolvedValueOnce({ data: { items: [], next_cursor: null } });
  const first = await listCustomerCommunicationHistory("customer");
  expect(first.withheld_count).toBe(1);
  const last = await listCustomerCommunicationHistory("customer", first.next_cursor);
  expect(last.next_cursor).toBeNull();
  expect(get.mock.calls).toEqual([
    ["/api/v1/communications/history", { params: { customer_id: "customer", limit: 50 } }],
    ["/api/v1/communications/history", { params: {
      customer_id: "customer", limit: 50, before_created_at: next.created_at, before_id: next.id,
    } }],
  ]);
});
