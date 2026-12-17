import { accountingDate, startOfAccountingDay, addCalendarDays } from "../presentation/accountingDate";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  exportAccountingAuditHistory,
  getAccountingAudit,
  type AccountingAuditCursor,
  type AccountingAuditEntry,
} from "../api/accountingAudit";
import { useAuth, useHasPermission } from "../auth";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Input,
  Spinner,
} from "../ui";

function AuditEntry({ entry }: { entry: AccountingAuditEntry }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{entry.action}</CardTitle>
        <CardDescription>
          {new Date(entry.occurred_at).toLocaleString()} · {entry.resource_type}
          {entry.resource_id ? ` ${entry.resource_id}` : ""}
        </CardDescription>
      </CardHeader>
      <CardContent>
        <Badge>{entry.outcome}</Badge>
        <p>Correlation: {entry.correlation_id}</p>
        <p>Evidence: {entry.evidence_digest}</p>
        {entry.journal && (
          <section aria-label="Journal drill-through">
            <h3>Journal {entry.journal.id}</h3>
            <p>
              {entry.journal.status} · {entry.journal.effective_date} · debits {entry.journal.total_debits} / credits {entry.journal.total_credits} {entry.journal.currency}
            </p>
            <ul>
              {entry.journal.lines.map((line) => (
                <li key={line.id}>
                  {line.ordinal}. account {line.account_id}: debit {line.debit}, credit {line.credit} — {line.description}
                </li>
              ))}
            </ul>
          </section>
        )}
        {entry.source && (
          <section aria-label="Source provenance">
            <h3>Source provenance</h3>
            <p>
              {entry.source.source_system} / {entry.source.source_type} / {entry.source.source_identity}
            </p>
            <p>Source digest: {entry.source.source_digest}</p>
            <p>Rule: {entry.source.posting_rule_version}</p>
            {entry.source.receipt_id && <p>Receipt: {entry.source.receipt_id} ({entry.source.receipt_status})</p>}
          </section>
        )}
      </CardContent>
    </Card>
  );
}

export function AccountingAuditRoute() {
  const { activeCompany } = useAuth();
  const canRead = useHasPermission("COMPANY_ACCOUNTING_REPORT_READ");
  const defaultEnd = accountingDate(activeCompany?.timezone);
  const defaultStart = addCalendarDays(defaultEnd, -30);
  const [start, setStart] = useState(defaultStart);
  const [end, setEnd] = useState(defaultEnd);
  const startAt = startOfAccountingDay(start, activeCompany?.timezone);
  const endAt = end ? startOfAccountingDay(addCalendarDays(end, 1), activeCompany?.timezone) : "";
  const validRange = Boolean(startAt && endAt && startAt < endAt);
  const auditScope = `${activeCompany?.id ?? ""}|${startAt}|${endAt}`;
  const [pagination, setPagination] = useState<{
    scope: string;
    cursors: AccountingAuditCursor[];
  }>({ scope: auditScope, cursors: [] });
  const cursorHistory = pagination.scope === auditScope ? pagination.cursors : [];
  const cursor = cursorHistory.at(-1);
  const audit = useQuery({
    queryKey: ["accounting", "audit", activeCompany?.id, startAt, endAt, cursor?.beforeAt ?? null, cursor?.beforeId ?? null],
    queryFn: () => getAccountingAudit(startAt, endAt, cursor),
    enabled: canRead && validRange,
  });
  const [exportState, setExportState] = useState<{ scope: string; message: string } | null>(null);
  const [exportError, setExportError] = useState<{ scope: string; message: string } | null>(null);
  const [exporting, setExporting] = useState(false);

  if (!canRead) return <Alert>Accounting report permission is required.</Alert>;

  async function download() {
    if (!activeCompany?.id) return;
    setExporting(true);
    setExportError(null);
    try {
      const manifest = await exportAccountingAuditHistory(startAt, endAt, activeCompany.id);
      const blob = new Blob([JSON.stringify(manifest, null, 2)], {
        type: "application/json",
      });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `accounting-audit-${start}-${end}.json`;
      anchor.click();
      URL.revokeObjectURL(url);
      setExportState({
        scope: auditScope,
        message: `${manifest.row_count} complete rows in ${manifest.chunk_count} sealed chunks · ${manifest.evidence_digest}`,
      });
    } catch (error) {
      setExportError({
        scope: auditScope,
        message: error instanceof Error ? error.message : "Accounting audit export failed.",
      });
    } finally {
      setExporting(false);
    }
  }

  function nextPage() {
    if (!audit.data?.next_before_at || !audit.data.next_before_id) return;
    setPagination({
      scope: auditScope,
      cursors: [
        ...cursorHistory,
        { beforeAt: audit.data.next_before_at!, beforeId: audit.data.next_before_id! },
      ],
    });
  }

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Accounting audit and source drill-through</CardTitle>
          <CardDescription>
            Read-only native journal, source receipt, and immutable audit evidence. Protected source payloads and credentials are excluded.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <label>Start date<Input type="date" value={start} onChange={(event) => setStart(event.target.value)} /></label>
          <label>End date<Input type="date" value={end} onChange={(event) => setEnd(event.target.value)} /></label>
          <Button disabled={!validRange || !activeCompany?.id || exporting} loading={exporting} onClick={() => void download()}>Export complete paginated JSON manifest</Button>
          {exportState?.scope === auditScope && <p>Export evidence: {exportState.message}</p>}
          {exportError?.scope === auditScope && <Alert variant="danger">{exportError.message} No partial export was downloaded.</Alert>}
        </CardContent>
      </Card>
      {audit.isLoading && <Spinner label="Loading accounting audit evidence" />}
      {audit.isError && <Alert>Accounting audit evidence is unavailable.</Alert>}
      {audit.data && <p>Page evidence: {audit.data.evidence_digest}</p>}
      {audit.data && (
        <nav aria-label="Accounting audit pages" className="flex items-center gap-2">
          <Button
            disabled={cursorHistory.length === 0}
            onClick={() => setPagination({ scope: auditScope, cursors: cursorHistory.slice(0, -1) })}
          >
            Newer records
          </Button>
          <span>Page {cursorHistory.length + 1}</span>
          <Button
            disabled={!audit.data.next_before_at || !audit.data.next_before_id}
            onClick={nextPage}
          >
            Older records
          </Button>
        </nav>
      )}
      {audit.data?.entries.map((entry) => <AuditEntry key={entry.id} entry={entry} />)}
      {audit.data && audit.data.entries.length === 0 && <Alert>No accounting audit records matched this period.</Alert>}
    </div>
  );
}
