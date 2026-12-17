import axios, { type InternalAxiosRequestConfig } from "axios";

const apiBaseUrl = import.meta.env.VITE_API_BASE_URL?.trim() || "/";

export const apiClient = axios.create({
  baseURL: apiBaseUrl,
  timeout: 10_000,
  headers: {
    "Content-Type": "application/json",
  },
});

interface RetriableRequestConfig extends InternalAxiosRequestConfig {
  authenticationRetry?: boolean;
  authenticationScope?: string;
}

interface AuthenticationHandlers {
  getAccessToken: () => string | null;
  getSessionId?: () => string | null;
  getActiveCompanyId: () => string | null;
  getActiveBranchId?: () => string | null;
  refresh: () => Promise<string | null>;
  clear: () => void;
}

let authenticationHandlers: AuthenticationHandlers | null = null;

function currentScope() {
  return JSON.stringify([
    authenticationHandlers?.getSessionId?.(),
    authenticationHandlers?.getActiveCompanyId(),
    authenticationHandlers?.getActiveBranchId?.(),
  ]);
}

function trustedApiRequest(config: InternalAxiosRequestConfig): boolean {
  const configuredBase = new URL(config.baseURL ?? apiBaseUrl, window.location.origin);
  const requestUrl = new URL(config.url ?? "", configuredBase);
  return requestUrl.origin === configuredBase.origin;
}

export function authenticatedRequestHeaders(): Headers {
  const headers = new Headers({ Accept: "text/event-stream" });
  const accessToken = authenticationHandlers?.getAccessToken();
  const companyId = authenticationHandlers?.getActiveCompanyId();
  if (accessToken) headers.set("Authorization", `Bearer ${accessToken}`);
  if (companyId) headers.set("X-Company-ID", companyId);
  const branchId = authenticationHandlers?.getActiveBranchId?.();
  if (branchId) headers.set("X-Branch-ID", branchId);
  return headers;
}

export function activeCompanyId(): string | null {
  return authenticationHandlers?.getActiveCompanyId() ?? null;
}

export async function refreshAuthentication(): Promise<boolean> {
  return Boolean(await authenticationHandlers?.refresh());
}

export function apiUrl(path: string): string {
  return new URL(path.replace(/^\//, ""), new URL(apiBaseUrl, window.location.origin)).toString();
}

export function configureAuthentication(handlers: AuthenticationHandlers | null): void {
  authenticationHandlers = handlers;
}

apiClient.interceptors.request.use((config) => {
  if (!trustedApiRequest(config)) return config;
  const request = config as RetriableRequestConfig;
  const scope = currentScope();
  if (request.authenticationRetry && request.authenticationScope !== scope) {
    throw new axios.CanceledError("Authorization changed before retry.");
  }
  request.authenticationScope = scope;
  const accessToken = authenticationHandlers?.getAccessToken();
  if (accessToken) config.headers.set("Authorization", `Bearer ${accessToken}`);
  const companyId = authenticationHandlers?.getActiveCompanyId();
  if (companyId) config.headers.set("X-Company-ID", companyId);
  const branchId = authenticationHandlers?.getActiveBranchId?.();
  if (branchId) config.headers.set("X-Branch-ID", branchId);
  return config;
});

apiClient.interceptors.response.use(
  (response) => response,
  async (error: unknown) => {
    if (!axios.isAxiosError(error) || error.response?.status !== 401 || !error.config) {
      return Promise.reject(error);
    }

    const request = error.config as RetriableRequestConfig;
    if (!trustedApiRequest(request)) return Promise.reject(error);
    const isAuthenticationRequest = request.url?.includes("/api/v1/auth/") ?? false;
    if (!authenticationHandlers || request.authenticationRetry || isAuthenticationRequest) {
      return Promise.reject(error);
    }

    if (request.authenticationScope !== currentScope()) return Promise.reject(error);
    request.authenticationRetry = true;
    const handlers = authenticationHandlers;
    const accessToken = await handlers.refresh();
    if (handlers !== authenticationHandlers || request.authenticationScope !== currentScope()) {
      return Promise.reject(error);
    }
    if (!accessToken) {
      authenticationHandlers.clear();
      return Promise.reject(error);
    }

    request.headers.set("Authorization", `Bearer ${accessToken}`);
    return apiClient.request(request);
  },
);
