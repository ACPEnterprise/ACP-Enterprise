import { apiClient } from "./client";

export interface QboSourceFamilyAvailability {
  source_family: string;
  total_source: number;
}

export interface QboSourceEvidenceReadiness {
  available: boolean;
  reason: string | null;
  source_run_id?: string;
  source_manifest_sha256?: string;
  bounded_snapshot_sha256?: string;
  acquired_at?: string;
  total_source_records?: number;
  source_families?: QboSourceFamilyAvailability[];
  evidence_mode?: "bounded_api_envelopes" | "sealed_manual_archive";
  native_admission_ready?: boolean;
  admission_reason?: string | null;
  admission_plan_sha256?: string;
  admission_plan_digest?: string;
  family_plan_digest?: string;
  accountant_register_sha256?: string;
  accountant_register_digest?: string;
  reconciliation_register_sha256?: string;
  archive_controls_sha256?: string;
  population_authority_version?: string;
  population_authority_digest?: string;
  population_authority_sha256?: string;
  package_receipt_sha256?: string;
}

export interface QboFamilyDisposition {
  source_family: string;
  total_source: number;
  applied: number;
  bound: number;
  quarantined: number;
  provider_unavailable: number;
  unsupported: number;
  rejected: number;
  unexplained: number;
  safe_majority_applied_percentage: number;
}

export interface QboAdmissionRunPhase {
  phase_name: string;
  phase_order: number;
  attempt: number;
  state: "STARTED" | "COMPLETED" | "FAILED";
  result_counts: Record<string, number> | null;
  result_digest: string | null;
  reason_digest: string | null;
  recorded_at: string;
}

export interface QboVerificationControl {
  control_id: string;
  state: "PINNED_AUTHENTICATED" | "REVIEW_REQUIRED";
  source_total: string | null;
  native_total: string | null;
  variance: string | null;
  currency: string | null;
  report_checksum: string | null;
}

export interface QboAdmissionRun {
  id: string;
  branch_id: string;
  source_run_id: string;
  source_manifest_sha256: string;
  package_digest: string;
  authority_digest: string;
  status: string;
  created_at: string;
  completed_at: string | null;
  completion_receipt_digest: string | null;
  phase_graph_version: number;
  disposition_state: string;
  native_verification: {
    phase_graph_version: number;
    state: "NATIVE_MIGRATION_VERIFIED" | "REVIEW_REQUIRED";
    receipt_digest: string | null;
    reason?: string;
    missing_phases?: string[];
    controls?: QboVerificationControl[];
    reviewer?: {
      state: "ATTESTED" | "REVIEW_REQUIRED";
      reviewer_id: string | null;
      attestation_digest: string | null;
    };
  };
  independent_phase_commits: true;
  rollback_performed: false;
  phases: QboAdmissionRunPhase[];
}

export interface QboApplicationLedger {
  source_evidence: QboSourceEvidenceReadiness;
  transaction_family_readiness?: {
    state: "HOLD_OR_PARTIAL_READINESS" | "NATIVE_APPLICATION_VERIFIED";
    reason: string | null;
    readiness_digest?: string;
    native_financial_mutation_authority: "none";
    families: {
      family: string;
      source_count: number;
      readiness_state:
        | "HOLD"
        | "EVIDENCE_ADMISSION_READY"
        | "NATIVE_APPLICATION_READY"
        | "NATIVE_APPLICATION_VERIFIED";
      state_counts: Record<string, number>;
      family_plan_disposition: string;
      native_application_disposition:
        | "NATIVE_FINANCIAL_APPLICATION"
        | "NATIVE_MASTER_IDENTITY_VERIFICATION"
        | "EVIDENCE_ONLY_NO_GOVERNED_NATIVE_TARGET";
      maximum_readiness_state:
        | "EVIDENCE_ADMISSION_READY"
        | "NATIVE_APPLICATION_VERIFIED";
      family_readiness_digest: string;
    }[];
  };
  families: QboFamilyDisposition[];
  last_execution: { total_dispositions: number; last_applied_at: string | null };
  admission_run?: QboAdmissionRun | null;
  qbo_write_performed: false;
  accounting_posting_performed: false;
}

export interface QboReviewItem {
  id: string;
  source_family: string;
  provider_record_id: string;
  reference_number: string | null;
  source_date: string | null;
  source_amount: string | null;
  source_entity_names: string[];
  candidate_native_ids: string[];
  conflicting_fields: string[];
  exact_conflict: string;
  affected_dependents: string[];
  provider_version: string | null;
  allowed_actions: { action: string; required_authority: "OWNER" | "ACCOUNTANT" | "SYSTEM" | "EXTERNAL_EVIDENCE_REQUIRED" }[];
  current_decision: { id: string; action: string; authority_class: string; reason: string; decided_at: string } | null;
  unlocks: number;
  state: string;
}

export interface QboApplicationReceipt {
  classification: string;
  source_run_id: string | null;
  source_manifest_sha256: string;
  bounded_snapshot_sha256: string;
  admission_plan_sha256: string;
  admission_plan_digest: string;
  family_plan_digest: string;
  accountant_register_sha256: string;
  accountant_register_digest: string;
  reconciliation_register_sha256: string;
  archive_controls_sha256: string;
  population_authority_version: string;
  population_authority_digest: string;
  population_authority_sha256: string;
  package_receipt_sha256: string;
  processed: number;
  created: number;
  replayed: number;
  families: QboFamilyDisposition[];
  qbo_write_performed: false;
  accounting_posting_performed: false;
}

const root = "/api/v1/accounting/source-evidence/qbo/native-application";

export const getQboApplicationLedger = async (): Promise<QboApplicationLedger> =>
  (await apiClient.get<QboApplicationLedger>(root)).data;

export const getQboReviewQueue = async (): Promise<QboReviewItem[]> =>
  (await apiClient.get<{ items: QboReviewItem[] }>(`${root}/review-queue`)).data.items;

export interface QboAdmissionAuthorityInput {
  source_manifest_sha256: string;
  bounded_snapshot_sha256: string;
  admission_plan_sha256: string;
  admission_plan_digest: string;
  family_plan_digest: string;
  accountant_register_sha256: string;
  accountant_register_digest: string;
  reconciliation_register_sha256: string;
  archive_controls_sha256: string;
  population_authority_version: string;
  population_authority_digest: string;
  population_authority_sha256: string;
  package_receipt_sha256: string;
}

export const applyQboSafeMajority = async (
  authority: QboAdmissionAuthorityInput,
): Promise<QboApplicationReceipt> =>
  (await apiClient.post<QboApplicationReceipt>(root, authority)).data;

export interface QboReviewDecisionInput {
  action: string;
  reason: string;
  target_native_id?: string;
  evidence_reference?: string;
  supersedes_decision_id?: string;
}

export const decideQboReview = async (
  reviewItemId: string,
  input: QboReviewDecisionInput,
): Promise<{ decision_id: string; authority_class: string }> =>
  (await apiClient.post(`${root}/review-queue/${reviewItemId}/decisions`, input)).data;
