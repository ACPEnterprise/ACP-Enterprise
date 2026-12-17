import { apiClient } from "./client";

export interface CommunicationHistoryItem {
  id: string;
  communication_type: string;
  channel: "email" | "sms" | "protected_link" | "print" | "in_app";
  customer_id: string;
  contact_id: string;
  recipient_display: string;
  state:
    | "prepared"
    | "pending"
    | "claimed"
    | "retry_scheduled"
    | "accepted"
    | "delivered"
    | "deferred"
    | "bounced"
    | "rejected"
    | "failed"
    | "uncertain"
    | "canceled"
    | "suppressed";
  retry_count: number;
  terminal_failure: boolean;
  scheduled_at: string;
  sent_at: string | null;
  failed_at: string | null;
  error_code: string | null;
  error_category: string | null;
  created_at: string;
  authority?: "native_delivery" | "source_backed_history";
  source_provider?: string | null;
  source_id?: string | null;
  evidence_digest?: string | null;
  evidence_state?: "available" | "unavailable" | "conflicting";
}

export interface OperationalMessageCatalogItem {
  message_class: string;
  owner_domain: string;
  allowed_channels: string[];
  template_version: string;
  purpose: "account_security" | "transactional" | "operational" | "marketing_outreach" | "internal";
  policy_required: boolean;
}

export interface CommunicationsReadiness {
  email: string;
  sms: string;
  webhook: string;
  overall: "READY" | "DEGRADED";
  synthetic_only: boolean;
  catalog_fingerprint: string;
}

export interface CommunicationOperationsSummary {
  pending: number;
  accepted_pending_delivery: number;
  delivered: number;
  needs_attention: number;
  suppressed: number;
  oldest_pending_at: string | null;
}

export async function getCommunicationOperationsSummary(): Promise<CommunicationOperationsSummary> {
  const response = await apiClient.get<CommunicationOperationsSummary>(
    "/api/v1/communications/summary",
  );
  return response.data;
}

export async function getCommunicationsReadiness(): Promise<CommunicationsReadiness> {
  const response = await apiClient.get<CommunicationsReadiness>(
    "/api/v1/communications/readiness",
  );
  return response.data;
}

export async function listOperationalMessageCatalog(): Promise<
  OperationalMessageCatalogItem[]
> {
  const response = await apiClient.get<OperationalMessageCatalogItem[]>(
    "/api/v1/communications/catalog",
  );
  return response.data;
}

export type CommunicationCursor = { created_at: string; id: string };
export interface CommunicationPage {
  items: CommunicationHistoryItem[];
  next_cursor?: CommunicationCursor | null;
  withheld_count?: number;
}

export async function listCustomerCommunicationHistory(
  customerId: string,
  cursor: CommunicationCursor | null = null,
): Promise<CommunicationPage> {
  const response = await apiClient.get<CommunicationPage>(
    "/api/v1/communications/history",
    { params: {
      customer_id: customerId, limit: 50,
      ...(cursor && { before_created_at: cursor.created_at, before_id: cursor.id }),
    } },
  );
  return response.data;
}
