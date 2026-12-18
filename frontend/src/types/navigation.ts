export interface NavigationPreferences {
  readonly user_id: string;
  readonly company_id: string;
  readonly item_order: readonly string[];
  readonly more_item_ids: readonly string[];
  readonly version: number;
  readonly updated_at: string | null;
}

export interface NavigationPreferencesInput {
  readonly item_order: readonly string[];
  readonly more_item_ids: readonly string[];
  readonly expected_version?: number;
}
