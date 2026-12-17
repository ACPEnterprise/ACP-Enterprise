export interface EstimateLine {
  id: string;
  title: string;
  description: string | null;
  snapshot_id: string;
  snapshot_digest: string;
  quantity: string;
  unit_price: string;
  line_total: string;
  currency: string;
  option_group_id: string | null;
  option_id: string | null;
  discount_allocation: string;
  discounted_basis: string;
  tax_amount: string;
  taxable: boolean;
}

export interface EstimateRevision {
  id: string;
  revision_number: number;
  proposal_title: string;
  customer_message: string | null;
  terms: string | null;
  currency: string;
  subtotal_amount: string;
  discount_type: "fixed" | "percentage" | null;
  discount_value: string | null;
  discount_amount: string;
  taxable_basis: string;
  tax_amount: string;
  total_amount: string;
  expires_at: string | null;
  created_at: string;
  lines: EstimateLine[];
}

export interface Estimate {
  id: string;
  company_id: string;
  branch_id: string;
  customer_id: string;
  service_location_id: string | null;
  estimate_number: string;
  status: string;
  acceptance_status: string;
  version: number;
  current_revision: EstimateRevision;
  customer_decision?: {
    customer_name: string;
    customer_email: string | null;
    customer_comment: string | null;
    evidence_reference: string | null;
    signature_method?: "typed_name" | null;
    electronic_signature_consent?: boolean;
    signature_digest?: string | null;
    signed_at?: string | null;
    occurred_at: string;
  } | null;
  conversion?: EstimateConversion | null;
}

export interface EstimateProposalInput {
  branch_id: string;
  customer_id: string;
  service_location_id?: string;
  proposal_title: string;
  customer_message?: string;
  terms?: string;
  expires_at?: string;
  lines: Array<{ snapshot_id: string; title: string; description?: string }>;
  discount_type?: "fixed" | "percentage";
  discount_value?: string;
}

export interface EstimateTransitionInput {
  branch_id: string;
  expected_version: number;
  occurred_at: string;
}

export interface EstimateDecisionInput extends EstimateTransitionInput {
  customer_name: string;
  customer_email?: string;
  customer_comment?: string;
  rejection_reason?: string;
  evidence_reference?: string;
  signature_method?: "typed_name";
  electronic_signature_consent?: boolean;
}

export interface EstimateConversionInput {
  branch_id: string;
  expected_version: number;
  idempotency_key: string;
  target_job_id?: string;
  job_type_code?: string;
  customer_reported_problem?: string;
  internal_description?: string;
}

export interface EstimateConversion {
  id: string;
  estimate_id: string;
  estimate_revision_id: string;
  job_id: string;
  job_number: string;
  snapshot_lineage_digest: string;
  converted_at: string;
}

export interface EstimateSummary {
  id: string;
  branch_id: string;
  customer_id: string;
  service_location_id: string | null;
  estimate_number: string;
  status: string;
  acceptance_status: string;
  version: number;
  proposal_title: string;
  currency: string;
  total_amount: string;
  expires_at: string | null;
  updated_at: string;
}

export interface EstimateList {
  items: EstimateSummary[];
  total: number;
}
