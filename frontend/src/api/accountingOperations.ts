import { apiClient } from "./client";

export interface AccountingAccount {
  id: string;
  company_id: string;
  chart_version_id: string;
  code: string;
  name: string;
  classification: "asset" | "liability" | "equity" | "revenue" | "expense";
  normal_balance: "debit" | "credit";
  status: "active" | "archived";
  effective_from: string;
  effective_to: string | null;
}
export interface AccountingChart {
  id: string;
  company_id: string;
  name: string;
  currency: string;
  accounting_basis: string;
  source_checksum: string;
  effective_at: string;
  version: number;
  is_active: boolean;
}
export interface AccountingChartCreate {
  name: string;
  currency: string;
  accounting_basis: string;
  source_checksum: string;
  effective_at: string;
}
export interface AccountingAccountCreate {
  chart_version_id: string;
  code: string;
  name: string;
  classification: "asset" | "liability" | "equity" | "revenue" | "expense";
  normal_balance: "debit" | "credit";
  effective_from: string;
  source_system: string;
  source_company_id: string;
  source_account_id: string;
  source_code: string;
  source_type: string;
  source_subtype: string | null;
  source_checksum: string;
}
export interface AccountingControlAssignmentCreate {
  account_id: string;
  control_role: string;
  qualifier: string;
  effective_from: string;
}
export interface AccountingPeriodCreate {
  name: string;
  start_date: string;
  end_date: string;
}
export interface AccountingPeriod {
  id: string;
  company_id: string;
  name: string;
  start_date: string;
  end_date: string;
  status: string;
  version: number;
}
export interface JournalLine {
  id: string;
  ordinal: number;
  account_id: string;
  branch_id: string | null;
  debit: string;
  credit: string;
  description: string;
}
export interface AccountingJournal {
  id: string;
  company_id: string;
  period_id: string;
  journal_type: string;
  status: string;
  effective_date: string;
  currency: string;
  description: string;
  total_debits: string;
  total_credits: string;
  source_system: string;
  source_type: string;
  source_identity: string;
  source_digest: string;
  posting_rule_version: string;
  prepared_by_user_id: string;
  approved_by_user_id: string | null;
  posted_at: string | null;
  reversal_of_id: string | null;
  version: number;
  lines: JournalLine[];
}
export interface AccountingOperation {
  id: string;
  company_id: string;
  kind: string;
  reference: string;
  status: string;
  effective_date: string;
  amount: string;
  currency: string;
  journal_id: string | null;
  journal_status: string | null;
  related_operation_id: string | null;
  payload: Record<string, unknown>;
  provenance: Record<string, unknown>;
  created_by_user_id: string;
  created_at: string;
}
export interface AccountingDashboard {
  account_count: number;
  active_account_count: number;
  open_period_count: number;
  close_status: string;
  discrepancy_count: number;
  operation_counts: Record<string, number>;
  trial_balance_debits: string;
  trial_balance_credits: string;
  balanced: boolean;
}

export interface AccountingSourcePopulation {
  id: string;
  source_system: string;
  population_key: string;
  version: number;
  as_of: string;
  record_count: number;
  manifest_digest: string;
  evidence_digest: string;
  status: "sealed" | "superseded" | "withdrawn";
  created_at: string;
}

