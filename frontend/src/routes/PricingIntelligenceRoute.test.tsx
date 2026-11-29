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
import { getEconomicsWorkspace } from "../api/businessEconomics";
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
vi.mock("../api/businessEconomics", () => ({ getEconomicsWorkspace: vi.fn() }));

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
    vi.mocked(getEconomicsWorkspace).mockResolvedValue({
      period: { start: "2025-11-29", end: "2026-11-29" },
      prior_period: { start: "2024-11-29", end: "2025-11-28" },
      quality_state: "complete",
      currency: "USD",
      source_result_count: 10,
      excluded_job_count: 0,
      job_count: 10,
      complete_job_count: 10,
      unclassified_job_count: 0,
      totals: {
        revenue: 10000000,
        labor: 3000000,
        materials: 2000000,
        equipment: 0,
        truck: 0,
        overhead: null,
        gross_profit: 5000000,
        net_profit: null,
      },
      jobs: [],
      service_categories: [],
      customers: [],
      branches: [],
      fully_allocated_available: false,
      explanation: "Direct contribution evidence is complete.",
      comparison: { state: "unavailable" },
      readiness: {
        evidence: "ready",
        allocation_policy: "unconfigured",
        attribution: "ready",
        allocation_authority: {
          state: "unconfigured",
          pool_policy: "unconfigured",
          basis_policy: "unconfigured",
          source_evidence: "insufficient_source",
          supported_basis_types: [],
          owner_decision: null,
          callback_economics: "external_gate",
        },
        policy_gaps: [],
      },
      beacon_conditions: [],
      owner_question_acceptance: {
        version: "1",
        matrix_digest: "a".repeat(64),
        mutation_authority: "none",
        questions: [],
      },
    });
  });

  it("centers the authenticated workflow on the two owner questions", async () => {
    render(<PricingIntelligenceRoute />, { wrapper: MemoryRouter });
    expect(await screen.findByRole("heading", { name: "Owner-directed pricing" })).toBeInTheDocument();
    expect(screen.getByLabelText("Desired annual owner salary")).toBeInTheDocument();
    expect(screen.getByLabelText("Desired net operating profit margin")).toBeInTheDocument();
    expect(screen.getByText(/HCP prices are not inputs/i)).toBeInTheDocument();
    expect(screen.getByText(/No defensible industry benchmark has been approved/i)).toBeInTheDocument();
    expect(screen.getByText("$100,000.00")).toBeInTheDocument();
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

  it("presents three evidence-bounded management strategies", async () => {
    vi.mocked(getPricingRuns).mockResolvedValue([
      {
        id: "00000000-0000-4000-8000-000000000004",
        objective_id: objective.id,
        service_item_id: "00000000-0000-4000-8000-000000000005",
        input_snapshot: {},
        result_snapshot: {
          service_name: "Water heater replacement",
          service_price_band: {
            management_strategies: [
              { key: "market_competitive", name: "Market competitive", price: null, achieved_service_margin: null, status: "missing_market_evidence", consequence: "No governed comparable price is available; TwelveHats will not invent a market anchor." },
              { key: "balanced_profitability", name: "Balanced profitability", price: "599.60", achieved_service_margin: "0.052", status: "modeled_management_scenario", consequence: "Recovers costs without the complete target." },
              { key: "target_profitability", name: "Target profitability", price: "632.18", achieved_service_margin: "0.10", status: "modeled_management_scenario", consequence: "Meets the deterministic target." },
            ],
          },
          publication_authority: "none_draft_only",
        },
        input_digest: "e".repeat(64),
        result_digest: "f".repeat(64),
        status: "draft_only",
        created_at: "2026-11-29T12:00:00Z",
      },
    ]);
    render(<PricingIntelligenceRoute />, { wrapper: MemoryRouter });
    expect(await screen.findByText("Market competitive")).toBeInTheDocument();
    expect(screen.getByText("Balanced profitability")).toBeInTheDocument();
    expect(screen.getByText("Target profitability")).toBeInTheDocument();
    expect(screen.getByText(/will not invent a market anchor/i)).toBeInTheDocument();
  });

  it("identifies catalog services that cannot be repriced without evidence", async () => {
    vi.mocked(getPriceBook).mockResolvedValue({
      categories: [],
      tax_classifications: [],
      service_items: [{
        id: "00000000-0000-4000-8000-000000000010",
        company_id: "00000000-0000-4000-8000-000000000011",
        branch_id: null,
        category_id: "00000000-0000-4000-8000-000000000012",
        code: "HCP-NAME-002",
        name: "Sewer redrain",
        customer_description: "Catalog name foundation.",
        internal_description: null,
        item_type: "service",
        pricing_method: "flat_rate",
        unit_of_measure: "each",
        image_reference: null,
        status: "draft",
        current_version_id: null,
        version: 1,
      }],
      versions: [],
      option_groups: [],
      options: [],
      total_service_items: 1,
      limit: 500,
      offset: 0,
      costs_visible: true,
    });
    render(<PricingIntelligenceRoute />, { wrapper: MemoryRouter });
    expect(await screen.findByText("Sewer redrain")).toBeInTheDocument();
    expect(screen.getByText(/No zero substitution/i)).toBeInTheDocument();
    expect(screen.getByText(/1 require evidence review/i)).toBeInTheDocument();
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
