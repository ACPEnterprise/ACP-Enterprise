import { apiClient } from "./client";

export interface ReportManifest {
  report_name: string;
  definition_version: string;
  company_id: string;
  branch_id: string | null;
  currency: string;
  accounting_basis: string;
  chart_version_id: string;
  chart_version: number;
  accounting_policy_versions: string[];
  timezone: string;
  start_date: string | null;
  as_of_date: string;
  period_id: string | null;
  period_status: string | null;
  ledger_cutoff: string;
  contributing_line_count: number;
  generated_at: string;
  requested_by_user_id: string;
  checksum: string;
}

export interface ReportQuality {
  completeness: string;
  freshness: string;
  reconciliation: string;
  integrity: string;
  review: string;
  variance: string | null;
  source_population_count: number;
  active_exception_count: number;
  latest_source_as_of: string | null;
  control_state?: string | null;
  control_digest?: string | null;
  control_version?: number | null;
}

export interface ReportScope {
  branch_id: string | null;
  scope_label: string;
  includes_company_unassigned: boolean;
}

export interface AccountBalanceRow {
  account_id: string;
  code: string;
  name: string;
  classification: string;
  beginning_balance: string;
  debits: string;
  credits: string;
  ending_balance: string;
  display_balance: string;
}

export interface TrialBalance {
  scope: ReportScope;
  manifest: ReportManifest;
  quality: ReportQuality;
  rows: AccountBalanceRow[];
  total_beginning_balance: string;
  total_debits: string;
  total_credits: string;
  total_ending_balance: string;
}

export interface StatementRow {
  account_id: string;
  code: string;
  name: string;
  classification: string;
  amount: string;
}

export interface BalanceSheet {
  scope: ReportScope;
  manifest: ReportManifest;
  quality: ReportQuality;
  assets: StatementRow[];
  liabilities: StatementRow[];
  equity: StatementRow[];
  total_assets: string;
  total_liabilities: string;
  total_equity: string;
  current_earnings: string;
  liabilities_equity_and_current_earnings: string;
}

export interface IncomeStatement {
  scope: ReportScope;
  manifest: ReportManifest;
  quality: ReportQuality;
  revenue: StatementRow[];
  expenses: StatementRow[];
  total_revenue: string;
  total_expenses: string;
  net_income: string;
}

export interface GeneralLedgerRow {
  line_id: string;
  journal_id: string;
  journal_version: number;
  ordinal: number;
  account_id: string;
  account_code: string;
  account_name: string;
  branch_id: string | null;
  period_id: string;
  period_name: string;
  effective_date: string;
  posted_at: string;
  journal_type: string;
  journal_description: string;
  line_description: string;
  debit: string;
  credit: string;
  running_balance: string;
  prepared_by_user_id: string;
  approved_by_user_id: string;
  source_system: string;
  source_type: string;
  source_identity: string;
  source_digest: string;
  posting_rule_version: string;
  correlation_id: string;
  reversal_of_id: string | null;
  canonical_evidence: Record<string, unknown>;
}

export interface GeneralLedger {
  scope: ReportScope;
  manifest: ReportManifest;
  quality: ReportQuality;
  account_id: string | null;
  beginning_balance: string;
  total_debits: string;
  total_credits: string;
  ending_balance: string;
  rows: GeneralLedgerRow[];
}

export type FinancialReport =
  | TrialBalance
  | BalanceSheet
  | IncomeStatement
  | GeneralLedger;
export type ReportName =
  | "trial-balance"
  | "balance-sheet"
  | "income-statement"
  | "general-ledger";

export interface ReportRequest {
  report: ReportName;
  startDate: string;
  endDate: string;
  branchId?: string;
  accountId?: string;
}

export async function getFinancialReport(
  request: ReportRequest,
): Promise<FinancialReport> {
  const rangeReport =
    request.report === "income-statement" || request.report === "general-ledger";
  const params = {
    ...(rangeReport
      ? { start_date: request.startDate, end_date: request.endDate }
      : { as_of: request.endDate }),
    ...(request.branchId ? { branch_id: request.branchId } : {}),
    ...(request.report === "general-ledger" && request.accountId
      ? { account_id: request.accountId }
      : {}),
  };
  return (
    await apiClient.get<FinancialReport>(
      `/api/v1/accounting/reports/${request.report}`,
      { params },
    )
  ).data;
}

function canonicalize(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(canonicalize);
  if (value !== null && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value as Record<string, unknown>)
        .sort(([left], [right]) => left.localeCompare(right))
        .map(([key, item]) => [key, canonicalize(item)]),
    );
  }
  return value;
}

/**
 * Produce deterministic evidence without parsing decimal strings through
 * JavaScript Number. The report checksum and canonical per-line evidence stay
 * byte-for-byte visible to an independent reviewer.
 */
export function financialReportEvidenceJson(report: FinancialReport): string {
  return `${JSON.stringify(canonicalize(report), null, 2)}\n`;
}
