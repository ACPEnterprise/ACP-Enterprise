import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  getNavigationPreferences,
  restoreDefaultNavigation,
  saveNavigationPreferences,
} from "../api/navigationPreferences";
import type { NavigationPreferencesInput } from "../types/navigation";

export const navigationPreferenceKeys = {
  all: ["navigation-preferences"] as const,
  current: (userId?: string, companyId?: string) => [
    "navigation-preferences",
    userId ?? "anonymous",
    companyId ?? "unselected",
  ] as const,
};

export function useNavigationPreferences(userId?: string, companyId?: string, enabled = true) {
  return useQuery({
    queryKey: navigationPreferenceKeys.current(userId, companyId),
    queryFn: getNavigationPreferences,
    enabled: enabled && Boolean(userId && companyId),
    retry: false,
  });
}

export function useNavigationPreferenceMutations(userId?: string, companyId?: string) {
  const client = useQueryClient();
  return {
    save: useMutation({
      mutationFn: (input: NavigationPreferencesInput) => saveNavigationPreferences(input),
      onSuccess: async (value) => {
        client.setQueryData(navigationPreferenceKeys.current(userId, companyId), value);
      },
    }),
    restore: useMutation({
      mutationFn: restoreDefaultNavigation,
      onSuccess: async () => {
        await client.invalidateQueries({ queryKey: navigationPreferenceKeys.current(userId, companyId) });
      },
    }),
  };
}
