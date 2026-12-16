export type InvoiceStatus =
  | "draft"
  | "cancelled"
  | "issued"
  | "partially_paid"
  | "adjusted"
  | "paid"
  | "voided";

export interface Invoice {
  id: string;
  company_id: string;
  branch_id: string;
  customer_id: string;
  service_location_id: string;
  job_id: string | null;
  estimate_id?: string;
  estimate_revision_id?: string;
  parent_invoice_id: string | null;
  source_type: "estimate" | "direct";
  workflow_type:
    "residential_service" | "commercial_service" | "new_construction";
  billing_type: "standard" | "deposit" | "progress" | "final" | "change_order";
  payment_terms_code:
    "due_on_receipt" | "net_15" | "net_30" | "net_45" | "net_60" | "custom";
  contract_reference: string | null;
  billing_sequence: number | null;
  invoice_number: string;
  status: InvoiceStatus;
  accounting_status:
    "pending" | "posted" | "reversed" | "reconciliation_required";
  currency: string;
  issue_date: string;
  due_date: string;
  terms: string;
  subtotal_amount: string;
  discount_amount: string;
  taxable_basis?: string;
  tax_amount: string;
  total_amount: string;
  open_amount: string;
  calculation_digest: string;
  legacy_evidence_missing: boolean;
  version: number;
  issued_at?: string;
  created_at: string;
  updated_at: string;
}

export interface CreateInvoiceInput {
  branch_id: string;
  estimate_id: string;
  job_id: string;
  due_date: string;
  terms: string;
  idempotency_key: string;
}

export interface DirectInvoiceLineInput {
  line_type: "service" | "material" | "other";
  pricing_method: "flat_rate" | "custom";
  title: string;
  description: string;
  quantity: string;
  unit_price: string;
  taxable: boolean;
  tax_classification_id?: string;
}

export interface CreateDirectInvoiceInput {
  branch_id: string;
  customer_id: string;
  service_location_id: string;
  job_id?: string;
  parent_invoice_id?: string;
  workflow_type: Invoice["workflow_type"];
  billing_type: Invoice["billing_type"];
  payment_terms_code: Invoice["payment_terms_code"];
  contract_reference?: string;
  billing_sequence?: number;
  currency: string;
  due_date: string;
  terms: string;
  discount_type?: "fixed" | "percentage";
  discount_value?: string;
  lines: DirectInvoiceLineInput[];
  idempotency_key: string;
}

export interface InvoiceMutationInput {
  branch_id: string;
  expected_version: number;
  idempotency_key: string;
  occurred_at: string;
}

export type ManualPaymentMethod =
  "cash" | "check" | "ach_external" | "card_external" | "other_manual";

export interface ManualPaymentInput extends InvoiceMutationInput {
  amount: string;
  payment_method: ManualPaymentMethod;
  reference: string;
}

export interface ManualPayment {
  id: string;
  invoice_id: string;
  customer_id: string;
  payment_method: ManualPaymentMethod;
  reference_label: string;
  amount: string;
  currency: string;
  occurred_at: string;
  settlement_state: "not_asserted";
  accounting_state: "not_posted";
  evidence_digest: string;
  recorded_by_user_id: string;
  created_at: string;
}

export interface ManualPaymentResult {
  invoice: Invoice;
  payment: ManualPayment;
}

export type InvoiceWorkspaceState =
  "all" | "open" | "overdue" | "needs_attention" | InvoiceStatus;

export interface InvoiceWorkspaceItem {
  id: string;
  branch_id: string;
  customer_id: string;
  customer_number: string;
  customer_display_name: string;
  service_location_id: string;
  service_location_label: string;
  job_id: string | null;
  job_number: string;
  estimate_id?: string;
  invoice_number: string;
  status: InvoiceStatus;
  accounting_status: Invoice["accounting_status"];
  currency: string;
  issue_date: string;
  due_date: string;
  terms: string;
  total_amount: string;
  open_amount: string;
  age_days: number;
  aging_bucket: "paid" | "current" | "1_30" | "31_60" | "61_90" | "91_plus";
  attention_reasons: string[];
  last_ar_activity_type?: string;
  last_ar_activity_at?: string;
  legacy_evidence_missing: boolean;
  version: number;
}

