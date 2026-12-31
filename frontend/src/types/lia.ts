export type LiaClassification =
  | "KNOWN"
  | "DERIVED"
  | "INCOMPLETE"
  | "STALE"
  | "CONFLICTING"
  | "UNAVAILABLE"
  | "UNAUTHORIZED"
  | "POLICY_REQUIRED"
  | "EXTERNAL_GATE";

export interface LiaEvidence {
  domain: string;
  label: string;
  authority: string;
  observed_at: string;
  freshness: string;
  entity_id: string | null;
  evidence_digest: string;
  count: number | null;
  state: string | null;
}

export interface LiaTemporalContext {
  start_date: string;
  end_date: string;
  as_of: string;
  timezone: string;
  period_label: string;
  comparison_start?: string | null;
  comparison_end?: string | null;
  comparison_label?: string | null;
  prior_start?: string | null;
  prior_end?: string | null;
  prior_label?: string | null;
}

export interface LiaContextRecord {
  entity_type: string;
  entity_id: string;
  label?: string;
}

export interface LiaContextMetric {
  name: string;
  value: string;
  unit?: string;
}

export interface LiaResponse {
  request_id: string;
  conversation_id: string;
  classification: LiaClassification;
  authority:
    | "ACP_AUTHORITATIVE"
    | "SOURCE_BACKED"
    | "PARTIAL"
    | "INSUFFICIENT_EVIDENCE";
  answer: string;
  response_mode: "BRIEF" | "NORMAL" | "DETAILED" | "EVIDENCE";
  evidence: LiaEvidence[];
  limitations: string[];
  navigation: {
    label: string;
    internal_path: string;
    required_permission?: string | null;
    available?: boolean;
    unavailable_reason?: string | null;
    entity_type?: string | null;
    entity_id?: string | null;
    action_category?: string;
    source_identity?: string | null;
  }[];
  proposals: { proposal_id: string; action: string; state: string }[];
  completeness: string;
  freshness: string;
  provider: string;
  provider_version: string;
  policy_version: string;
  evidence_digest: string;
  authorization_version: number;
  company_id: string;
  branch_ids: string[];
  subject_domain: string | null;
  subject_id: string | null;
  source_systems: string[];
  missing_evidence: string[];
  safe_next_action: string | null;
  as_of: string;
  generated_at: string;
  temporal?: LiaTemporalContext | null;
  estimate_draft?: {
    state: string;
    reason?: string | null;
    currency?: string | null;
    branch_id?: string | null;
    customer_id?: string | null;
    service_item_id?: string | null;
    price_version_id?: string | null;
    proposal_title?: string | null;
    lines: Array<{
      title: string;
      description?: string | null;
      quantity: string;
      unit_price: string;
      components?: Array<{ type: string; label: string; quantity: string }>;
    }>;
    policy: Record<string, unknown>;
  } | null;
}

export interface LiaReadiness {
  state: string;
  provider_state: string;
  policy_state: string;
  deterministic_capabilities: string[];
  generative_capabilities: string[];
  policy_version: string;
  retention_state: string;
}

export interface LiaFoundationReadiness {
  foundation_version: string;
  release_profile: string;
  provider_state:
    | "NOT_CONFIGURED"
    | "AVAILABLE"
    | "TEMPORARILY_UNAVAILABLE"
    | "RATE_LIMITED"
    | "TIMEOUT"
    | "UNCERTAIN"
    | "FAILED";
  provider_configured: boolean;
  autonomous_mutation: boolean;
  production_mutation: boolean;
  source_states: Record<string, "READY" | "PARTIAL" | "BLOCKED">;
  tool_count: number;
  executable_tool_count: number;
  permission_propagation: string;
  conversation_retention: string;
  evaluation_status: string;
  blockers: string[];
}
