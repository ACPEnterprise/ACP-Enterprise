import { describe, expect, it } from "vitest";

import { navigationPreferenceKeys } from "./useNavigationPreferences";

describe("navigation preference cache identity", () => {
  it("separates preferences by authenticated user and company", () => {
    expect(navigationPreferenceKeys.current("user-a", "company-a")).not.toEqual(
      navigationPreferenceKeys.current("user-b", "company-a"),
    );
    expect(navigationPreferenceKeys.current("user-a", "company-a")).not.toEqual(
      navigationPreferenceKeys.current("user-a", "company-b"),
    );
  });
});
