import { apiClient } from "./client";

export interface AccountingAuditLine {
  id: string;
  ordinal: number;
  account_id: string;
  branch_id: string | null;
  debit: string;
  credit: string;
  description: string;
}

export interface AccountingAuditJournal {
  id: string;
  status: string;
  effective_date: string;
  currency: string;
  total_debits: string;
  total_credits: string;
  source_system: string;
  source_type: string;
  source_identity: string;
  source_digest: string;
  posting_rule_version: string;
  reversal_of_id: string | null;
  lines: AccountingAuditLine[];
}

export interface AccountingAuditSource {
  source_system: string;
  source_type: string;
  source_identity: string;
  source_digest: string;
  posting_rule_version: string;
  correlation_id: string | null;
  receipt_id: string | null;
  receipt_status: string | null;
  source_event_id: string | null;
  fact_digest: string | null;
}

export interface AccountingAuditEntry {
  id: string;
  occurred_at: string;
  action: string;
  outcome: string;
  actor_user_id: string | null;
  branch_id: string | null;
  resource_type: string;
  resource_id: string | null;
  reason_code: string | null;
  correlation_id: string;
  details: Record<string, unknown>;
  journal: AccountingAuditJournal | null;
  source: AccountingAuditSource | null;
  evidence_digest: string;
}

export interface AccountingAuditPage {
  entries: AccountingAuditEntry[];
  next_before_at: string | null;
  next_before_id: string | null;
  evidence_digest: string;
}

export interface AccountingAuditExport {
  format: "accounting-audit-json-v1";
  generated_at: string;
  period_start: string;
  period_end: string;
  branch_id: string | null;
  row_count: number;
  total_count: number;
  complete: true;
  entries: AccountingAuditEntry[];
  evidence_digest: string;
}

export async function getAccountingAudit(
  startAt: string,
  endAt: string,
): Promise<AccountingAuditPage> {
  return (
    await apiClient.get<AccountingAuditPage>("/api/v1/accounting/audit", {
      params: { start_at: startAt, end_at: endAt, limit: 100 },
    })
  ).data;
}

export async function exportAccountingAudit(
  startAt: string,
  endAt: string,
): Promise<AccountingAuditExport> {
  return (
    await apiClient.get<AccountingAuditExport>(
      "/api/v1/accounting/audit/export",
      { params: { start_at: startAt, end_at: endAt, limit: 1000 } },
    )
  ).data;
}
