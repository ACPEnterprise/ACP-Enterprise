import { apiClient } from "./client";

export interface PayrollOperationsSummary {
  run_counts: Record<string, number>;
  member_dispositions: Record<string, number>;
  payment_counts: Record<string, number>;
  remittance_counts: Record<string, number>;
  reporting_counts: Record<string, number>;
  statement_counts: Record<string, number>;
  adjustment_counts: Record<string, number>;
  history_ready: boolean;
  aggregate_approved_gross: string;
  aggregate_approved_net: string;
  blocker_count: number;
  reconciliation_state: string;
  provider_readiness: {
    filing: string;
    payment: string;
    remittance: string;
  };
}

export interface HistoricalPayrollRecord {
  id: string;
  source_identity: string;
  employee_id: string | null;
  employee_number: string | null;
  employee_name: string;
  identity_state: "MATCHED" | "UNRESOLVED" | "QUARANTINED";
  pay_date: string | null;
  gross_wages: string | null;
  net_wages: string | null;
  payment_method: string | null;
  reference: string | null;
  source_status: string | null;
}

export interface HistoricalPayrollPage {
  contract_version: string;
  total: number;
  offset: number;
  limit: number;
  aggregate_gross: string;
  aggregate_net: string;
  records: HistoricalPayrollRecord[];
  identity_reconciliation: Array<{
    source_identity: string;
    source_name: string;
    identity_state: "MATCHED" | "UNRESOLVED" | "QUARANTINED";
    resolution_reason: string;
    employee_id: string | null;
    employee_number: string | null;
    employee_name: string | null;
    paycheck_count: number;
    gross_wages: string;
    net_wages: string;
    first_pay_date: string | null;
    last_pay_date: string | null;
    gross_wages_2026: string;
    employee_taxes: string | null;
    employer_taxes: string | null;
    deductions: string | null;
    ytd_detail: Record<string, string> | null;
    detail_status: string;
  }>;
  limitations: string[];
  mutation_authority: "none";
}

export interface PayrollReportMetadata {
  id: string;
  employee_id: string | null;
  period_identity: string;
  period_kind: string;
  period_start: string;
  period_end: string;
  currency: string | null;
  state: string;
  totals: Record<string, unknown> | null;
  blockers: string[];
  report_digest: string;
}

export interface ComplianceSchemaMetadata {
  id: string;
  jurisdiction_reference: string;
  package_family: string;
  tax_year: number;
  quarter: number | null;
  schema_version: string;
  rule_version: string;
  required_evidence: string[];
  legal_content_slots: string[];
  lifecycle: string;
  schema_digest: string;
}

export interface PayrollPeriodEmployee {
  employee_id: string;
  employee_number: string;
  display_name: string;
  home_branch_id: string | null;
  accepted_minutes: number;
  regular_candidate_minutes: number | null;
  overtime_candidate_minutes: number | null;
  compensation_readiness: string;
  withholding_readiness: string;
  gross_pay_readiness: string;
  exception_codes: string[];
  payroll_review_status: string;
  time_evidence_revision_ids: string[];
  employment_status_as_of: string;
  employment_eligible_as_of: boolean;
  hire_date: string | null;
  termination_date: string | null;
}

export interface PayrollPeriodOperations {
  contract_version: string;
  pay_period_id: string;
  period_start: string;
  period_end: string;
  policy_readiness: string;
  employees: PayrollPeriodEmployee[];
  limitations: string[];
}

export interface PayrollPeriodEmployeeSelection {
  employee_id: string;
  employee_number: string;
  employee_name: string;
  included: boolean;
  reason: string;
  stored: boolean;
}

export interface PayrollPeriodEmployeeSelectionResponse {
  contract_version: string;
  pay_period_id: string;
  employees: PayrollPeriodEmployeeSelection[];
  included_count: number;
  excluded_count: number;
  unregistered_current_roster: Array<{
    display_name: string;
    status: "onboarding_required";
    missing_information: string[];
  }>;
  historical_records_preserved: boolean;
}