export interface AccountingOperationalException {
  id: string;
  population_id: string;
  period_id?: string | null;
  exception_identity: string;
  family: string;
  classification: string;
  severity: "information" | "warning" | "blocking";
  status: "open" | "held" | "recommended" | "resolved" | "rejected";
  operation_restriction: "none" | "source_identity" | "family" | "period_close";
  source_identity: string | null;
  native_identity: string | null;
  amount: string | null;
  currency: string | null;
  description: string;
  evidence_digest: string;
  recommendation: string | null;
  recommendation_digest: string | null;
  resolution: string | null;
  resolution_digest: string | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface AccountingIntelligenceEvidence {
  contract: "twelvehats.accounting-intelligence-evidence.v1";
  company_id: string;
  investigation_owner?: "Intelligence";
  historical_populations?: AccountingSourcePopulation[];
  populations: AccountingSourcePopulation[];
  exceptions: AccountingOperationalException[];
  open_exception_count: number;
  blocking_exception_count: number;
  restrictions_are_bounded: boolean;
  limitations: string[];
}

export interface AccountingArReconciliation {
  company_id: string;
  branch_id: string | null;
  included_branch_ids: string[];
  as_of: string;
  currency: string | null;
  state: "RECONCILED" | "VARIANCE" | "INCOMPLETE_EVIDENCE";
  native_subledger_balance: string | null;
  native_control_balance: string | null;
  variance: string | null;
  invoice_count: number;
  entry_count: number;
  control_line_count: number;
  evidence_exceptions: string[];
  operational_restriction: "NONE" | "AFFECTED_AR_OPERATIONS_HELD";
  source_archive: {
    included_in_native_balance: false;
    authority: "READ_ONLY_SOURCE_ARCHIVE";
    disclosure: string;
  };
}

export interface AccountingApReconciliation {
  company_id: string;
  branch_id: string | null;
  included_branch_ids: string[];
  as_of: string;
  currency: string | null;
  state: "RECONCILED" | "VARIANCE" | "INCOMPLETE_EVIDENCE";
  native_subledger_balance: string | null;
  native_control_balance: string | null;
  variance: string | null;
  bill_count: number;
  entry_count: number;
  application_count: number;
  control_line_count: number;
  evidence_exceptions: string[];
  operational_restriction: "NONE" | "AFFECTED_AP_OPERATIONS_HELD";
  external_payment_action: false;
  source_archive: {
    included_in_native_balance: false;
    authority: "READ_ONLY_SOURCE_ARCHIVE";
    disclosure: string;
  };
}

export const getAccountingDashboard = async () =>
  (await apiClient.get<AccountingDashboard>("/api/v1/accounting/dashboard"))
    .data;
export const getAccountingAccounts = async () =>
  (await apiClient.get<AccountingAccount[]>("/api/v1/accounting/accounts"))
    .data;
export const createAccountingChart = async (data: AccountingChartCreate) =>
  (await apiClient.post<AccountingChart>("/api/v1/accounting/charts", data)).data;
export const createAccountingAccount = async (data: AccountingAccountCreate) =>
  (await apiClient.post<AccountingAccount>("/api/v1/accounting/accounts", data))
    .data;
export const assignAccountingControl = async (
  data: AccountingControlAssignmentCreate,
) =>
  (
    await apiClient.post<{ id: string }>(
      "/api/v1/accounting/control-accounts",
      data,
    )
  ).data;
export const updateAccountingAccountStatus = async (
  id: string,
  status: "archived",
  effectiveOn: string,
) =>
  (
    await apiClient.patch<AccountingAccount>(
      `/api/v1/accounting/accounts/${id}/status`,
      { status, effective_on: effectiveOn },
    )
  ).data;
export const getAccountingPeriods = async () =>
  (await apiClient.get<AccountingPeriod[]>("/api/v1/accounting/periods")).data;
export const createAccountingPeriod = async (data: AccountingPeriodCreate) =>
  (await apiClient.post<AccountingPeriod>("/api/v1/accounting/periods", data))
    .data;
export const getAccountingJournals = async () =>
  (await apiClient.get<AccountingJournal[]>("/api/v1/accounting/journals"))
    .data;
export const getAccountingOperations = async () =>
  (await apiClient.get<AccountingOperation[]>("/api/v1/accounting/operations"))
    .data;
export const getAccountingSourcePopulations = async () =>
  (
    await apiClient.get<AccountingSourcePopulation[]>(
      "/api/v1/accounting/source-populations",
    )
  ).data;
export const getAccountingOperationalExceptions = async () =>
  (
    await apiClient.get<AccountingOperationalException[]>(
      "/api/v1/accounting/operational-exceptions",
    )
  ).data;
export const getAccountingIntelligenceEvidence = async () =>
  (
    await apiClient.get<AccountingIntelligenceEvidence>(
      "/api/v1/accounting/intelligence-evidence",
    )
  ).data;
export const getAccountingArReconciliation = async (asOf: string) =>
  (
    await apiClient.get<AccountingArReconciliation>(
      "/api/v1/accounting/ar-reconciliation",
      { params: { as_of: asOf } },
    )
  ).data;
export const getAccountingApReconciliation = async (asOf: string) =>
  (
    await apiClient.get<AccountingApReconciliation>(
      "/api/v1/accounting/ap-reconciliation",
      { params: { as_of: asOf } },
    )
  ).data;
export const recommendAccountingException = async ({
  id,
  expectedVersion,
  recommendation,
  evidenceDigest: digest,
}: {
  id: string;
  expectedVersion: number;
  recommendation: string;
  evidenceDigest: string;
}) =>
  (
    await apiClient.post<AccountingOperationalException>(
      `/api/v1/accounting/operational-exceptions/${id}/recommendation`,
      {
        expected_version: expectedVersion,
        recommendation,
        evidence_digest: digest,
      },
    )
  ).data;
export const resolveAccountingException = async ({
  id,
  expectedVersion,
  disposition,
  resolution,
  evidenceDigest: digest,
}: {
  id: string;
  expectedVersion: number;
  disposition: "resolved" | "rejected";
  resolution: string;
  evidenceDigest: string;
}) =>
  (
    await apiClient.post<AccountingOperationalException>(
      `/api/v1/accounting/operational-exceptions/${id}/resolution`,
      {
        expected_version: expectedVersion,
        disposition,
        resolution,
        evidence_digest: digest,
      },
    )
  ).data;
export const createAccountingJournal = async (data: Record<string, unknown>) =>
  (await apiClient.post<AccountingJournal>("/api/v1/accounting/journals", data))
    .data;
export const prepareAccountingJournal = async (value: AccountingJournal) =>
  (
    await apiClient.post<AccountingJournal>(
      `/api/v1/accounting/journals/${value.id}/prepare`,
      { expected_version: value.version },
    )
  ).data;
export const approveAccountingJournal = async (
  value: AccountingJournal,
  evidenceDigest: string,
  reason: string,
) =>
  (
    await apiClient.post<AccountingJournal>(
      `/api/v1/accounting/journals/${value.id}/approve`,
      {
        expected_version: value.version,
        evidence_digest: evidenceDigest,
        reason,
      },
    )
  ).data;
export const postAccountingJournal = async (value: AccountingJournal) =>
  (
    await apiClient.post<AccountingJournal>(
      `/api/v1/accounting/journals/${value.id}/post`,
      { expected_version: value.version },
    )
  ).data;
export const createAccountingOperation = async (
  data: Record<string, unknown>,
) =>
  (
    await apiClient.post<AccountingOperation>(
      "/api/v1/accounting/operations",
      data,
    )
  ).data;

export async function evidenceDigest(value: string): Promise<string> {
  const bytes = new TextEncoder().encode(value);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest))
    .map((byte) => byte.toString(16).padStart(2, "0"))
    .join("");
}
