import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";

import * as authenticationApi from "../api/auth";
import { getEffectiveAuthorization, listAccessibleCompanies } from "../api/authorization";
import { configureAuthentication } from "../api/client";
import { AuthenticationContext } from "./AuthenticationContext";
import {
  clearActiveCompanyId,
  clearRefreshToken,
  readActiveCompanyId,
  readRefreshToken,
  writeActiveCompanyId,
  writeRefreshToken,
} from "./sessionStorage";
import type { AccessibleCompany } from "./companyTypes";
import type { AuthenticatedUser, AuthenticationResult, AuthenticationStatus, LoginCredentials } from "./types";

export interface AuthProviderProps {
  children: ReactNode;
}

export function AuthProvider({ children }: AuthProviderProps) {
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<AuthenticationStatus>("restoring");
  const [user, setUser] = useState<AuthenticatedUser | null>(null);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [activeCompany, setActiveCompany] = useState<AccessibleCompany | null>(null);
  const [permissionCodes, setPermissionCodes] = useState<readonly string[]>([]);
  const sessionIdRef = useRef<string | null>(null);
  const accessTokenRef = useRef<string | null>(null);
  const activeCompanyRef = useRef<AccessibleCompany | null>(null);
  const refreshPromiseRef = useRef<Promise<string | null> | null>(null);

  const clearAuthentication = useCallback(() => {
    queryClient.clear();
    refreshPromiseRef.current = null;
    sessionIdRef.current = null;
    accessTokenRef.current = null;
    clearRefreshToken();
    clearActiveCompanyId();
    activeCompanyRef.current = null;
    setActiveCompany(null);
    setPermissionCodes([]);
    setUser(null);
    setSessionId(null);
    setStatus("unauthenticated");
  }, [queryClient]);

  const applyAuthentication = useCallback((result: AuthenticationResult) => {
    accessTokenRef.current = result.access_token;
    writeRefreshToken(result.refresh_token);
    setUser(result.user);
    if (sessionIdRef.current !== result.session_id) refreshPromiseRef.current = null;
    sessionIdRef.current = result.session_id;
    setSessionId(result.session_id);
    return result.access_token;
  }, []);

  const resolveCompanyAccess = useCallback(async (preferredCompanyId?: string) => {
    const companies = await listAccessibleCompanies();
    const savedCompanyId = readActiveCompanyId();
    const company = preferredCompanyId
      ? companies.find((item) => item.id === preferredCompanyId) ?? null
      : companies.find((item) => item.id === savedCompanyId) ?? companies[0] ?? null;
    if (!company) {
      if (preferredCompanyId) throw new Error("The requested company is not available to this account.");
      clearAuthentication();
      throw new Error("No active company access is available.");
    }
    const previousCompany = activeCompanyRef.current;
    if (previousCompany?.id !== company.id) queryClient.clear();
    activeCompanyRef.current = company;
    try {
      const authorization = await getEffectiveAuthorization();
      setActiveCompany(company);
      writeActiveCompanyId(company.id);
      setPermissionCodes(authorization.permission_codes);
      setStatus("authenticated");
    } catch (error) {
      activeCompanyRef.current = previousCompany;
      if (previousCompany) {
        setActiveCompany(previousCompany);
        writeActiveCompanyId(previousCompany.id);
      }
      throw error;
    }
  }, [clearAuthentication, queryClient]);

  const refresh = useCallback((): Promise<string | null> => {
    if (refreshPromiseRef.current) return refreshPromiseRef.current;
    const refreshToken = readRefreshToken();
    if (!refreshToken) return Promise.resolve(null);

    const request = authenticationApi
      .refreshSession(refreshToken)
      .then(result => readRefreshToken() === refreshToken ? applyAuthentication(result) : null)
      .catch(() => {
        if (readRefreshToken() === refreshToken) clearAuthentication();
        return null;
      })
      .finally(() => {
        if (refreshPromiseRef.current === request) refreshPromiseRef.current = null;
      });
    refreshPromiseRef.current = request;
    return request;
  }, [applyAuthentication, clearAuthentication]);

  useEffect(() => {
    configureAuthentication({
      getSessionId: () => sessionIdRef.current,
      getAccessToken: () => accessTokenRef.current,
      getActiveCompanyId: () => activeCompanyRef.current?.id ?? null,
      getActiveBranchId: () => {
        const company = activeCompanyRef.current;
        return company?.default_branch_id ?? company?.branches[0]?.id ?? null;
      },
      refresh,
      clear: clearAuthentication,
    });
    void refresh()
      .then((accessToken) => (accessToken ? resolveCompanyAccess() : undefined))
      .finally(() => {
        setStatus((current) => (current === "restoring" ? "unauthenticated" : current));
      });
    return () => configureAuthentication(null);
  }, [clearAuthentication, refresh, resolveCompanyAccess]);

  const signIn = useCallback(
    async (credentials: LoginCredentials) => {
      applyAuthentication(await authenticationApi.login(credentials));
      await resolveCompanyAccess();
    },
    [applyAuthentication, resolveCompanyAccess],
  );

  const signOut = useCallback(async () => {
    try {
      if (accessTokenRef.current) await authenticationApi.logout();
    } finally {
      clearAuthentication();
    }
  }, [clearAuthentication]);

  const signOutAll = useCallback(async () => {
    try {
      if (accessTokenRef.current) await authenticationApi.logoutAll();
    } finally {
      clearAuthentication();
    }
  }, [clearAuthentication]);

  const refreshAuthorization = useCallback(async () => {
    const accessToken = await refresh();
    if (!accessToken) throw new Error("The authenticated session could not be refreshed.");
    await resolveCompanyAccess();
  }, [refresh, resolveCompanyAccess]);

  const switchCompany = useCallback(async (companyId: string) => {
    await resolveCompanyAccess(companyId);
  }, [resolveCompanyAccess]);

  const value = useMemo(
    () => ({ status, user, sessionId, activeCompany, permissionCodes, signIn, signOut, signOutAll, switchCompany, refreshAuthorization, requireReauthentication: clearAuthentication }),
    [activeCompany, clearAuthentication, permissionCodes, refreshAuthorization, sessionId, signIn, signOut, signOutAll, status, switchCompany, user],
  );
  return <AuthenticationContext.Provider value={value}>{children}</AuthenticationContext.Provider>;
}
