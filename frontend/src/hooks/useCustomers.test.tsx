import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import * as customerApi from "../api/customers";
import {
  useCustomerCleanMajorityAdmission,
  useCustomerMutations,
  useCustomerConsents,
  useCustomerPopulationRefresh,
} from "./useCustomers";

vi.mock("../api/customers", async (original) => ({
  ...await original<typeof import("../api/customers")>(),
  restoreCustomer: vi.fn(),
  addCustomerContact: vi.fn(),
  addCustomerProperty: vi.fn(),
  addCustomerNote: vi.fn().mockResolvedValue({ id: "note-1" }),
  admitCustomerCleanMajority: vi.fn(),
  listCustomerConsents: vi.fn(),
  recordCustomerConsent: vi.fn().mockResolvedValue({ id: "consent-1" }),
  refreshCustomerPopulation: vi.fn(),
}));
vi.mock("../auth", () => ({
  useAuth: () => ({
    activeCompany: {
      id: "company-1",
      default_branch_id: "branch-1",
      branches: [{ id: "branch-1" }],
    },
  }),
}));

describe("useCustomerMutations activity consistency", () => {
  it("confirms the restored customer before a directory refresh can remove its archived row", async () => {
    const client = new QueryClient();
    let finish!: () => void;
    const refresh = new Promise<void>(resolve => { finish = resolve; });
    const invalidate = vi.spyOn(client, "invalidateQueries").mockReturnValueOnce(refresh);
    const version = "2026-01-03T12:00:00Z";
    const confirmed = vi.fn();
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const { result } = renderHook(() => useCustomerMutations("customer"), { wrapper });
    act(() => result.current.restore.mutate(version, { onSuccess: confirmed }));
    await waitFor(() => expect(confirmed).toHaveBeenCalledOnce());
    expect(customerApi.restoreCustomer).toHaveBeenCalledWith("customer", "company-1", version);
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["customers"] });
    finish();
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: ["customer", "customer"] }));
  });

  it("admits the deterministic HCP majority and refreshes native rosters", async () => {
    const admit = vi.mocked(customerApi.admitCustomerCleanMajority);
    admit.mockResolvedValue({
      classification: "CUSTOMER_CLEAN_MAJORITY_ADMITTED",
      source_system: "housecall_pro",
      selected: 2,
      processed: 2,
      admitted: 1,
      replayed: 0,
      quarantined: 1,
      rejected: 0,
      provider_unavailable: 0,
      quarantine_records: [{ source_customer_id: "provider-2", reason_code: "deterministic_admission_review_required", reason: "Review required." }],
      remaining_unexplained: 0,
      before_evidence_digest: "a".repeat(64),
      after_evidence_digest: "b".repeat(64),
      customer_admission_performed: true,
    });
    const client = new QueryClient({
      defaultOptions: { mutations: { retry: false }, queries: { retry: false } },
    });
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useCustomerCleanMajorityAdmission(), {
      wrapper,
    });

    act(() => result.current.mutate());
    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    expect(admit).toHaveBeenCalledWith("branch-1");
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["customers"] });
    expect(invalidate).toHaveBeenCalledWith({
      queryKey: ["administration", "migration-readiness"],
    });
  });

  it("reuses one command identity when the operator retries an uncertain refresh", async () => {
    const refresh = vi.mocked(customerApi.refreshCustomerPopulation);
    refresh
      .mockRejectedValueOnce(new Error("response lost"))
      .mockResolvedValueOnce({
        classification: "CUSTOMER_POPULATION_RECONCILED",
        run_id: "run-1",
        receipt_id: "receipt-1",
        replay: "replayed",
        source_system: "housecall_pro",
        counts: { total: 1, bound: 0, held: 0, ambiguous: 0, unexplained: 1 },
        evidence_digest: "a".repeat(64),
        completed_at: "2026-09-17T22:00:00Z",
        customer_admission_performed: false,
      });
    const client = new QueryClient({
      defaultOptions: { mutations: { retry: false }, queries: { retry: false } },
    });
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useCustomerPopulationRefresh(), { wrapper });

    act(() => result.current.mutate());
    await waitFor(() => expect(result.current.isError).toBe(true));
    act(() => result.current.mutate());
    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    expect(refresh).toHaveBeenCalledTimes(2);
    expect(refresh.mock.calls[0]?.[0]).toMatch(/^customer-population-refresh-.+/);
    expect(refresh.mock.calls[1]?.[0]).toBe(refresh.mock.calls[0]?.[0]);
    expect(refresh).toHaveBeenNthCalledWith(1, expect.any(String), "branch-1");
    expect(refresh).toHaveBeenNthCalledWith(2, expect.any(String), "branch-1");
    expect(invalidate).not.toHaveBeenCalled();
  });

  it("invalidates detail, roster, and paginated timeline after a Customer event", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const { result } = renderHook(() => useCustomerMutations("customer-1"), { wrapper });
    act(() => result.current.addNote.mutate("Synthetic note"));
    await waitFor(() => expect(customerApi.addCustomerNote).toHaveBeenCalledWith("customer-1", "Synthetic note", expect.any(String)));
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: ["customer-timeline", "customer-1"] }));
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["customers"] });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["customer", "customer-1"] });
  });

  it("keeps independent retry keys for a site and contact until each is saved", async () => {
    const client = new QueryClient();
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const contact = vi.mocked(customerApi.addCustomerContact).mockRejectedValueOnce(new Error("timeout"));
    const location = vi.mocked(customerApi.addCustomerProperty).mockRejectedValueOnce(new Error("timeout"));
    const { result } = renderHook(() => useCustomerMutations("customer-1"), { wrapper });
    const person = { first_name: "Sam", last_name: "Hill", phone: "5551234", email: null,
      relationship_or_role: null, is_preferred: true, can_approve_work: false };
    const site = { address_line_1: "10 Main", address_line_2: null, city: "Tampa", state: "FL",
      postal_code: "33602", property_type: "unknown" as const, gate_access_instructions: null,
      water_shutoff_location: null, sewer_septic: null, property_notes: null, is_primary: true };
    await act(async () => {
      await expect(result.current.addContact.mutateAsync(person)).rejects.toThrow("timeout");
      await expect(result.current.addProperty.mutateAsync(site)).rejects.toThrow("timeout");
      for (let attempt = 0; attempt < 2; attempt++) {
        await result.current.addContact.mutateAsync({ ...person });
        await result.current.addProperty.mutateAsync({ ...site });
      }
    });
    expect(contact.mock.calls[0][2]).not.toBe(location.mock.calls[0][2]);
    for (const calls of [contact.mock.calls, location.mock.calls]) {
      expect(calls[1][2]).toBe(calls[0][2]);
      expect(calls[2][2]).not.toBe(calls[0][2]);
    }
  });

  it("reuses an uncertain note ID only until a confirmed save", async () => {
    const client = new QueryClient();
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const add = vi.mocked(customerApi.addCustomerNote);
    add.mockClear().mockRejectedValueOnce(new Error("connection lost"));
    const { result } = renderHook(() => useCustomerMutations("customer-1"), { wrapper });
    await act(async () => {
      await expect(result.current.addNote.mutateAsync("  Site visit  ")).rejects.toThrow("connection lost");
      await result.current.addNote.mutateAsync("Site visit");
      await result.current.addNote.mutateAsync("Site visit");
    });
    expect(add.mock.calls[1]).toEqual(add.mock.calls[0]);
    expect(add.mock.calls[2][2]).not.toBe(add.mock.calls[1][2]);
  });

  it("finds a withdrawn preference beyond the newest page and pages without duplicates", async () => {
    const list = vi.mocked(customerApi.listCustomerConsents);
    const sms = Array.from({ length: 26 }, (_, index) => ({
      id: String(index), customer_id: "customer-1", channel: "sms" as const,
      decision: "granted" as const, recorded_at: "2026-01-02T00:00:00Z",
      source: "staff_confirmed", reason: null, recorded_by_user_id: null, branch_id: null,
    }));
    const email = { ...sms[0], id: "older", channel: "email" as const, decision: "withdrawn" as const,
      recorded_at: "2026-01-01T00:00:00Z" };
    list.mockResolvedValueOnce(sms).mockResolvedValueOnce([email]).mockResolvedValueOnce([sms[25], email]);
    const client = new QueryClient();
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const { result } = renderHook(() => useCustomerConsents("customer-1"), { wrapper });
    await waitFor(() => expect(result.current.hasNextPage).toBe(true));
    expect(result.current.data).toHaveLength(25);
    expect(result.current.latest?.find(row => row.channel === "email")).toEqual(email);
    expect(list).toHaveBeenCalledWith("customer-1", { channel: "email", limit: 1, offset: 0 }, expect.anything());
    await act(async () => { await result.current.fetchNextPage(); });
    await waitFor(() => expect(result.current.hasNextPage).toBe(false));
    expect(list).toHaveBeenLastCalledWith("customer-1", { limit: 26, offset: 25 }, expect.anything());
    expect(result.current.data).toEqual([...sms, email]);
  });

  it("refreshes consent state and Customer history after recording consent", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const { result } = renderHook(() => useCustomerMutations("customer-1"), { wrapper });
    const input = { channel: "email", decision: "granted", source: "office", reason: "Synthetic acceptance" } as const;
    act(() => result.current.recordConsent.mutate(input));
    await waitFor(() => expect(customerApi.recordCustomerConsent).toHaveBeenCalledWith("customer-1", input));
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: ["customer-timeline", "customer-1"] }));
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["customer-consents", "customer-1"] });
  });
});
