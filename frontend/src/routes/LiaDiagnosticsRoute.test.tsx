import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LiaDiagnosticsRoute } from "./LiaDiagnosticsRoute";

const state = vi.hoisted(() => ({ allowed: false, readinessEnabled: true, foundationEnabled: true, briefingEnabled: true }));

vi.mock("../auth", () => ({
  useHasPermission: () => state.allowed,
}));

vi.mock("../hooks/useLia", () => ({
  useLiaReadiness: (enabled = true) => {
    state.readinessEnabled = enabled;
    return { isPending: false, data: undefined };
  },
  useLiaFoundationReadiness: (enabled = true) => {
    state.foundationEnabled = enabled;
    return { isPending: false, data: undefined };
  },
  useOwnerBriefing: (enabled = true) => {
    state.briefingEnabled = enabled;
    return { isPending: false, data: undefined };
  },
}));

describe("LIA diagnostics separation", () => {
  beforeEach(() => {
    state.allowed = false;
    state.readinessEnabled = true;
    state.foundationEnabled = true;
    state.briefingEnabled = true;
  });

  it("does not enable diagnostic queries without LIA read permission", () => {
    render(<MemoryRouter><LiaDiagnosticsRoute /></MemoryRouter>);
    expect(screen.getByText("Access restricted")).toBeVisible();
    expect(state.readinessEnabled).toBe(false);
    expect(state.foundationEnabled).toBe(false);
    expect(state.briefingEnabled).toBe(false);
  });

  it("renders diagnostics only for an authorized LIA reader", () => {
    state.allowed = true;
    render(<MemoryRouter><LiaDiagnosticsRoute /></MemoryRouter>);
    expect(screen.getByRole("heading", { name: "LIA diagnostics" })).toBeVisible();
    expect(state.readinessEnabled).toBe(true);
    expect(state.foundationEnabled).toBe(true);
    expect(state.briefingEnabled).toBe(true);
  });
});
