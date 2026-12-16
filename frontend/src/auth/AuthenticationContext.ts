import { createContext } from "react";

import type { AuthenticatedUser, AuthenticationStatus, LoginCredentials } from "./types";
import type { AccessibleCompany } from "./companyTypes";

export interface AuthenticationContextValue {
  status: AuthenticationStatus;
  user: AuthenticatedUser | null;
  sessionId?: string | null;
  activeCompany: AccessibleCompany | null;
  permissionCodes?: readonly string[];
  signIn: (credentials: LoginCredentials) => Promise<void>;
  signOut: () => Promise<void>;
  signOutAll: () => Promise<void>;
  /** Selects an already-authorized company for the current browser session. */
  switchCompany?: (companyId: string) => Promise<void>;
  refreshAuthorization: () => Promise<void>;
  requireReauthentication: () => void;
}

export const AuthenticationContext = createContext<AuthenticationContextValue | null>(null);
