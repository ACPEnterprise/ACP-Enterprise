import { useNavigate } from "react-router";

import { useHasPermission } from "../auth";
import { useLiaFoundationReadiness, useLiaReadiness, useOwnerBriefing } from "../hooks/useLia";
import { LiaResponseRenderer } from "../components/lia/LiaResponseRenderer";
import { Alert, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, Spinner } from "../ui";

export function LiaDiagnosticsRoute() {
  const navigate = useNavigate();
  const allowed = useHasPermission("COMPANY_EMPLOYEE_OPERATIONS_OWN_LIA_READ");
  const readiness = useLiaReadiness(allowed);
  const foundation = useLiaFoundationReadiness(allowed);
  const briefing = useOwnerBriefing(allowed);
  if (!allowed) return <Alert variant="danger" title="Access restricted">LIA diagnostics require an authorized intelligence permission.</Alert>;
  return (
    <main className="mx-auto max-w-5xl space-y-5 pb-16">
      <div className="flex items-center justify-between gap-4"><div><h1 className="text-2xl font-bold">LIA diagnostics</h1><p className="mt-1 text-content-muted">Authorized technical and evidence details for administrators.</p></div><Button variant="secondary" onClick={() => navigate("/lia")}>Back to Ask LIA</Button></div>
      <Card><CardHeader><CardTitle>Readiness</CardTitle><CardDescription>Provider, policy, retention and deterministic capability state.</CardDescription></CardHeader><CardContent>{readiness.isPending ? <Spinner label="Checking readiness" /> : readiness.data ? <dl className="grid gap-3 text-sm sm:grid-cols-3"><div><dt className="text-content-muted">State</dt><dd className="font-semibold">{readiness.data.state}</dd></div><div><dt className="text-content-muted">Provider</dt><dd className="font-semibold">{readiness.data.provider_state}</dd></div><div><dt className="text-content-muted">Policy</dt><dd className="font-semibold">{readiness.data.policy_state}</dd></div></dl> : <Alert variant="danger">Readiness could not be loaded.</Alert>}</CardContent></Card>
      <Card><CardHeader><CardTitle>Foundation and source diagnostics</CardTitle><CardDescription>Technical details remain available here without interrupting ordinary conversation.</CardDescription></CardHeader><CardContent>{foundation.isPending ? <Spinner label="Checking foundation" /> : foundation.data ? <div className="space-y-4"><dl className="grid gap-3 text-sm sm:grid-cols-3"><div><dt className="text-content-muted">Foundation version</dt><dd className="font-semibold">{foundation.data.foundation_version}</dd></div><div><dt className="text-content-muted">Release profile</dt><dd className="font-semibold">{foundation.data.release_profile}</dd></div><div><dt className="text-content-muted">Provider</dt><dd className="font-semibold">{foundation.data.provider_state}</dd></div></dl><div><h3 className="font-semibold">Authorized context sources</h3><ul className="mt-2 grid gap-2 sm:grid-cols-2">{Object.entries(foundation.data.source_states).map(([source, state]) => <li className="flex justify-between rounded-md border border-stroke p-2 text-sm" key={source}><span>{source}</span><strong>{state}</strong></li>)}</ul></div>{foundation.data.blockers.length ? <details><summary className="cursor-pointer font-semibold">Readiness gates</summary><ul className="mt-2 list-disc space-y-1 pl-5 text-sm">{foundation.data.blockers.map((blocker) => <li key={blocker}>{blocker}</li>)}</ul></details> : null}</div> : <Alert variant="danger">Foundation diagnostics could not be loaded.</Alert>}</CardContent></Card>
      <Card><CardHeader><CardTitle>Owner briefing preview</CardTitle><CardDescription>This is the administrative view of the briefing, not the ordinary conversation.</CardDescription></CardHeader><CardContent>{briefing.isPending ? <Spinner label="Preparing briefing" /> : briefing.data ? <LiaResponseRenderer text={briefing.data.answer} /> : <Alert variant="danger">The briefing could not be verified.</Alert>}</CardContent></Card>
    </main>
  );
}
