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
