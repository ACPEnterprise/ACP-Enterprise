import { apiClient } from "./client";
import type { AccountingJournal } from "./accountingOperations";

export const SOURCE_POSTING_PAIRS = [
  ["invoice", "invoice.issued"],
  ["invoice_manual_payment", "invoice.manual_payment_recorded"],
  ["inventory_material_issue", "inventory.material_issued"],
  ["payroll_commission_earning_authority", "payroll.commission_earning_approved"],
  ["timekeeping_job_labor", "timekeeping.job_work_clock_recorded"],
  ["bill", "accounts_payable.bill_approved"],
  ["accounts_payable_bill_reversal", "accounts_payable.bill_reversed"],
  ["vendor_credit", "accounts_payable.vendor_credit_issued"],
  ["disbursement", "accounts_payable.disbursement_applied"],
  ["accounts_payable_disbursement_reversal", "accounts_payable.disbursement_reversed"],
  ["payment_receipt_capture", "payment.receipt_captured"],
  ["payment_refund", "payment.refund_succeeded"],
  ["payment_settlement", "payment.settlement_received"],
] as const;

export type SourcePostingType = (typeof SOURCE_POSTING_PAIRS)[number][0];
export type SourcePostingEvent = (typeof SOURCE_POSTING_PAIRS)[number][1];
export type PostingSide = "debit" | "credit";

export interface SourcePostingRuleLegInput {
  component: string;
  account_id: string;
  posting_side: PostingSide;
  description: string;
}

export interface SourcePostingRuleCreate {
  rule_version: string;
  source_type: SourcePostingType;
  event_type: SourcePostingEvent;
  currency: string;
  effective_start: string;
  effective_end: string | null;
  decision_evidence_digest: string;
  legs: SourcePostingRuleLegInput[];
}

export interface SourcePostingRule extends SourcePostingRuleCreate {
  id: string;
  company_id: string;
  lifecycle: "draft" | "approved";
  rule_digest: string;
  created_by_user_id: string;
  approved_by_user_id: string | null;
  approved_at: string | null;
  legs: (SourcePostingRuleLegInput & { rule_id: string; company_id: string })[];
}

export interface SourcePostingAuthority {
  source_type: SourcePostingType;
  source_id: string;
  source_event_id: string;
}

export interface SourcePostingReceipt {
  id: string;
  company_id: string;
  branch_id: string;
  source_event_id: string;
  source_type: SourcePostingType;
  source_id: string;
  source_identity: string;
  journal_id: string;
  journal_version: number;
  policy_version: string;
  effective_date: string;
  posted_at: string;
  status: string;
}

export const listSourcePostingRules = async () =>
  (await apiClient.get<SourcePostingRule[]>("/api/v1/accounting/source-posting-rules")).data;

export const createSourcePostingRule = async (data: SourcePostingRuleCreate) =>
  (await apiClient.post<SourcePostingRule>("/api/v1/accounting/source-posting-rules", data)).data;

export const approveSourcePostingRule = async (ruleId: string) =>
  (await apiClient.post<SourcePostingRule>(`/api/v1/accounting/source-posting-rules/${ruleId}/approve`)).data;

export const prepareSourcePosting = async (
  data: SourcePostingAuthority & { period_id: string },
) =>
  (await apiClient.post<AccountingJournal>("/api/v1/accounting/source-postings/prepare", data)).data;

export const getSourcePostingJournal = async (
  data: SourcePostingAuthority & { period_id: string },
) =>
  (await apiClient.get<AccountingJournal>("/api/v1/accounting/source-postings/journal", { params: data })).data;

export const getSourcePostingReceipt = async (data: SourcePostingAuthority) =>
  (
    await apiClient.get<SourcePostingReceipt>(
      "/api/v1/accounting/source-postings/receipt",
      { params: data },
    )
  ).data;

export const approveSourcePosting = async (
  data: SourcePostingAuthority & { journal_id: string; expected_version: number; reason: string },
) =>
  (await apiClient.post<AccountingJournal>("/api/v1/accounting/source-postings/approve", data)).data;

export const finalizeSourcePosting = async (
  data: SourcePostingAuthority & { journal_id: string },
) =>
  (await apiClient.post<SourcePostingReceipt>("/api/v1/accounting/source-postings/finalize", data)).data;
