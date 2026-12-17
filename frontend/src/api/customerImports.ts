import { activeCompanyId, apiClient } from "./client";

export interface CustomerImportBatchResponse {
  batch_id: string;
  status: "staged" | "paused" | "completed" | "failed";
  file_name?: string;
  source_rows: number;
  ready: number;
  duplicates: number;
  held: number;
  rejected: number;
  reused: boolean;
  source_sha256: string;
  mapping_sha256: string;
  file_format: "csv" | "xlsx";
}

export interface CustomerImportAdmissionResponse {
  batch_id: string;
  status: "staged" | "paused" | "completed" | "failed";
  created: number;
  matched: number;
  replayed: number;
  held: number;
  rejected: number;
  processed: number;
}

export async function stageCustomerImport(
  file: File,
  idempotencyKey: string,
  options: {
    provider: string;
    namespace: string;
    mapping: Record<string, string>;
    expectedTenantId?: string;
    branchId?: string;
    signal?: AbortSignal;
  },
): Promise<CustomerImportBatchResponse> {
  const tenantId = activeCompanyId();
  if (!tenantId) throw new Error("Choose an active company before uploading a customer file.");
  if (options.expectedTenantId && options.expectedTenantId !== tenantId) {
    throw new Error("The active company changed. Choose the file again for the current company.");
  }
  const bytes = await file.arrayBuffer();
  if (activeCompanyId() !== tenantId || options.signal?.aborted) {
    throw new Error("The import scope changed. Choose the file again.");
  }
  const response = await apiClient.post<CustomerImportBatchResponse>(
    "/api/v1/customer-import/batches",
    bytes,
    {
      timeout: 300_000,
      headers: {
        "Idempotency-Key": idempotencyKey,
        "X-Customer-Import-Filename": file.name,
        "X-Customer-Import-Provider": options.provider,
        "X-Customer-Import-Namespace": options.namespace,
        "X-Customer-Import-Mapping": JSON.stringify(options.mapping),
        ...(options.branchId ? { "X-Branch-ID": options.branchId } : {}),
        "Content-Type": file.type || (file.name.toLowerCase().endsWith(".xlsx") ? "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" : "text/csv"),
      },
      signal: options.signal,
    },
  );
  return response.data;
}

export async function admitCustomerImport(
  batchId: string,
  expectedTenantId?: string,
  branchId?: string,
): Promise<CustomerImportAdmissionResponse> {
  const tenantId = activeCompanyId();
  if (!tenantId) throw new Error("Choose an active company before admitting customers.");
  if (expectedTenantId && expectedTenantId !== tenantId) {
    throw new Error("The active company changed. Reopen this import from the original company.");
  }
  const response = await apiClient.post<CustomerImportAdmissionResponse>(
    `/api/v1/customer-import/batches/${encodeURIComponent(batchId)}/admit?limit=10000`,
    {},
    {
      timeout: 1_800_000,
      headers: {
        "Content-Type": "application/json",
        ...(branchId ? { "X-Branch-ID": branchId } : {}),
      },
    },
  );
  const receipt = response.data;
  const counts = [receipt.created, receipt.matched, receipt.replayed, receipt.held, receipt.rejected];
  if (receipt.batch_id !== batchId || !["paused", "completed"].includes(receipt.status)
      || !counts.every(value => Number.isSafeInteger(value) && value >= 0)
      || receipt.processed !== counts.reduce((sum, count) => sum + count, 0)) {
    throw new Error("Import receipt does not match the selected batch.");
  }
  return receipt;
}

interface ReviewRow {
  row_number: number;
  source_record_id: string;
  disposition: "held" | "rejected" | "duplicate";
  reason_code: string | null;
  processed: boolean;
}

interface ReviewPage {
  batch_id: string;
  rows: ReviewRow[];
  has_more: boolean;
}

export const importReviewPageSize = 20;

export async function getImportReview(batchId: string, page: number, signal: AbortSignal) {
  const { data } = await apiClient.get<ReviewPage>(
    `/api/v1/customer-import/batches/${encodeURIComponent(batchId)}`,
    {
      signal,
      params: { review_only: true, offset: (page - 1) * importReviewPageSize, limit: importReviewPageSize },
    },
  );
  if (data.batch_id !== batchId || typeof data.has_more !== "boolean"
    || !Array.isArray(data.rows) || data.rows.length > importReviewPageSize
    || !data.rows.every(row => Number.isSafeInteger(row.row_number) && row.row_number > 0
      && typeof row.source_record_id === "string"
      && (row.disposition === "held" || row.disposition === "rejected"
        || (row.disposition === "duplicate" && row.processed === false)))) {
    throw new Error("Import review does not match the selected batch.");
  }
  return data;
}
