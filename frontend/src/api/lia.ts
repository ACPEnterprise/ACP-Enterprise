import { apiClient } from "./client";
import type {
  LiaFoundationReadiness,
  LiaReadiness,
  LiaResponse,
  LiaContextMetric,
  LiaContextRecord,
  LiaTemporalContext,
} from "../types/lia";

export type LiaFeedbackRating =
  | "HELPFUL"
  | "NOT_HELPFUL"
  | "INCOMPLETE"
  | "STALE"
  | "CONFUSING"
  | "HUMAN_REVIEW";

export interface LiaFeedbackReceipt {
  feedback_id: string;
  state: string;
}

export async function getLiaReadiness(): Promise<LiaReadiness> {
  return (await apiClient.get<LiaReadiness>("/api/v1/lia/readiness")).data;
}

export async function getLiaFoundationReadiness(): Promise<LiaFoundationReadiness> {
  return (
    await apiClient.get<LiaFoundationReadiness>(
      "/api/v1/lia/foundation-readiness",
    )
  ).data;
}

export async function getOwnerBriefing(): Promise<LiaResponse> {
  return (await apiClient.get<LiaResponse>("/api/v1/lia/briefing")).data;
}

export async function askLia(input: {
  question: string;
  conversation_id?: string;
  context?: {
    domain?: string;
    entity_id?: string;
    authorization_version?: number;
    evidence_digest?: string;
    as_of?: string;
    topic_domains?: string[];
    temporal?: LiaTemporalContext | null;
    records?: LiaContextRecord[];
    metrics?: LiaContextMetric[];
  };
}): Promise<LiaResponse> {
  return (await apiClient.post<LiaResponse>("/api/v1/lia/ask", input)).data;
}

export async function askEstimateLia(input: {
  branch_id: string;
  job_description: string;
  conversation_id?: string;
}): Promise<{
  conversation_id: string;
  interpretation: string;
  lines: Array<{
    proposal_line_id: string;
    title: string;
    customer_description: string;
    quantity: string;
    unit: string;
    material_cost_total: string | null;
    estimated_labor_hours: string | null;
    missing_inputs: string[];
    pricing_status: "READY" | "PENDING_PRICING";
    matched_price_book_item_id: string | null;
    recommended_selling_price: string | null;
    material_selling_price: string | null;
    labor_recovery: string | null;
    pricing_policy_reference: string | null;
    pricing_explanation: string | null;
    material_markup_percent: string | null;
    material_markup_method: "fixed_percentage" | "tiered_cost";
    material_markup_tiers: Array<{ cost_from: string; cost_to: string | null; multiplier: string }>;
    material_key: string | null;
    material_category: string | null;
    material_specific_markup_percent: string | null;
    material_category_markup_percent: string | null;
    minimum_material_selling_price: string | null;
    labor_recovery_rate: string | null;
    minimum_service_charge: string | null;
    rounding_method: string | null;
  }>;
  questions: string[];
  matched_price_book_items: Array<{ id: string; name: string; description: string }>;
  provider: string;
  limitations: string[];
  pricing_policy: Record<string, unknown> | null;
  pricing_policy_status: "active" | "missing" | "incomplete";
  pricing_policy_message: string | null;
}> {
  return (await apiClient.post("/api/v1/lia/estimate", input)).data;
}

export async function submitLiaFeedback(input: {
  request_id: string;
  rating: LiaFeedbackRating;
  reason_code?: string;
}): Promise<LiaFeedbackReceipt> {
  return (
    await apiClient.post<LiaFeedbackReceipt>("/api/v1/lia/feedback", input)
  ).data;
}
