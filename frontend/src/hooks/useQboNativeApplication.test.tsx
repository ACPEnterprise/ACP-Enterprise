import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as api from "../api/qboNativeApplication";
import {
  useQboApplicationLedger,
  useQboReviewQueue,
} from "./useQboNativeApplication";

const auth = {
  user: { id: "user-1" },
  activeCompany: { id: "company-1" },
};

vi.mock("../auth", () => ({ useAuth: () => auth }));
vi.mock("../api/qboNativeApplication", async (original) => ({
  ...(await original<typeof import("../api/qboNativeApplication")>()),
  getQboApplicationLedger: vi.fn(),
  getQboReviewQueue: vi.fn(),
}));

const wrapperFor = (client: QueryClient) =>
  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
  };

describe("QBO native application query isolation", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    auth.user = { id: "user-1" };
    auth.activeCompany = { id: "company-1" };
    vi.mocked(api.getQboApplicationLedger).mockResolvedValue({} as never);
    vi.mocked(api.getQboReviewQueue).mockResolvedValue([]);
  });

  it("scopes ledger and review cache entries to user and Company", async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const wrapper = wrapperFor(client);
    renderHook(() => useQboApplicationLedger(), { wrapper });
    renderHook(() => useQboReviewQueue(), { wrapper });
    await waitFor(() =>
      expect(api.getQboApplicationLedger).toHaveBeenCalledOnce(),
    );
    await waitFor(() => expect(api.getQboReviewQueue).toHaveBeenCalledOnce());
    expect(
      client.getQueryState([
        "qbo-native-application",
        "user-1",
        "company-1",
        "ledger",
      ]),
    ).toBeDefined();
    expect(
      client.getQueryState([
        "qbo-native-application",
        "user-1",
        "company-1",
        "review-queue",
      ]),
    ).toBeDefined();
  });

  it("does not fetch after logout or without an active Company", () => {
    auth.user = null as never;
    auth.activeCompany = null as never;
    const client = new QueryClient();
    const wrapper = wrapperFor(client);
    const ledger = renderHook(() => useQboApplicationLedger(), { wrapper });
    const review = renderHook(() => useQboReviewQueue(), { wrapper });
    expect(ledger.result.current.fetchStatus).toBe("idle");
    expect(review.result.current.fetchStatus).toBe("idle");
    expect(api.getQboApplicationLedger).not.toHaveBeenCalled();
    expect(api.getQboReviewQueue).not.toHaveBeenCalled();
  });
});
