import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as banking from "../api/banking";
import type { BankSummary, ProviderConnection } from "../types/banking";
import { BankProviderPanel } from "./BankProviderPanel";

vi.mock("../auth", () => ({ useHasPermission: () => true }));
vi.mock("../api/banking", () => ({
  bindBankProviderAccounts: vi.fn(),
  completeBankRecovery: vi.fn(),
  createBankLinkToken: vi.fn(),
  createBankRecoveryLinkToken: vi.fn(),
  exchangeBankPublicToken: vi.fn(),
  getBankProviderConnections: vi.fn(),
  getBankProviderCoverage: vi.fn(),
  revokeBankProviderConnection: vi.fn(),
  synchronizeBankProvider: vi.fn(),
}));

const connection: ProviderConnection = {
  id: "connection-1",
  provider: "plaid",
  institution_name: "JPMorgan Chase",
  state: "pending_account_binding",
  selected_accounts: [
    { provider_account_id: "provider-1", name: "Operating", mask: "1111", kind: "checking", currency: "USD" },
    { provider_account_id: "provider-2", name: "Payroll", mask: "2222", kind: "checking", currency: "USD" },
  ],
  consent_expires_at: null,
  last_sync_at: null,
  last_error_code: null,
};

const accounts = ["canonical-1", "canonical-2"].map((id, index) => ({ account: { id, institution_name: "Chase", account_name: index ? "Payroll" : "Operating", account_type: "checking", masked_identity: index ? "2222" : "1111", currency: "USD", status: "active", source_system: "chase_statement", source_version: "1", source_digest: "a".repeat(64), source_as_of: "2026-11-01T00:00:00Z", opening_balance: null, opening_balance_date: null } } as BankSummary));

function renderPanel() {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><BankProviderPanel accounts={accounts} /></QueryClientProvider>);
}

describe("BankProviderPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    sessionStorage.clear();
    vi.mocked(banking.getBankProviderConnections).mockResolvedValue([]);
  });

  it("runs hosted Link and exchanges only the one-time public token", async () => {
    vi.mocked(banking.createBankLinkToken).mockResolvedValue({ link_token: "link-token" });
    vi.mocked(banking.exchangeBankPublicToken).mockResolvedValue(connection);
    window.Plaid = { create: (options) => ({ open: () => options.onSuccess("public-token"), exit: vi.fn(), destroy: vi.fn() }) };
    renderPanel();
    fireEvent.click(await screen.findByRole("button", { name: "Connect two Chase checking accounts" }));
    await waitFor(() => expect(vi.mocked(banking.exchangeBankPublicToken).mock.calls[0]?.[0]).toBe("public-token"));
    expect(sessionStorage.getItem("twelvehats.plaid.link_token")).toBeNull();
  });

  it("requires two distinct canonical mappings before binding", async () => {
    vi.mocked(banking.getBankProviderConnections).mockResolvedValue([connection]);
    vi.mocked(banking.bindBankProviderAccounts).mockResolvedValue({ ...connection, state: "active" });
    renderPanel();
    const confirm = await screen.findByRole("button", { name: "Confirm both account mappings" });
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Map Operating 1111"), { target: { value: "canonical-1" } });
    fireEvent.change(screen.getByLabelText("Map Payroll 2222"), { target: { value: "canonical-2" } });
    expect(confirm).toBeEnabled();
    fireEvent.click(confirm);
    await waitFor(() => expect(banking.bindBankProviderAccounts).toHaveBeenCalledWith("connection-1", [
      { provider_account_id: "provider-1", bank_account_id: "canonical-1" },
      { provider_account_id: "provider-2", bank_account_id: "canonical-2" },
    ]));
  });
});
