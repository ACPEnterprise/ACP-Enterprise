import { useState } from "react";
import { evidenceDigest } from "../api/accountingOperations";
import { useHasPermission } from "../auth";
import {
  useAccountingExceptionMutations,
  useAccountingIntelligenceEvidence,
  useAccountingOperationalExceptions,
  useAccountingSourcePopulations,
} from "../hooks/useAccountingOperations";
import { Alert, Badge, Button, Card, CardContent, CardHeader, CardTitle, Input, Spinner } from "../ui";

const shortDigest = (value: string) => `${value.slice(0, 12)}…${value.slice(-8)}`;
const label = (value: string) => value.replaceAll("_", " ");

export function AccountingExceptionsRoute() {
  const canRead = useHasPermission("COMPANY_ACCOUNTING_READ");
  const canRecommend = useHasPermission("COMPANY_ACCOUNTING_RECONCILE");
  const canApprove = useHasPermission("COMPANY_ACCOUNTING_FINANCE_APPROVE");
  const populations = useAccountingSourcePopulations();
  const exceptions = useAccountingOperationalExceptions();
  const intelligence = useAccountingIntelligenceEvidence();
  const mutations = useAccountingExceptionMutations();
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [error, setError] = useState("");

  if (!canRead) return <Alert variant="danger">You are not authorized to inspect accounting evidence.</Alert>;
  if (populations.isPending || exceptions.isPending || intelligence.isPending) return <Spinner label="Loading governed accounting evidence" />;
  if (populations.isError || exceptions.isError || intelligence.isError || !intelligence.data)
    return <Alert variant="danger" title="Accounting evidence unavailable">No source status or financial conclusion was inferred. Retry after the authorized evidence service is restored.</Alert>;

  // The recent register is bounded. Include all active cases and their exact
  // source versions even when a newer population has superseded them.
  const evidence = intelligence.data;
  const versions = new Map([
    ...(populations.data ?? []),
    ...(evidence.historical_populations ?? []),
    ...evidence.populations,
  ].map((row) => [row.id, row] as const));
  const cases = new Map(evidence.exceptions.map((row) => [row.id, row]));
  for (const row of exceptions.data ?? []) {
    const active = cases.get(row.id);
    if (!active || active.version < row.version) cases.set(row.id, row);
  }

  const submit = async (id: string, version: number, action: "recommend" | "resolve" | "reject") => {
    const text = drafts[id]?.trim() ?? "";
    if (!text) return setError("A source-backed recommendation or resolution is required.");
    setError("");
    try {
      const digest = await evidenceDigest(text);
      if (action === "recommend") await mutations.recommend.mutateAsync({ id, expectedVersion: version, recommendation: text, evidenceDigest: digest });
      else await mutations.resolve.mutateAsync({ id, expectedVersion: version, disposition: action === "resolve" ? "resolved" : "rejected", resolution: text, evidenceDigest: digest });
      setDrafts((value) => ({ ...value, [id]: "" }));
    } catch {
      setError("The governed exception changed or the action was rejected. Refresh before trying again.");
    }
  };

  return <div className="space-y-6">
    <div><h1 className="text-2xl font-semibold">Accounting source exceptions</h1><p className="text-content-muted">Versioned source populations and bounded discrepancies shared with Beacon, Luminary, and LIA. Recommendations never post accounting entries.</p></div>
    {error && <Alert variant="danger">{error}</Alert>}
    <div className="grid gap-4 md:grid-cols-3">
      <Card><CardHeader><CardTitle>Current populations</CardTitle></CardHeader><CardContent className="text-2xl font-semibold">{intelligence.data.populations.length}</CardContent></Card>
      <Card><CardHeader><CardTitle>Open disclosures</CardTitle></CardHeader><CardContent className="text-2xl font-semibold">{intelligence.data.open_exception_count}</CardContent></Card>
      <Card><CardHeader><CardTitle>Blocking restrictions</CardTitle></CardHeader><CardContent className="text-2xl font-semibold">{intelligence.data.blocking_exception_count}</CardContent></Card>
    </div>
    <Alert variant="warning" title="Governed limitations">{intelligence.data.limitations.join(" · ")}</Alert>
    <Card><CardHeader><CardTitle>Source population versions</CardTitle></CardHeader><CardContent><div className="overflow-x-auto"><table className="w-full min-w-[850px] text-left text-sm"><thead><tr><th>Source / population</th><th>Version</th><th>As of</th><th>Records</th><th>Status</th><th>Manifest evidence</th></tr></thead><tbody>{Array.from(versions.values()).map((row) => <tr className="border-t border-stroke" key={row.id}><td className="py-3"><strong>{row.source_system}</strong><span className="block text-content-muted">{row.population_key}</span></td><td>{row.version}</td><td>{new Date(row.as_of).toLocaleString()}</td><td>{row.record_count.toLocaleString()}</td><td><Badge>{row.status}</Badge></td><td><code title={row.manifest_digest}>{shortDigest(row.manifest_digest)}</code></td></tr>)}</tbody></table></div>{!versions.size && <p>No authorized source population has been sealed.</p>}</CardContent></Card>
    <Card><CardHeader><CardTitle>Exception register</CardTitle></CardHeader><CardContent className="space-y-4">{Array.from(cases.values()).map((row) => {
      const source = versions.get(row.population_id);
      return <section className="rounded-lg border border-stroke p-4" key={row.id}><div className="flex flex-wrap items-start justify-between gap-3"><div><strong>{row.exception_identity}</strong><p className="text-sm text-content-muted">{row.family} · {label(row.classification)} · {row.amount ? `${row.currency} ${row.amount}` : "no asserted amount"}</p></div><div className="flex gap-2"><Badge>{row.severity}</Badge><Badge>{row.status}</Badge><Badge>{label(row.operation_restriction)}</Badge></div></div><div className="mt-3 space-y-1 text-sm">
        <p>{row.description}</p>
        <p>Investigation owner · Intelligence</p>
        <p>Population · {source ? `${source.source_system} / ${source.population_key} · v${source.version} (${source.status})` : row.population_id}</p>
        {row.source_identity && <p>Source record · {row.source_identity}</p>}
        {row.native_identity && <p>Native record · {row.native_identity}</p>}
        {row.period_id && <p>Accounting period · {row.period_id}</p>}
        <details>
          <summary>Evidence digests</summary>
          <div className="break-all">
            <p>Exception · <code>{row.evidence_digest}</code></p>
            {source && <p>Manifest · <code>{source.manifest_digest}</code></p>}
            {source && <p>Population · <code>{source.evidence_digest}</code></p>}
          </div>
        </details>
      </div>{row.recommendation && <Alert className="mt-3" title="Recorded recommendation">{row.recommendation}</Alert>}{row.resolution && <Alert className="mt-3" variant="success" title="Approved disposition">{row.resolution}</Alert>}{!["resolved", "rejected"].includes(row.status) && (canRecommend || canApprove) && <div className="mt-3 space-y-2"><label className="block text-sm" htmlFor={`exception-${row.id}`}>Source-backed rationale</label><Input id={`exception-${row.id}`} value={drafts[row.id] ?? ""} onChange={(event) => setDrafts((value) => ({ ...value, [row.id]: event.target.value }))} /><div className="flex flex-wrap gap-2">{canRecommend && <Button variant="outline" disabled={mutations.recommend.isPending} onClick={() => void submit(row.id, row.version, "recommend")}>Record recommendation</Button>}{canApprove && <><Button disabled={mutations.resolve.isPending} onClick={() => void submit(row.id, row.version, "resolve")}>Approve resolution</Button><Button variant="outline" disabled={mutations.resolve.isPending} onClick={() => void submit(row.id, row.version, "reject")}>Reject recommendation</Button></>}</div></div>}</section>;
    })}{!cases.size && <p>No governed source exceptions are recorded.</p>}</CardContent></Card>
  </div>;
}