export interface PayrollRegisterMember {
  employee_id: string;
  employee_number: string;
  employee_name: string;
  status: string;
  blockers: string[];
  accepted_minutes: number | null;
  regular_minutes: number | null;
  overtime_minutes: number | null;
  compensation_authority_id: string | null;
  earnings: Array<Record<string, unknown>>;
  withholdings_deductions_liabilities: Array<Record<string, unknown>>;
  gross: string | null;
  employee_taxes: string | null;
  deductions: string | null;
  net_pay: string | null;
  employer_liabilities: string | null;
  tax_rule_version: string | null;
  money_version: string | null;
  calculation_digest: string | null;
  job_labor_allocation: string | null;
}

export interface PayrollOperatingRegister {
  run_id: string;
  run_identity?: string;
  period_start: string;
  period_end: string;
  processing_date: string;
  payday: string;
  lifecycle: string;
  review_state: string;
  currency: string;
  members: PayrollRegisterMember[];
  liability_totals: Record<string, string>;
  manual_tax_filing_payment_required: boolean;
  run_digest: string;
}

export interface PaperCheckMetadata {
  id: string;
  run_id: string;
  employee_id: string;
  employee_number: string | null;
  employee_name: string;
  amount: string;
  currency: string;
  check_number: string;
  issue_date: string;
  lifecycle: string;
  supersedes_id: string | null;
  evidence_digest: string;
  created_at: string;
}

export interface PayrollEmployeeSetup {
  employee_id: string;
  employee_name: string;
  employee_number: string;
  readiness: "READY_FOR_PAYROLL" | "BLOCKED_FOR_PAYROLL";
  blockers: string[];
  protected_input_configuration_ready: boolean;
  compensations: Array<Record<string, unknown> & { id: string; lifecycle: string; version: number }>;
  inputs: Array<Record<string, unknown> & { id: string; lifecycle: string; key: string; domain: string; version: number }>;
}

export interface PayrollEmployeeReadiness {
  contract_version: string;
  readiness_contract_version: string;
  employee_id: string;
  pay_period_id: string;
  status: "READY_FOR_PAYROLL" | "BLOCKED_FOR_PAYROLL";
  calculation_readiness: string[];
  exact_blockers: string[];
  provider_version: string;
  reconciliation_version: string;
  evidence_digest: string;
}

export interface PayrollEmployeeSourceEvidence {
  contract_version: string;
  employee_id: string;
  source_status: "matched" | "unavailable";
  source_as_of: string | null;
  evidence: {
    source_name: string;
    hire_date: string | null;
    source_status: string;
    compensation_type: "hourly" | "salaried" | "commission_only" | null;
    hourly_rate: string | null;
    salary_amount: string | null;
    salary_frequency: string | null;
    w4_filing_status: string | null;
    w4_dependents_amount: string | null;
    w4_extra_withholding: string | null;
    reported_deduction: string | null;
    source_row_number: number;
  } | null;
  missing_fields: string[];
  approval_state: "not_approved";
  limitations?: string[];
}

export interface PayrollEmployeeSourceRegister {
  contract_version: string;
  employee_count: number;
  policy_status: "approved" | "missing";
  mutation_authority: "none";
  employees: Array<{
    employee_id: string;
    employee_number: string;
    employee_name: string;
    source_status: "matched" | "unavailable";
    source_as_of: string | null;
    available_information: string[];
    recovered_information: string[];
    missing_information: string[];
    source_compensation: {
      type: string | null;
      hourly_rate: string | null;
      salary_amount: string | null;
      salary_frequency: string | null;
    } | null;
    source_w4: {
      filing_status: string | null;
      dependents_amount: string | null;
      extra_withholding: string | null;
    } | null;
    historical_paycheck_count: number;
    historical_identity_state: string;
    historical_ytd: Record<string, unknown> | null;
    historical_ytd_status: "available" | "not_available";
  }>;
}

export type CompensationDraft = {
  effective_start: string; effective_end?: string | null; compensation_type: "hourly" | "salaried";
  additional_earning_types?: Array<"commission" | "bonus">;
  hourly_rate?: string | null; salary_amount?: string | null; salary_frequency?: string | null;
  worker_class_reference?: string | null; supersedes_authority_id?: string | null; audit_reason: string;
};

export type PayrollInputDraft = {
  domain: "tax" | "deduction" | "employer_contribution"; authority_key: string;
  effective_start: string; effective_end?: string | null; jurisdiction_reference?: string | null;
  applicability?: "required" | "not_applicable";
  calculation_basis?: string | null; priority?: number | null; public_parameters?: Record<string, unknown>;
  protected_values?: Record<string, unknown> | null; supersedes_authority_id?: string | null; audit_reason: string;
};

