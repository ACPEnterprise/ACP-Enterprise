import { act, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { refreshAuthentication } from "../api/client";
import * as authenticationApi from "../api/auth";
import * as authorizationApi from "../api/authorization";
import { AuthProvider } from "./AuthProvider";
import { useAuth } from "./useAuth";
import type { AuthenticationResult } from "./types";

vi.mock("../api/auth", () => ({
  login: vi.fn(),
  refreshSession: vi.fn(),
  logout: vi.fn(),
  logoutAll: vi.fn(),
}));
vi.mock("../api/authorization", () => ({ listAccessibleCompanies: vi.fn(), getEffectiveAuthorization: vi.fn() }));

const company = {
  id: "company-1",
  code: "ACP",
  name: "ACP Company",
  membership_id: "membership-1",
  default_branch_id: null,
  has_all_branch_access: true,
  branches: [],
};
const company2 = { ...company, id: "company-2", code: "SECOND", name: "Second Company", membership_id: "membership-2" };

const result: AuthenticationResult = {
  token_type: "bearer",
  user: {
    id: "user-1",
    normalized_email: "admin@example.com",
    first_name: "Preview",
    last_name: "Administrator",
    display_name: "Preview Administrator",
    email_verified_at: null,
  },
  session_id: "session-1",
  access_token: "access-token",
  refresh_token: "rotated-refresh-token",
  access_token_expires_at: "2026-07-20T21:00:00Z",
  refresh_token_expires_at: "2026-07-27T20:00:00Z",
  session_absolute_expires_at: "2026-07-21T20:00:00Z",
  session_idle_expires_at: "2026-07-20T22:00:00Z",
};

function Harness() {
  const { signIn, signOut, switchCompany, refreshAuthorization, status, user, permissionCodes } = useAuth();
  return (
    <div>
      <span>{status}</span>
      <span>{user?.display_name}</span>
      <span>{permissionCodes?.join(",")}</span>
      <button type="button" onClick={() => void signIn({ email: "admin@example.com", password: "password" })}>Sign in</button>
      <button type="button" onClick={() => void signOut()}>Sign out</button>
      <button type="button" onClick={() => void switchCompany?.("company-2")}>Switch company</button>
      <button type="button" onClick={() => void refreshAuthorization()}>Refresh authorization</button>
    </div>
  );
}

function renderAuth() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return {
    queryClient,
    ...render(<QueryClientProvider client={queryClient}><AuthProvider><Harness /></AuthProvider></QueryClientProvider>),
  };
}

