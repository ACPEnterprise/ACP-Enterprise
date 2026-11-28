import { apiClient } from "./client";
import type {
  CreateInvoiceInput,
  CreateDirectInvoiceInput,
  Invoice,
  InvoiceMutationInput,
  InvoiceWorkspaceFilters,
  InvoiceWorkspaceItem,
  InvoiceCandidate,
  CustomerBalance,
  ManualPayment,
  ManualPaymentInput,
  ManualPaymentResult,
  ReceivablesSummary,
  RevenueDocument,
  PaymentReceiptDocument,
  PostingPreview,
} from "../types/invoices";

const root = "/api/v1/invoices";

export async function listInvoices(): Promise<Invoice[]> {
  return (await apiClient.get<Invoice[]>(root)).data;
}

export async function getInvoice(id: string): Promise<Invoice> {
  return (await apiClient.get<Invoice>(`${root}/${id}`)).data;
}

export async function getInvoiceWorkspace(
  filters: InvoiceWorkspaceFilters,
): Promise<InvoiceWorkspaceItem[]> {
  return (
    await apiClient.get<InvoiceWorkspaceItem[]>(`${root}/workspace`, {
      params: {
        as_of: filters.asOf,
        state: filters.state,
        query: filters.query || undefined,
        customer_id: filters.customerId || undefined,
        branch_id: filters.branchId || undefined,
        limit: filters.limit ?? 100,
        offset: filters.offset ?? 0,
        aging_bucket: filters.agingBucket || undefined,
      },
    })
  ).data;
}

export async function getReceivablesSummary(
  asOf: string,
  branchId?: string,
): Promise<ReceivablesSummary> {
  return (
    await apiClient.get<ReceivablesSummary>(`${root}/receivables-summary`, {
      params: { as_of: asOf, branch_id: branchId || undefined },
    })
  ).data;
}

export async function getInvoiceCandidates(): Promise<InvoiceCandidate[]> {
  return (
    await apiClient.get<InvoiceCandidate[]>(`${root}/candidates`, {
      params: { limit: 100 },
    })
  ).data;
}

export async function getCustomerBalance(
  customerId: string,
  asOf: string,
): Promise<CustomerBalance> {
  return (
    await apiClient.get<CustomerBalance>(
      `${root}/customers/${customerId}/balance`,
      { params: { as_of: asOf } },
    )
  ).data;
}

export async function getInvoiceOfficeDetail(
  id: string,
  asOf: string,
): Promise<InvoiceWorkspaceItem> {
  return (
    await apiClient.get<InvoiceWorkspaceItem>(`${root}/${id}/office-detail`, {
      params: { as_of: asOf },
    })
  ).data;
}

export async function createInvoice(
  input: CreateInvoiceInput,
): Promise<Invoice> {
  return (await apiClient.post<Invoice>(root, input)).data;
}

export async function createDirectInvoice(
  input: CreateDirectInvoiceInput,
): Promise<Invoice> {
  return (await apiClient.post<Invoice>(`${root}/direct`, input)).data;
}

export async function getRevenueDocument(id: string): Promise<RevenueDocument> {
  return (
    await apiClient.get<RevenueDocument>(`${root}/${id}/customer-document`)
  ).data;
}

export async function getPostingPreview(id: string): Promise<PostingPreview> {
  return (await apiClient.get<PostingPreview>(`${root}/${id}/posting-preview`))
    .data;
}

export async function issueInvoice(
  id: string,
  input: InvoiceMutationInput,
): Promise<Invoice> {
  return (await apiClient.post<Invoice>(`${root}/${id}/issue`, input)).data;
}

export interface InvoiceAmountMutationInput extends InvoiceMutationInput {
  amount: string;
  reason_code: string;
}

export async function creditInvoice(
  id: string,
  input: InvoiceAmountMutationInput,
): Promise<Invoice> {
  return (await apiClient.post<Invoice>(`${root}/${id}/credits`, input)).data;
}

export async function writeOffInvoice(
  id: string,
  input: InvoiceAmountMutationInput,
): Promise<Invoice> {
  return (await apiClient.post<Invoice>(`${root}/${id}/write-offs`, input))
    .data;
}

export async function voidInvoice(
  id: string,
  input: InvoiceMutationInput,
): Promise<Invoice> {
  return (await apiClient.post<Invoice>(`${root}/${id}/void`, input)).data;
}

export async function recordManualPayment(
  id: string,
  input: ManualPaymentInput,
): Promise<ManualPaymentResult> {
  return (
    await apiClient.post<ManualPaymentResult>(
      `${root}/${id}/manual-payments`,
      input,
    )
  ).data;
}

export async function getManualPaymentHistory(
  id: string,
): Promise<ManualPayment[]> {
  return (await apiClient.get<ManualPayment[]>(`${root}/${id}/manual-payments`))
    .data;
}

export async function getPaymentReceiptDocument(
  invoiceId: string,
  paymentId: string,
): Promise<PaymentReceiptDocument> {
  return (
    await apiClient.get<PaymentReceiptDocument>(
      `${root}/${invoiceId}/manual-payments/${paymentId}/customer-receipt`,
    )
  ).data;
}