export interface PayrollPolicyStatus {
  configured: boolean;
  policy: { id: string; version: number; effective_start: string; effective_end: string | null; definition: Record<string, unknown> } | null;
  drafts: Array<{ id: string; version: number; effective_start: string; reason: string }>;
}

export interface OwnPayStatement {
  id: string;
  pay_period_id: string;
  version: number;
  currency: string;
  payment_status: string;
  ytd_status: string;
  lifecycle: string;
  digest: string;
  corrected: boolean;
}

export async function getPayrollOperationsSummary(): Promise<PayrollOperationsSummary> {
  return (await apiClient.get<PayrollOperationsSummary>("/api/v1/payroll/operations/summary")).data;
}
export async function listHistoricalPayroll(offset = 0, year?: number): Promise<HistoricalPayrollPage> {
  return (
    await apiClient.get<HistoricalPayrollPage>("/api/v1/payroll/history", {
      params: { year, offset, limit: 100 },
    })
  ).data;
}
export async function getPayrollPolicy(): Promise<PayrollPolicyStatus> {
  return (await apiClient.get<PayrollPolicyStatus>("/api/v1/payroll/operator/policy")).data;
}
export async function draftPayrollPolicy(body: Record<string, unknown>): Promise<Record<string, unknown>> {
  return (await apiClient.post("/api/v1/payroll/operator/policy/draft", body)).data;
}
export async function approvePayrollPolicy(policyId: string): Promise<Record<string, unknown>> {
  return (await apiClient.post(`/api/v1/payroll/operator/policy/${policyId}/approve`)).data;
}

export async function listPayrollReports(): Promise<PayrollReportMetadata[]> {
  return (await apiClient.get<PayrollReportMetadata[]>("/api/v1/payroll/reporting")).data;
}

export async function listComplianceSchemas(): Promise<ComplianceSchemaMetadata[]> {
  return (await apiClient.get<ComplianceSchemaMetadata[]>("/api/v1/payroll/compliance/schemas")).data;
}

export async function getPayrollPeriodOperations(payPeriodId: string): Promise<PayrollPeriodOperations> {
  return (
    await apiClient.get<PayrollPeriodOperations>(
      `/api/v1/payroll/operations/pay-periods/${payPeriodId}`,
    )
  ).data;
}

export async function getPayrollPeriodEmployeeSelection(payPeriodId: string): Promise<PayrollPeriodEmployeeSelectionResponse> {
  return (await apiClient.get<PayrollPeriodEmployeeSelectionResponse>(
    `/api/v1/payroll/setup/pay-periods/${payPeriodId}/employee-selection`,
  )).data;
}

export async function updatePayrollPeriodEmployeeSelection(
  payPeriodId: string,
  body: { employee_id: string; included: boolean; reason: string },
): Promise<Record<string, unknown>> {
  return (await apiClient.put(
    `/api/v1/payroll/setup/pay-periods/${payPeriodId}/employee-selection`,
    body,
  )).data;
}

export async function listPayrollOperatingRegisters(): Promise<PayrollOperatingRegister[]> {
  return (await apiClient.get<PayrollOperatingRegister[]>("/api/v1/payroll/operations/registers")).data;
}
export async function listOwnPayStatements(): Promise<OwnPayStatement[]> {
  return (await apiClient.get<OwnPayStatement[]>("/api/v1/payroll/me/pay-statements")).data;
}

export type HistoricalPayrollImportPreview = {
  batch_id: string;
  status: "draft" | "preview_ready" | "committed";
  source_sha256: string;
  file_format: string;
  mapped_columns?: Record<string, string>;
  counts: Record<string, number>;
  source_totals: Record<string, string | number>;
  existing_overlap_count?: number;
  preview_digest?: string;
  period_totals?: Array<Record<string, unknown>>;
  employee_totals?: Array<Record<string, unknown>>;
  rows: Array<Record<string, unknown>>;
  commit_rule?: string;
};

export interface AdministrativePayStatement extends OwnPayStatement {
  employee_id: string;
  employee_number: string | null;
  employee_name: string;
  content: Record<string, unknown>;
}

