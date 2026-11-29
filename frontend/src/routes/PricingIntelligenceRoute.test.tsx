import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  createPricingObjective,
  createPricingPreview,
  getPricingBenchmarks,
  getPricingObjectives,
  getPricingRuns,
} from "../api/pricingIntelligence";
import { getPriceBook } from "../api/priceBook";
import { PricingIntelligenceRoute } from "./PricingIntelligenceRoute";

vi.mock("../auth", () => ({ useHasPermission: () => true }));
vi.mock("../api/pricingIntelligence", () => ({
  approvePricingObjective: vi.fn(),
  createPricingObjective: vi.fn(),
  createPricingPreview: vi.fn(),
  getPricingBenchmarks: vi.fn(),
  getPricingObjectives: vi.fn(),
  getPricingRuns: vi.fn(),
}));
vi.mock("../api/priceBook", () => ({ getPriceBook: vi.fn() }));

const objective = {
  id: "00000000-0000-4000-8000-000000000001",
  revision: 1,
  desired_owner_salary: "100000.00",
  target_net_operating_margin: "0.100000",
  currency: "USD",
  advanced_assumptions: {},
  methodology_classification: "newly_designed",
  methodology_notes: "Deterministic owner objective.",
  status: "draft" as const,
  version: 1,
  supersedes_objective_id: null,
  approved_at: null,
  approval_reason: null,
  created_at: "2026-11-29T12:00:00Z",
};

describe("PricingIntelligenceRoute", () => {
  beforeEach(() => {
    vi.mocked(getPricingObjectives).mockResolvedValue([objective]);
    vi.mocked(getPricingRuns).mockResolvedValue([]);
    vi.mocked(getPricingBenchmarks).mockResolvedValue([]);
    vi.mocked(getPriceBook).mockResolvedValue({
      categories: [],
      tax_classifications: [],
      service_items: [],
      versions: [],
      option_groups: [],
      options: [],
      total_service_items: 0,
      limit: 500,
      offset: 0,
      costs_visible: true,
    });
    vi.mocked(createPricingObjective).mockResolvedValue(objective);
  });

  it("centers the authenticated workflow on the two owner questions", async () => {
    render(<PricingIntelligenceRoute />, { wrapper: MemoryRouter });
    expect(await screen.findByRole("heading", { name: "Owner-directed pricing" })).toBeInTheDocument();
    expect(screen.getByLabelText("Desired annual owner salary")).toBeInTheDocument();
    expect(screen.getByLabelText("Desired net operating profit margin")).toBeInTheDocument();
    expect(screen.getByText(/HCP prices are not inputs/i)).toBeInTheDocument();
    expect(screen.getByText(/No defensible industry benchmark has been approved/i)).toBeInTheDocument();
  });

  it("saves a versioned draft without publication authority", async () => {
    render(<PricingIntelligenceRoute />, { wrapper: MemoryRouter });
    await screen.findByRole("heading", { name: "Owner-directed pricing" });
    fireEvent.change(screen.getByLabelText("Desired annual owner salary"), {
      target: { value: "125000" },
    });
    fireEvent.change(screen.getByLabelText("Desired net operating profit margin"), {
      target: { value: "0.12" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save versioned draft" }));
    await waitFor(() => expect(createPricingObjective).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createPricingObjective).mock.calls[0][0]).toMatchObject({
      desired_owner_salary: "125000",
      target_net_operating_margin: "0.12",
    });
    expect(await screen.findByText(/No price was published/i)).toBeInTheDocument();
  });

  it("renders sealed deterministic results and unknown inputs", async () => {
    vi.mocked(getPricingRuns).mockResolvedValue([
      {
        id: "00000000-0000-4000-8000-000000000002",
        objective_id: objective.id,
        service_item_id: null,
        input_snapshot: {},
        result_snapshot: {
          financial: {
            required_annual_revenue: "788461.54",
            missing_inputs: ["annual_productive_hours"],
            warnings: [],
            management_alternatives: [],
          },
          publication_authority: "none_draft_only",
        },
        input_digest: "a".repeat(64),
        result_digest: "b".repeat(64),
        status: "incomplete",
        created_at: "2026-11-29T12:00:00Z",
      },
    ]);
    render(<PricingIntelligenceRoute />, { wrapper: MemoryRouter });
    expect(await screen.findByText("$788,461.54")).toBeInTheDocument();
    expect(screen.getByText(/Unknown: annual productive hours/i)).toBeInTheDocument();
    expect(screen.getByText(/Publication authority: none/i)).toBeInTheDocument();
  });

  it("submits only caller-supplied conversion scenarios", async () => {
    vi.mocked(createPricingPreview).mockResolvedValue({
      id: "00000000-0000-4000-8000-000000000003",
      objective_id: objective.id,
      service_item_id: null,
      input_snapshot: {},
      result_snapshot: {},
      input_digest: "c".repeat(64),
      result_digest: "d".repeat(64),
      status: "draft_only",
      created_at: "2026-11-29T12:00:00Z",
    });
    render(<PricingIntelligenceRoute />, { wrapper: MemoryRouter });
    await screen.findByRole("heading", { name: "Owner-directed pricing" });
    fireEvent.click(screen.getByText(/Price sensitivity scenarios/i));
    for (const [label, value] of [
      ["Baseline price", "1000"],
      ["Proposed price", "1100"],
      ["Variable cost per job", "300"],
      ["Baseline acceptance rate", "0.60"],
      ["Qualified estimate volume", "100"],
      ["Expected acceptance rate", "0.55"],
      ["Conversion evidence reference", "verified estimate cohort 2026-Q3"],
    ]) {
      fireEvent.change(screen.getByLabelText(label), { target: { value } });
    }
    fireEvent.click(screen.getByRole("button", { name: "Calculate draft recommendation" }));
    await waitFor(() => expect(createPricingPreview).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createPricingPreview).mock.calls[0][0].sensitivity?.scenarios).toEqual([
      { name: "expected", qualified_estimate_volume: "100", acceptance_rate: "0.55" },
    ]);
  });
});