describe("AuthProvider", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    vi.mocked(authenticationApi.login).mockReset();
    vi.mocked(authenticationApi.refreshSession).mockReset();
    vi.mocked(authenticationApi.logout).mockReset();
    vi.mocked(authorizationApi.listAccessibleCompanies).mockReset();
    vi.mocked(authorizationApi.listAccessibleCompanies).mockResolvedValue([company]);
    vi.mocked(authorizationApi.getEffectiveAuthorization).mockResolvedValue({ permission_codes: [] });
  });

  it("restores a session by rotating the session-scoped refresh token", async () => {
    window.sessionStorage.setItem("acp.auth.refresh-token", "stored-refresh-token");
    vi.mocked(authenticationApi.refreshSession).mockResolvedValue(result);
    renderAuth();
    expect(await screen.findByText("Preview Administrator")).toBeInTheDocument();
    expect(authenticationApi.refreshSession).toHaveBeenCalledWith("stored-refresh-token");
    expect(window.sessionStorage.getItem("acp.auth.refresh-token")).toBe("rotated-refresh-token");
  });

  it("signs in and keeps credentials out of browser storage", async () => {
    vi.mocked(authenticationApi.login).mockResolvedValue(result);
    renderAuth();
    await screen.findByText("unauthenticated");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Preview Administrator")).toBeInTheDocument();
    expect(authenticationApi.login).toHaveBeenCalledWith({ email: "admin@example.com", password: "password" });
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.getItem("acp.auth.refresh-token")).toBe("rotated-refresh-token");
  });

  it("clears tenant-scoped queries on sign-out", async () => {
    vi.mocked(authenticationApi.login).mockResolvedValue(result);
    const { queryClient } = renderAuth();
    await screen.findByText("unauthenticated");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await screen.findByText("Preview Administrator");
    queryClient.setQueryData(["hcp-source-history", "session-1", "company-1"], { marker: "company-1" });
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await screen.findByText("unauthenticated");
    expect(queryClient.getQueryCache().findAll()).toHaveLength(0);
  });

  it("clears tenant-scoped queries on direct company switch", async () => {
    vi.mocked(authenticationApi.login).mockResolvedValue(result);
    vi.mocked(authorizationApi.listAccessibleCompanies).mockResolvedValue([company, company2]);
    const { queryClient } = renderAuth();
    await screen.findByText("unauthenticated");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await screen.findByText("Preview Administrator");
    queryClient.setQueryData(["hcp-source-history", "session-1", "company-1"], { marker: "company-1" });
    await userEvent.click(screen.getByRole("button", { name: "Switch company" }));
    await waitFor(() => expect(window.sessionStorage.getItem("acp.auth.active-company")).toBe("company-2"));
    expect(queryClient.getQueryCache().findAll()).toHaveLength(0);
  });

  it("does not restore a signed-out session when a customer request refresh finishes late", async () => {
    const user = userEvent.setup();
    window.sessionStorage.setItem("acp.auth.refresh-token", "stored-refresh-token");
    let finish!: (value: AuthenticationResult) => void;
    vi.mocked(authenticationApi.refreshSession).mockResolvedValueOnce(result)
      .mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    vi.mocked(authenticationApi.logout).mockResolvedValue();
    renderAuth();
    await screen.findByText("Preview Administrator");
    const pending = refreshAuthentication();
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    await screen.findByText("unauthenticated");
    await act(async () => {
      finish(result);
      expect(await pending).toBe(false);
    });
    expect(window.sessionStorage.getItem("acp.auth.refresh-token")).toBeNull();
    expect(screen.queryByText("Preview Administrator")).toBeNull();
  });

  it("clears authentication after logout", async () => {
    const user = userEvent.setup();
    window.sessionStorage.setItem("acp.auth.refresh-token", "stored-refresh-token");
    vi.mocked(authenticationApi.refreshSession).mockResolvedValue(result);
    vi.mocked(authenticationApi.logout).mockResolvedValue();
    renderAuth();
    await screen.findByText("Preview Administrator");
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(screen.getByText("unauthenticated")).toBeInTheDocument());
    expect(window.sessionStorage.getItem("acp.auth.refresh-token")).toBeNull();
  });

  it("fails closed when restoration cannot rotate the token", async () => {
    window.sessionStorage.setItem("acp.auth.refresh-token", "expired-refresh-token");
    vi.mocked(authenticationApi.refreshSession).mockRejectedValue(new Error("expired"));
    renderAuth();
    expect(await screen.findByText("unauthenticated")).toBeInTheDocument();
    expect(window.sessionStorage.getItem("acp.auth.refresh-token")).toBeNull();
  });

  it("refreshes changed authorization in place without clearing the session", async () => {
    window.sessionStorage.setItem("acp.auth.refresh-token", "stored-refresh-token");
    vi.mocked(authenticationApi.refreshSession).mockResolvedValue(result);
    vi.mocked(authorizationApi.getEffectiveAuthorization)
      .mockResolvedValueOnce({ permission_codes: ["COMPANY_ROLE_READ"] })
      .mockResolvedValueOnce({
        permission_codes: ["COMPANY_ROLE_READ", "PLATFORM_FACTORY_CONTROL_READ"],
      });
    renderAuth();
    expect(await screen.findByText("COMPANY_ROLE_READ")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Refresh authorization" }));
    expect(
      await screen.findByText("COMPANY_ROLE_READ,PLATFORM_FACTORY_CONTROL_READ"),
    ).toBeInTheDocument();
    expect(screen.getByText("authenticated")).toBeInTheDocument();
    expect(authenticationApi.refreshSession).toHaveBeenCalledTimes(2);
  });
});