export type ManualHistoricalPayrollLine = {
  employee_number: string;
  employee_name?: string | null;
  check_number?: string | null;
  regular_hours?: string | null;
  overtime_hours?: string | null;
  salary?: string | null;
  commission?: string | null;
  bonus?: string | null;
  gross?: string | null;
  federal_withholding?: string | null;
  state_withholding?: string | null;
  social_security?: string | null;
  medicare?: string | null;
  employee_taxes?: string | null;
  federal_taxable_wages?: string | null;
  social_security_wages?: string | null;
  medicare_wages?: string | null;
  state_taxable_wages?: string | null;
  deductions?: string | null;
  employer_taxes?: string | null;
  net?: string | null;
  source_reference?: string | null;
  supporting_document?: string | null;
};

export async function createManualHistoricalPayrollDraft(body: { period_start: string; period_end: string; pay_date: string; source_reference: string; lines: ManualHistoricalPayrollLine[] }): Promise<Record<string, unknown>> {
  return (await apiClient.post("/api/v1/payroll/historical-import/manual-draft", body)).data;
}

export async function getHistoricalPayrollImportBatch(batchId: string): Promise<HistoricalPayrollImportPreview> {
  return (await apiClient.get<HistoricalPayrollImportPreview>(`/api/v1/payroll/historical-import/batches/${encodeURIComponent(batchId)}`)).data;
}

export async function previewHistoricalPayrollImport(file: File, columnMapping?: Record<string, string>): Promise<HistoricalPayrollImportPreview> {
  const body = new FormData();
  body.append("file", file);
  if (columnMapping) body.append("column_mapping", JSON.stringify(columnMapping));
  return (await apiClient.post<HistoricalPayrollImportPreview>("/api/v1/payroll/historical-import/preview", body)).data;
}

export async function commitHistoricalPayrollImport(batchId: string): Promise<Record<string, unknown>> {
  return (await apiClient.post(`/api/v1/payroll/historical-import/batches/${encodeURIComponent(batchId)}/commit`, { confirmation: "IMPORT_AS_PREVIOUSLY_PAID" })).data;
}

export async function resolveHistoricalPayrollImportRow(batchId: string, rowNumber: number, employeeNumber: string, reason: string): Promise<{ row_number: number; employee_id: string; status: string; errors: string[] }> {
  return (await apiClient.post(`/api/v1/payroll/historical-import/batches/${encodeURIComponent(batchId)}/rows/${rowNumber}/resolve`, { employee_number: employeeNumber, reason })).data;
}

export async function reconcileHistoricalPayrollImport(batchId: string, body: { employee_id: string; gross: string; net: string; employee_taxes: string; deductions: string; employer_taxes: string; taxable_wages: Record<string, string>; opening_ytd_balances: Record<string, string>; accounting_action: "reference_existing" | "prepare_internal_entry" | "hold"; accounting_transaction_refs: string[]; evidence_reference: string }): Promise<{ reconciliation_id: string; status: string; unresolved_fields: string[]; mismatch_details: string[] }> {
  return (await apiClient.post(`/api/v1/payroll/historical-import/batches/${encodeURIComponent(batchId)}/reconcile`, body)).data;
}

export async function approveHistoricalPayrollReconciliation(reconciliationId: string): Promise<Record<string, unknown>> {
  return (await apiClient.post(`/api/v1/payroll/historical-import/reconciliations/${encodeURIComponent(reconciliationId)}/approve`)).data;
}

