import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { expect, it, vi } from "vitest";

import { apiClient } from "../api/client";
import {
  useHcpCustomerSourceHistory,
  useHcpCustomerSourceHistoryBySource,
  useHcpHistoricalCustomerSearch,
} from "./useHcpSourceHistory";

const scope = { id: "company", default_branch_id: "branch-1" };
vi.mock("../auth", () => ({
  useAuth: () => ({ sessionId: "session", activeCompany: scope, permissionCodes: ["COMPANY_CUSTOMER_READ"] }),
}));
vi.mock("../api/client", () => ({ apiClient: { get: vi.fn() } }));

it("aborts obsolete reads on selection, scope change and unmount", () => {
  const client = new QueryClient();
  const get = vi.mocked(apiClient.get);
  get.mockImplementation(() => new Promise(() => {}));
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const view = renderHook((id: string) => {
    useHcpHistoricalCustomerSearch("Pine", 20);
    useHcpCustomerSourceHistory(id);
    useHcpCustomerSourceHistoryBySource("hcp-" + id);
  }, { initialProps: "one", wrapper });
  const calls = get.mock.calls;
  expect(calls.map(([url]) => url)).toEqual([
    "/api/v1/migration/source-history/customers",
    "/api/v1/migration/source-history/customers/one",
    "/api/v1/migration/source-history/customers/by-source/hcp-one",
  ]);
  expect(calls.slice(1).map(([, config]) => config?.params)).toEqual([{ defer_files: true }, { defer_files: true }]);
  const aborted = () => calls.map(([, config]) => config?.signal?.aborted);
  expect(aborted()).toEqual([false, false, false]);
  view.rerender("two");
  expect(aborted()).toEqual([false, true, true, false, false]);
  scope.default_branch_id = "branch-2";
  view.rerender("two");
  expect(aborted()).toEqual([true, true, true, true, true, false, false, false]);
  view.unmount();
  expect(aborted().every(Boolean)).toBe(true);
  client.clear();
});

it("accepts only exact native history and explicit customer-scoped unlinked responses", async () => {
  const { getHcpCustomerSourceHistory } = await import("../api/hcpSourceHistory");
  const get = vi.mocked(apiClient.get);
  const unlinked = {
    contract: "hcp-customer-history-unlinked/v1", native_customer_id: "one", mutation_authority: "none",
  };
  const linked = {
    ...unlinked, contract: "hcp-customer-source-history/v3", source_customer_id: "matched",
    source_manifest_sha256: "a".repeat(64),
  };
  get.mockResolvedValueOnce({ data: unlinked });
  await expect(getHcpCustomerSourceHistory("one")).resolves.toBeNull();
  get.mockResolvedValueOnce({ data: linked });
  await expect(getHcpCustomerSourceHistory("one")).resolves.toEqual(linked);
  for (const data of [
    { ...linked, native_customer_id: "two" }, { ...unlinked, native_customer_id: "two" },
    { ...linked, source_manifest_sha256: "" }, { ...linked, source_customer_id: "" },
  ]) {
    get.mockResolvedValueOnce({ data });
    await expect(getHcpCustomerSourceHistory("one")).rejects.toThrow(/Customer history/);
  }
  get.mockRejectedValueOnce(new Error("conflict"));
  await expect(getHcpCustomerSourceHistory("one")).rejects.toThrow("conflict");
});

it("scopes imported search by site, cancels old results and rejects ignored criteria", async () => {
  const client = new QueryClient();
  const get = vi.mocked(apiClient.get);
  get.mockClear();
  get.mockImplementation(() => new Promise(() => {}));
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const view = renderHook((site: string) => useHcpHistoricalCustomerSearch("Alex", 20, site),
    { initialProps: "Pine", wrapper });
  expect(get.mock.calls[0][1]?.params).toEqual({ query: "Alex", location_query: "Pine", limit: 20, offset: 20 });
  view.rerender("Elm");
  expect(get.mock.calls[0][1]?.signal?.aborted).toBe(true);
  expect(get.mock.calls[1][1]?.params).toMatchObject({ location_query: "Elm" });
  view.rerender("E");
  expect(get).toHaveBeenCalledTimes(2);
  view.unmount();
  client.clear();

  const { searchHcpHistoricalCustomers } = await import("../api/hcpSourceHistory");
  const result = { query: "Alex", offset: 20, location_query: "Elm", items: [] };
  for (const data of [{ ...result, location_query: undefined }, { ...result, offset: 0 }, { ...result, query: "Other" }]) {
    get.mockResolvedValueOnce({ data });
    await expect(searchHcpHistoricalCustomers("Alex", 20, undefined, "Elm")).rejects.toThrow(/different search/);
  }
  get.mockResolvedValueOnce({ data: result });
  await expect(searchHcpHistoricalCustomers("Alex", 20, undefined, "Elm")).resolves.toEqual(result);
});
