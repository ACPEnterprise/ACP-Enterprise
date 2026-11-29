import { apiClient } from "./client";

const path = "/api/v1/pricing-intelligence";

export interface AdvancedAssumptions {
  annual_operating_overhead?: string;
  owner_salary_burden_rate?: string;
  direct_cost_ratio?: string;
  payment_processing_ratio?: string;
  annual_productive_hours?: string;
  historical_revenue_per_productive_hour?: string;
  non_operating_cash_requirement?: string;
  overhead_excludes_owner_compensation?: boolean;
  annual_direct_labor_per_technician?: string;
  annual_truck_cost_per_technician?: string;
  annual_shared_overhead_excluding_owner_compensation?: string;
  technician_count?: string;
  annual_billable_hours_per_technician?: string;
  historical_pricing_gross_margin?: string;
  minimum_job_charge?: string;
  rounding_increment?: string;
  material_markup_tiers?: Array<{ minimum_cost: string; multiplier: string }>;
  evidence?: Record<string, string>;
}

export interface PricingObjective {
  id: string;
  revision: number;
  desired_owner_salary: string;
  target_net_operating_margin: string;
  currency: string;
  advanced_assumptions: AdvancedAssumptions;
  methodology_classification: string;
  methodology_notes: string;
  status: "draft" | "approved" | "superseded";
  version: number;
  supersedes_objective_id: string | null;
  approved_at: string | null;
  approval_reason: string | null;
  created_at: string;
}

export interface PricingRun {
  id: string;
  objective_id: string;
  service_item_id: string | null;
  input_snapshot: Record<string, unknown>;
  result_snapshot: {
    financial?: Record<string, unknown>;
    historical_workbook_break_even?: Record<string, unknown>;
    service_name?: string | null;
    service_price_band?: Record<string, unknown> | null;
    historical_workbook_candidate?: Record<string, unknown> | null;
    sensitivity?: Record<string, unknown> | null;
    benchmark_comparisons?: Array<Record<string, unknown>>;
    methodology_classification?: string;
    publication_authority?: string;
  };
  input_digest: string;
  result_digest: string;
  status: "draft_only" | "incomplete";
  created_at: string;
}

export interface PricingBenchmark {
  id: string;
  metric_key: string;
  value: string;
  unit: string;
  source_title: string;
  publisher: string;
  source_uri: string | null;
  source_digest: string;
  published_on: string;
  retrieved_on: string;
  definition: string;
  methodology: string;
  applicability: Record<string, string>;
  status: "draft" | "approved" | "retired";
  created_at: string;
}

export async function getPricingObjectives(): Promise<PricingObjective[]> {
  return (await apiClient.get<PricingObjective[]>(`${path}/objectives`)).data;
}

export async function createPricingObjective(payload: {
  desired_owner_salary: string;
  target_net_operating_margin: string;
  currency: string;
  advanced_assumptions: AdvancedAssumptions;
  methodology_classification: "reconstructed" | "newly_designed";
  methodology_notes: string;
}): Promise<PricingObjective> {
  return (await apiClient.post<PricingObjective>(`${path}/objectives`, payload)).data;
}

export async function approvePricingObjective(
  objective: PricingObjective,
  reason: string,
): Promise<PricingObjective> {
  return (
    await apiClient.post<PricingObjective>(
      `${path}/objectives/${objective.id}/approve`,
      { expected_version: objective.version, reason },
    )
  ).data;
}

export async function getPricingRuns(): Promise<PricingRun[]> {
  return (await apiClient.get<PricingRun[]>(`${path}/previews`)).data;
}

export async function createPricingPreview(payload: {
  objective_id: string;
  service_item_id?: string;
  market_supported_upper_price?: string;
  market_evidence_reference?: string;
  sensitivity?: {
    baseline_price: string;
    proposed_price: string;
    variable_cost_per_job: string;
    baseline_acceptance_rate: string;
    evidence_reference: string;
    scenarios: Array<{
      name: string;
      qualified_estimate_volume: string;
      acceptance_rate: string;
    }>;
  };
}): Promise<PricingRun> {
  return (await apiClient.post<PricingRun>(`${path}/previews`, payload)).data;
}

export async function getPricingBenchmarks(): Promise<PricingBenchmark[]> {
  return (await apiClient.get<PricingBenchmark[]>(`${path}/benchmarks`)).data;
}

export async function createPricingBenchmark(
  payload: Omit<PricingBenchmark, "id" | "status" | "created_at" | "applicability"> & {
    trade: string;
    geography: string;
    company_size: string;
    business_segment: string;
    service_mix: string;
  },
): Promise<PricingBenchmark> {
  return (await apiClient.post<PricingBenchmark>(`${path}/benchmarks`, payload)).data;
}