export function ownPayStatementArtifactUrl(statementId: string): string {
  return `/api/v1/payroll/me/pay-statements/${encodeURIComponent(statementId)}/artifact`;
}
export async function calculatePayrollRun(runId: string, idempotencyKey: string): Promise<Record<string, unknown>> {
  return (await apiClient.post(`/api/v1/payroll/operator/runs/${runId}/calculate`, { idempotency_key: idempotencyKey })).data;
}
export async function closePayrollRun(runId: string, reason: string, idempotencyKey: string): Promise<Record<string, unknown>> {
  return (await apiClient.post(`/api/v1/payroll/operator/runs/${runId}/close`, { reason_code: reason, idempotency_key: idempotencyKey })).data;
}
export async function reviewPayrollRun(runId: string, reason: string): Promise<Record<string, unknown>> {
  return (await apiClient.post(`/api/v1/payroll/operator/runs/${runId}/review`, { reason_code: reason })).data;
}
export async function decidePayrollRunReview(runId: string, reason: string): Promise<Record<string, unknown>> {
  return (await apiClient.post(`/api/v1/payroll/operator/runs/${runId}/review/decision`, { decision: "accepted", reason_code: reason })).data;
}
export async function approvePayrollRun(runId: string, reason: string): Promise<Record<string, unknown>> {
  return (await apiClient.post(`/api/v1/payroll/operator/runs/${runId}/approve`, { reason_code: reason })).data;
}
export async function assemblePayrollRun(body: { pay_period_id: string; employee_ids: string[]; members: Array<{ employee_id: string; disposition: "pending_calculation" | "ready" | "blocked"; tax_result_id?: string | null }>; currency: string; supersedes_run_identity?: string }): Promise<Record<string, unknown>> {
  return (await apiClient.post("/api/v1/payroll/operator/runs/assemble", body)).data;
}
export async function issuePayrollPaperCheck(runId: string, body: { employee_id: string; check_number: string; issue_date: string; idempotency_key: string }): Promise<Record<string, unknown>> {
  return (await apiClient.post(`/api/v1/payroll/operator/runs/${runId}/paper-checks`, body)).data;
}
export async function voidPayrollPaperCheck(checkId: string, reason: string, idempotencyKey: string): Promise<Record<string, unknown>> {
  return (await apiClient.post(`/api/v1/payroll/operator/paper-checks/${checkId}/void`, { reason, idempotency_key: idempotencyKey })).data;
}
export async function reissuePayrollPaperCheck(runId: string, body: { original_check_id: string; employee_id: string; check_number: string; issue_date: string; idempotency_key: string }): Promise<Record<string, unknown>> {
  return (await apiClient.post(`/api/v1/payroll/operator/runs/${runId}/paper-checks/reissue`, body)).data;
}

export async function listPayrollPaperChecks(limit = 100, offset = 0): Promise<PaperCheckMetadata[]> {
  return (await apiClient.get<PaperCheckMetadata[]>('/api/v1/payroll/operator/paper-checks', { params: { limit, offset } })).data;
}

export async function listAdministrativePayStatements(limit = 100, offset = 0): Promise<AdministrativePayStatement[]> {
  return (await apiClient.get<AdministrativePayStatement[]>('/api/v1/payroll/pay-statements', { params: { limit, offset } })).data;
}

export async function getPayrollEmployeeSetup(employeeId: string): Promise<PayrollEmployeeSetup> {
  return (await apiClient.get<PayrollEmployeeSetup>(`/api/v1/payroll/setup/employees/${employeeId}`)).data;
}
export async function getPayrollEmployeeSourceEvidence(employeeId: string): Promise<PayrollEmployeeSourceEvidence> {
  return (await apiClient.get<PayrollEmployeeSourceEvidence>(`/api/v1/payroll/setup/employees/${employeeId}/source-evidence`)).data;
}
export async function getPayrollEmployeeSourceRegister(payPeriodId?: string | null): Promise<PayrollEmployeeSourceRegister> {
  return (await apiClient.get<PayrollEmployeeSourceRegister>("/api/v1/payroll/setup/employee-source-register", {
    params: payPeriodId ? { pay_period_id: payPeriodId } : undefined,
  })).data;
}
export async function getPayrollEmployeeReadiness(employeeId: string, payPeriodId: string): Promise<PayrollEmployeeReadiness> {
  return (
    await apiClient.get<PayrollEmployeeReadiness>(
      `/api/v1/payroll/setup/employees/${employeeId}/readiness`,
      { params: { pay_period_id: payPeriodId } },
    )
  ).data;
}
export async function draftPayrollCompensation(employeeId: string, body: CompensationDraft) {
  return (await apiClient.post(`/api/v1/payroll/setup/employees/${employeeId}/compensations`, body)).data;
}
export async function draftPayrollInput(employeeId: string, body: PayrollInputDraft) {
  return (await apiClient.post(`/api/v1/payroll/setup/employees/${employeeId}/inputs`, body)).data;
}
export async function approvePayrollCompensation(id: string) {
  return (await apiClient.post(`/api/v1/payroll/setup/compensations/${id}/approve`)).data;
}
export async function approvePayrollInput(id: string) {
  return (await apiClient.post(`/api/v1/payroll/setup/inputs/${id}/approve`)).data;
}
