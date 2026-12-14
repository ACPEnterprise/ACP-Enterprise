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

export async function submitLiaFeedback(input: {
  request_id: string;
  rating: LiaFeedbackRating;
  reason_code?: string;
}): Promise<LiaFeedbackReceipt> {
  return (
    await apiClient.post<LiaFeedbackReceipt>("/api/v1/lia/feedback", input)
  ).data;
}
