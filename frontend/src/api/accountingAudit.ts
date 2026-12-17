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

export interface AccountingAuditExportChunk {
  chunk_index: number;
  period_start: string;
  period_end: string;
  row_count: number;
  page_evidence_digests: string[];
  entries: AccountingAuditEntry[];
  evidence_digest: string;
}

export interface AccountingAuditHistoryExport {
  format: "accounting-audit-history-json-v2";
  generated_at: string;
  company_id: string;
  period_start: string;
  period_end: string;
  row_count: number;
  chunk_count: number;
  complete: true;
  chunks: AccountingAuditExportChunk[];
  evidence_digest: string;
}

export interface AccountingAuditCursor {
  beforeAt: string;
  beforeId: string;
}

const PAGE_SIZE = 100;
const ROWS_PER_EXPORT_CHUNK = 1000;
const MAX_EXPORT_PAGES = 500;
const MAX_WINDOW_MILLISECONDS = 366 * 24 * 60 * 60 * 1000;

function canonicalValue(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(canonicalValue);
  if (value !== null && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value as Record<string, unknown>)
        .sort(([left], [right]) => left.localeCompare(right))
        .map(([key, child]) => [key, canonicalValue(child)]),
    );
  }
  return value;
}

async function evidenceDigest(value: unknown): Promise<string> {
  const bytes = new TextEncoder().encode(JSON.stringify(canonicalValue(value)));
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

function exportWindows(startAt: string, endAt: string): Array<[string, string]> {
  const start = Date.parse(startAt);
  const end = Date.parse(endAt);
  if (!Number.isFinite(start) || !Number.isFinite(end) || start >= end) {
    throw new Error("Accounting audit export period is invalid.");
  }
  const windows: Array<[string, string]> = [];
  for (let cursor = start; cursor < end; ) {
    const next = Math.min(end, cursor + MAX_WINDOW_MILLISECONDS);
    windows.push([new Date(cursor).toISOString(), new Date(next).toISOString()]);
    cursor = next;
  }
  return windows;
}

export async function getAccountingAudit(
  startAt: string,
  endAt: string,
  cursor?: AccountingAuditCursor,
): Promise<AccountingAuditPage> {
  return (
    await apiClient.get<AccountingAuditPage>("/api/v1/accounting/audit", {
      params: {
        start_at: startAt,
        end_at: endAt,
        before_at: cursor?.beforeAt,
        before_id: cursor?.beforeId,
        limit: PAGE_SIZE,
      },
    })
  ).data;
}

/**
 * Builds a complete, bounded browser export from server-sealed audit pages.
 * Each query remains inside the server's 366-day window and every 1,000-row
 * chunk binds the exact page evidence digests. The function fails explicitly
 * at its safety bound instead of returning a truncated history.
 */
export async function exportAccountingAuditHistory(
  startAt: string,
  endAt: string,
  companyId: string,
): Promise<AccountingAuditHistoryExport> {
  if (!companyId.trim()) throw new Error("An active company is required for audit export.");
  const chunks: AccountingAuditExportChunk[] = [];
  const seenIds = new Set<string>();
  let pageCount = 0;

  for (const [windowStart, windowEnd] of exportWindows(startAt, endAt)) {
    let cursor: AccountingAuditCursor | undefined;
    let entries: AccountingAuditEntry[] = [];
    let pageDigests: string[] = [];
    const seenCursors = new Set<string>();

    while (true) {
      if (pageCount >= MAX_EXPORT_PAGES) {
        throw new Error("Accounting audit export exceeds the 50,000-row browser safety bound. Narrow the period and export additional windows.");
      }
      const page = await getAccountingAudit(windowStart, windowEnd, cursor);
      pageCount += 1;
      if (!/^[0-9a-f]{64}$/.test(page.evidence_digest)) {
        throw new Error("Accounting audit page evidence is invalid.");
      }
      if (page.entries.length > PAGE_SIZE) {
        throw new Error("Accounting audit page exceeds the bounded row limit.");
      }
      for (const entry of page.entries) {
        if (seenIds.has(entry.id)) throw new Error("Accounting audit export contains a duplicate record identity.");
        seenIds.add(entry.id);
        entries.push(entry);
      }
      pageDigests.push(page.evidence_digest);

      if (entries.length >= ROWS_PER_EXPORT_CHUNK || (!page.next_before_at && entries.length > 0)) {
        const chunkBody = {
          chunk_index: chunks.length,
          period_start: windowStart,
          period_end: windowEnd,
          row_count: entries.length,
          page_evidence_digests: pageDigests,
          entries,
        };
        chunks.push({ ...chunkBody, evidence_digest: await evidenceDigest(chunkBody) });
        entries = [];
        pageDigests = [];
      }

      if (Boolean(page.next_before_at) !== Boolean(page.next_before_id)) {
        throw new Error("Accounting audit page cursor is incomplete.");
      }
      if (page.next_before_at && page.entries.length !== PAGE_SIZE) {
        throw new Error("Accounting audit page cursor does not bind a full page.");
      }
      if (!page.next_before_at || !page.next_before_id) break;
      const cursorKey = `${page.next_before_at}|${page.next_before_id}`;
      if (seenCursors.has(cursorKey)) throw new Error("Accounting audit page cursor repeated.");
      seenCursors.add(cursorKey);
      cursor = { beforeAt: page.next_before_at, beforeId: page.next_before_id };
    }

    // Preserve an independently sealed empty window so the complete requested
    // time range remains explicit in the manifest.
    if (pageDigests.length > 0) {
      const chunkBody = {
        chunk_index: chunks.length,
        period_start: windowStart,
        period_end: windowEnd,
        row_count: 0,
        page_evidence_digests: pageDigests,
        entries: [] as AccountingAuditEntry[],
      };
      chunks.push({ ...chunkBody, evidence_digest: await evidenceDigest(chunkBody) });
    }
  }

  const manifestBody = {
    format: "accounting-audit-history-json-v2" as const,
    generated_at: new Date().toISOString(),
    company_id: companyId,
    period_start: startAt,
    period_end: endAt,
    row_count: chunks.reduce((total, chunk) => total + chunk.row_count, 0),
    chunk_count: chunks.length,
    complete: true as const,
    chunks,
  };
  return { ...manifestBody, evidence_digest: await evidenceDigest(manifestBody) };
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
