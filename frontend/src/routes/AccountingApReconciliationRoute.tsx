import { accountingDate } from "../presentation/accountingDate";
import { useState } from "react";
import { useAuth, useHasPermission } from "../auth";
import { useAccountingApReconciliation } from "../hooks/useAccountingOperations";
import { Alert, Badge, Card, CardContent, CardHeader, CardTitle, Input, Spinner } from "../ui";

const human = (value: string) => value.replaceAll("_", " ").toLowerCase();
const money = (value: string | null, currency: string | null) =>
  value === null || currency === null ? "Unavailable" : new Intl.NumberFormat(undefined, { style: "currency", currency }).format(Number(value));

export function AccountingApReconciliationRoute() {
  const { activeCompany } = useAuth();
  const today = accountingDate(activeCompany?.timezone);
  const canRead = useHasPermission("COMPANY_ACCOUNTING_READ");
  const canReconcile = useHasPermission("COMPANY_ACCOUNTING_RECONCILE");
  const [asOf, setAsOf] = useState(today);
  const projection = useAccountingApReconciliation(asOf, canRead && canReconcile);
  if (!canRead || !canReconcile) return <Alert variant="danger">Accounting reconciliation permission is required.</Alert>;
  if (projection.isPending) return <Spinner label="Loading native A/P reconciliation" />;
  if (projection.isError || !projection.data) return <Alert variant="danger" title="A/P reconciliation unavailable">No balance or zero variance was inferred. Retry after native accounting evidence is available.</Alert>;
  const value = projection.data;
  const complete = value.state !== "INCOMPLETE_EVIDENCE";
  return <div className="space-y-6">
    <div><h1 className="text-2xl font-semibold">Native A/P reconciliation</h1><p className="text-content-muted">Vendor obligations, credits, applications, and reversals tied to the posted native General Ledger control.</p></div>
    <label className="block max-w-xs text-sm" htmlFor="ap-as-of">As-of date<Input id="ap-as-of" type="date" value={asOf} onChange={(event) => setAsOf(event.target.value)} /></label>
    <Alert variant={value.state === "RECONCILED" ? "success" : "warning"} title={human(value.state)}>{complete ? `Restriction: ${human(value.operational_restriction)}.` : "Balances and variance are withheld until all required evidence is complete."}</Alert>
    <div className="grid gap-4 md:grid-cols-3">
      <Card><CardHeader><CardTitle>Native A/P subledger</CardTitle></CardHeader><CardContent className="text-2xl font-semibold">{money(value.native_subledger_balance, value.currency)}</CardContent></Card>
      <Card><CardHeader><CardTitle>Posted GL control</CardTitle></CardHeader><CardContent className="text-2xl font-semibold">{money(value.native_control_balance, value.currency)}</CardContent></Card>
      <Card><CardHeader><CardTitle>Control variance</CardTitle></CardHeader><CardContent className="text-2xl font-semibold">{money(value.variance, value.currency)}</CardContent></Card>
    </div>
    <Card><CardHeader><CardTitle>Exact scope</CardTitle></CardHeader><CardContent className="space-y-2 text-sm"><p>Company <code>{value.company_id}</code></p><p>Cutoff <strong>{value.as_of}</strong> · Currency <strong>{value.currency ?? "withheld"}</strong></p><p>Branches: {value.included_branch_ids.length ? value.included_branch_ids.map((id) => <Badge key={id}>{id}</Badge>) : "No authorized branch evidence"}</p><p>{value.bill_count} bills · {value.entry_count} A/P entries · {value.application_count} applications · {value.control_line_count} posted control lines</p></CardContent></Card>
    {!!value.evidence_exceptions.length && <Alert variant="danger" title="Incomplete evidence">{value.evidence_exceptions.map(human).join(" · ")}</Alert>}
    <Alert variant="warning" title="Historical source boundary">{value.source_archive.disclosure} Authority: {human(value.source_archive.authority)}. Included in native balance: no.</Alert>
    <Alert variant="warning" title="No external payment action">This read-only projection cannot initiate, approve, or transmit vendor payments. External payment action: no.</Alert>
  </div>;
}
