import { apiClient } from "./client";
import type { NavigationPreferences, NavigationPreferencesInput } from "../types/navigation";

export async function getNavigationPreferences(): Promise<NavigationPreferences> {
  return (await apiClient.get<NavigationPreferences>("/api/v1/navigation/preferences")).data;
}

export async function saveNavigationPreferences(
  input: NavigationPreferencesInput,
): Promise<NavigationPreferences> {
  return (await apiClient.put<NavigationPreferences>("/api/v1/navigation/preferences", input)).data;
}

export async function restoreDefaultNavigation(): Promise<void> {
  await apiClient.delete("/api/v1/navigation/preferences");
}