export interface RevenueDocumentLine {
  position: number;
  line_type: "service" | "material" | "other";
  pricing_method: "flat_rate" | "custom";
  title: string;
  description: string;
  quantity: string;
  unit_price: string;
  line_total: string;
  tax_amount: string;
}

export interface RevenueDocument {
  document_type: "invoice";
  document_number: string;
  document_digest: string;
  generated_at: string;
  customer_name: string;
  service_location: string;
  status: string;
  currency: string;
  issue_date: string;
  due_date: string;
  terms: string;
  workflow_type: Invoice["workflow_type"];
  billing_type: Invoice["billing_type"];
  subtotal_amount: string;
  discount_amount: string;
  tax_amount: string;
  total_amount: string;
  open_amount: string;
  lines: RevenueDocumentLine[];
  evidence_notice: string;
}

export interface PaymentReceiptDocument {
  document_type: "payment_receipt";
  document_number: string;
  document_digest: string;
  invoice_id: string;
  invoice_number: string;
  customer_name: string;
  payment_method: ManualPaymentMethod;
  reference_label: string;
  amount: string;
  currency: string;
  occurred_at: string;
  settlement_state: "not_asserted";
  accounting_state: "not_posted";
  evidence_notice: string;
}

export interface PostingPreview {
  invoice_id: string;
  currency: string;
  preview_only: true;
  balanced: boolean;
  debit_total: string;
  credit_total: string;
  lines: Array<{
    account_role: string;
    debit: string;
    credit: string;
    source: string;
  }>;
  reconciliation_exceptions: string[];
}

export interface InvoiceCandidate {
  branch_id: string;
  estimate_id: string;
  job_id: string;
  job_number: string;
  customer_id: string;
  customer_display_name: string;
  service_location_label: string;
  accepted_total: string;
  currency: string;
}

export interface InvoiceWorkspaceFilters {
  asOf: string;
  state: InvoiceWorkspaceState;
  query?: string;
  customerId?: string;
  branchId?: string;
  limit?: number;
  offset?: number;
  agingBucket?: ReceivablesAgingBucketKey;
}

export type ReceivablesAgingBucketKey =
  | "not_due"
  | "due_today"
  | "past_due_1_15"
  | "past_due_16_30"
  | "past_due_31_plus";
export interface ReceivablesAgingBucket {
  key: ReceivablesAgingBucketKey;
  label: string;
  invoice_count: number;
  amount: string | null;
}
export interface ReceivablesSummary {
  as_of: string;
  generated_at: string;
  branch_id: string | null;
  currency: string | null;
  evidence_state:
    | "AVAILABLE"
    | "MEASURED_ZERO"
    | "CONFLICTING_CURRENCIES"
    | "REVIEW_REQUIRED";
  open_invoice_count: number;
  reconstruction_hold_count: number;
  reconstruction_holds: Array<{ invoice_id: string; reason: string }>;
  total_open_amount: string | null;
  due_today_amount: string | null;
  buckets: ReceivablesAgingBucket[];
}

export interface CustomerBalance {
  customer_id: string;
  customer_number: string;
  customer_display_name: string;
  currency: string;
  invoice_total: string;
  open_balance: string;
  credit_total: string;
  write_off_total: string;
  applied_payment_total: string;
  unapplied_receipt_total: string;
  disputed_receipt_total: string;
  native_invoice_count: number;
  legacy_evidence_incomplete: boolean;
  as_of: string;
  evidence_classifications: CustomerEvidenceClassification[];
}

export type CustomerEvidenceState =
  | "CURRENT_AUTHORITATIVE"
  | "HISTORICAL_SOURCE_EVIDENCE"
  | "STALE"
  | "CONFLICTING"
  | "PARTIAL"
  | "UNAVAILABLE";
export interface CustomerEvidenceClassification {
  company_id: string;
  customer_id: string;
  source_system: string;
  source_record_identity: string | null;
  as_of: string | null;
  acquired_at: string | null;
  evidence_digest: string | null;
  completeness: string;
  conflict_state: string;
  classification: CustomerEvidenceState;
  authority: string;
}
