import { accountingDate } from "../presentation/accountingDate";
import { useState, type FormEvent } from "react";
import { postAccountingJournal, type AccountingJournal } from "../api/accountingOperations";
import {
  SOURCE_POSTING_PAIRS,
  type SourcePostingReceipt,
  type SourcePostingRuleLegInput,
  type SourcePostingType,
} from "../api/accountingSourcePosting";
import { useAuth, useHasPermission } from "../auth";
import { useAccountingAccounts, useAccountingPeriods } from "../hooks/useAccountingOperations";
import { useSourcePostingMutations, useSourcePostingRules } from "../hooks/useAccountingSourcePosting";
import { Alert, Badge, Button, Card, CardContent, CardHeader, CardTitle, Input, Select, Spinner } from "../ui";

const pairFor = (sourceType: SourcePostingType) =>
  SOURCE_POSTING_PAIRS.find(([source]) => source === sourceType)!;
const emptyLeg = (side: "debit" | "credit"): SourcePostingRuleLegInput => ({
  component: "",
  account_id: "",
  posting_side: side,
  description: "",
});

export function AccountingSourcePostingRoute() {
  const { activeCompany, user } = useAuth();
  return <SourcePostingWorkspace key={`${activeCompany?.id}:${user?.id}`} />;
}

function SourcePostingWorkspace() {
  const { activeCompany } = useAuth();
  const today = accountingDate(activeCompany?.timezone);
  const canRead = useHasPermission("COMPANY_ACCOUNTING_READ");
  const canManage = useHasPermission("COMPANY_ACCOUNTING_PERIOD_MANAGE");
  const canPrepare = useHasPermission("COMPANY_ACCOUNTING_JOURNAL_PREPARE");
  const canApprove = useHasPermission("COMPANY_ACCOUNTING_FINANCE_APPROVE");
  const canPost = useHasPermission("COMPANY_ACCOUNTING_JOURNAL_POST");
  const rules = useSourcePostingRules();
  const accounts = useAccountingAccounts();
  const periods = useAccountingPeriods();
  const actions = useSourcePostingMutations();
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [ruleApproval, setRuleApproval] = useState("");
  const [ruleConfirmed, setRuleConfirmed] = useState(false);
  const [rule, setRule] = useState({
    rule_version: "",
    source_type: "invoice" as SourcePostingType,
    currency: "USD",
    effective_start: today,
    effective_end: "",
    decision_evidence_digest: "",
  });
  const [legs, setLegs] = useState<SourcePostingRuleLegInput[]>([
    emptyLeg("debit"),
    emptyLeg("credit"),
  ]);
  const [authority, setAuthority] = useState({
    source_type: "invoice" as SourcePostingType,
    source_id: "",
    source_event_id: "",
    period_id: "",
  });
  const [authorityConfirmed, setAuthorityConfirmed] = useState(false);
  const [reviewed, setReviewed] = useState(false);
  const [posting, setPosting] = useState(false);
  const [prepared, setPrepared] = useState<AccountingJournal | null>(null);
  const [receipt, setReceipt] = useState<SourcePostingReceipt | null>(null);
  const [approvalReason, setApprovalReason] = useState("");

  if (!canRead) return <Alert variant="danger">Accounting read permission is required.</Alert>;
  if (rules.isPending || accounts.isPending || periods.isPending)
    return <Spinner label="Loading governed source posting" />;

  const updateAuthority = (next: Partial<typeof authority>) => {
    setAuthority((current) => ({ ...current, ...next }));
    setAuthorityConfirmed(false);
    setReviewed(false);
    setApprovalReason("");
    setError("");
    setPrepared(null);
    setReceipt(null);
    setNotice("");
  };
  const fail = (cause: unknown) => {
    setNotice("");
    setError(cause instanceof Error ? cause.message : "The governed action was rejected.");
  };

  const submitRule = async (event: FormEvent) => {
    event.preventDefault();
    setError("");
    try {
      await actions.createRule.mutateAsync({
        ...rule,
        event_type: pairFor(rule.source_type)[1],
        effective_end: rule.effective_end || null,
        legs,
      });
      setNotice("Draft rule created. A distinct finance approver must approve it.");
    } catch (cause) { fail(cause); }
  };

  const busy = posting || actions.prepare.isPending || actions.approve.isPending ||
    actions.readJournal.isPending || actions.readReceipt.isPending || actions.finalize.isPending;
  const identified = authorityConfirmed && authority.source_id && authority.source_event_id && authority.period_id;

  const loadJournal = async (prepare: boolean) => {
    setError("");
    setNotice("");
    setPrepared(null);
    setApprovalReason("");
    setReceipt(null);
    setReviewed(false);
    setAuthorityConfirmed(false);
    try {
      const value = await (prepare ? actions.prepare : actions.readJournal).mutateAsync(authority);
      setPrepared(value);
      setNotice(`Loaded ${value.status} journal for review.`);
    } catch (cause) { fail(cause); }
  };

  const approve = async () => {
    if (prepared?.status !== "prepared" || !reviewed) return;
    setReviewed(false);
    setError("");
    try {
      const value = await actions.approve.mutateAsync({
        source_type: authority.source_type,
        source_id: authority.source_id,
        source_event_id: authority.source_event_id,
        journal_id: prepared.id,
        expected_version: prepared.version,
        reason: approvalReason,
      });
      setPrepared(value);
      setAuthorityConfirmed(false);
      setNotice("Source journal approved. It has not been posted.");
    } catch (cause) { fail(cause); }
  };

  const finalize = async (journal: AccountingJournal) => {
    if (journal.status !== "posted") return;
    setReviewed(false);
    setNotice("");
    setError("");
    try {
      const value = await actions.finalize.mutateAsync({
        source_type: authority.source_type,
        source_id: authority.source_id,
        source_event_id: authority.source_event_id,
        journal_id: journal.id,
      });
      setReceipt(value);
      setNotice("Journal posted and immutable source receipt recorded.");
    } catch {
      setError("Journal posted. Receipt delivery is unconfirmed. Retry the receipt only.");
    }
  };

  const post = async () => {
    if (prepared?.status !== "approved" || !reviewed || busy) return;
    setPosting(true);
    setReviewed(false);
    setNotice("");
    setError("");
    setAuthorityConfirmed(false);
    try {
      const posted = await postAccountingJournal(prepared);
      setPrepared(posted);
      await finalize(posted);
    } catch {
      setPrepared(null);
      setError("Posting outcome unknown. Load the existing journal to verify its status before continuing.");
    } finally {
      setPosting(false);
    }
  };

  return <div className="space-y-6">
    <div><h1 className="text-2xl font-semibold">Governed source posting</h1><p className="text-content-muted">Explicit source facts only. Rule management, finance approval, and journal posting are separate authorities.</p></div>
    {error && <Alert variant="danger">{error}</Alert>}
    {notice && <Alert variant="success">{notice}</Alert>}

    <Card><CardHeader><CardTitle>Approved source rule authority</CardTitle></CardHeader><CardContent className="space-y-4">
      <p className="text-sm text-content-muted">Rules bind an exact source/event pair, component-to-account mapping, effective interval, and decision evidence digest. Creating a rule never posts a transaction.</p>
      {canManage ? <form className="space-y-4" onSubmit={submitRule}>
        <div className="grid gap-3 md:grid-cols-3">
          <label className="text-sm">Rule version<Input required value={rule.rule_version} onChange={(e) => setRule({ ...rule, rule_version: e.target.value })} /></label>
          <label className="text-sm">Source/event pair<Select value={rule.source_type} onChange={(e) => setRule({ ...rule, source_type: e.target.value as SourcePostingType })}>{SOURCE_POSTING_PAIRS.map(([source, event]) => <option key={source} value={source}>{source} — {event}</option>)}</Select></label>
          <label className="text-sm">Currency<Input required pattern="[A-Z]{3}" maxLength={3} value={rule.currency} onChange={(e) => setRule({ ...rule, currency: e.target.value.toUpperCase() })} /></label>
          <label className="text-sm">Effective start<Input required type="date" value={rule.effective_start} onChange={(e) => setRule({ ...rule, effective_start: e.target.value })} /></label>
          <label className="text-sm">Effective end (exclusive)<Input type="date" value={rule.effective_end} onChange={(e) => setRule({ ...rule, effective_end: e.target.value })} /></label>
          <label className="text-sm">Decision evidence SHA-256<Input required pattern="[0-9a-f]{64}" value={rule.decision_evidence_digest} onChange={(e) => setRule({ ...rule, decision_evidence_digest: e.target.value })} /></label>
        </div>
        {legs.map((leg, index) => <div className="grid gap-3 rounded border p-3 md:grid-cols-4" key={index}>
          <label className="text-sm">Component<Input required value={leg.component} onChange={(e) => setLegs(legs.map((x, i) => i === index ? { ...x, component: e.target.value } : x))} /></label>
          <label className="text-sm">Exact account<Select required value={leg.account_id} onChange={(e) => setLegs(legs.map((x, i) => i === index ? { ...x, account_id: e.target.value } : x))}><option value="">Select account</option>{accounts.data?.filter((a) => a.status === "active").map((a) => <option key={a.id} value={a.id}>{a.code} — {a.name}</option>)}</Select></label>
          <label className="text-sm">Posting side<Select value={leg.posting_side} onChange={(e) => setLegs(legs.map((x, i) => i === index ? { ...x, posting_side: e.target.value as "debit" | "credit" } : x))}><option value="debit">debit</option><option value="credit">credit</option></Select></label>
          <label className="text-sm">Description<Input required value={leg.description} onChange={(e) => setLegs(legs.map((x, i) => i === index ? { ...x, description: e.target.value } : x))} /></label>
        </div>)}
        <div className="flex gap-2"><Button type="button" variant="secondary" onClick={() => setLegs([...legs, emptyLeg("debit")])}>Add component</Button><Button type="submit" disabled={actions.createRule.isPending}>Create draft rule</Button></div>
      </form> : <Alert variant="warning">Period-management authority is required to create draft rules.</Alert>}

      <div className="space-y-2"><h2 className="font-semibold">Rule status</h2>{rules.data?.map((item) => <div key={item.id} className="rounded border p-3 text-sm"><div className="flex flex-wrap items-center gap-2"><strong>{item.rule_version}</strong><Badge>{item.lifecycle}</Badge><span>{item.source_type} / {item.event_type}</span></div><p>{item.effective_start} through {item.effective_end ?? "open ended"} · {item.currency}</p><code className="break-all">Rule {item.rule_digest}</code>{item.lifecycle === "draft" && canApprove && <div className="mt-2 space-y-2"><label className="flex gap-2"><input type="checkbox" checked={ruleApproval === item.id && ruleConfirmed} onChange={(e) => { setRuleApproval(item.id); setRuleConfirmed(e.target.checked); }} />I confirm I am a distinct finance approver and reviewed the exact rule digest.</label><Button disabled={!ruleConfirmed || ruleApproval !== item.id || actions.approveRule.isPending} onClick={async () => { try { await actions.approveRule.mutateAsync(item.id); setRuleConfirmed(false); setNotice("Rule approved by finance authority."); } catch (cause) { fail(cause); } }}>Approve exact rule</Button></div>}</div>)}</div>
    </CardContent></Card>

    <Card><CardHeader><CardTitle>Explicit authoritative source posting</CardTitle></CardHeader><CardContent className="space-y-4">
      <Alert variant="warning">No automatic posting occurs. Changing any source authority field clears confirmation and prepared state.</Alert>
      <fieldset disabled={busy} className="space-y-4">
      <div className="grid gap-3 md:grid-cols-2">
        <label className="text-sm">Source type<Select value={authority.source_type} onChange={(e) => updateAuthority({ source_type: e.target.value as SourcePostingType })}>{SOURCE_POSTING_PAIRS.map(([source, event]) => <option key={source} value={source}>{source} — {event}</option>)}</Select></label>
        <label className="text-sm">Accounting period<Select value={authority.period_id} onChange={(e) => updateAuthority({ period_id: e.target.value })}><option value="">Select period</option>{periods.data?.map((period) => <option key={period.id} value={period.id}>{period.name} ({period.status})</option>)}</Select></label>
        <label className="text-sm">Authoritative source ID<Input value={authority.source_id} onChange={(e) => updateAuthority({ source_id: e.target.value })} /></label>
        <label className="text-sm">Authoritative source event ID<Input value={authority.source_event_id} onChange={(e) => updateAuthority({ source_event_id: e.target.value })} /></label>
      </div>
      <label className="flex gap-2 text-sm"><input type="checkbox" checked={authorityConfirmed} onChange={(e) => setAuthorityConfirmed(e.target.checked)} />I verified this exact source ID, event ID, type, and accounting period.</label>
      <Button type="button" variant="secondary" disabled={!authorityConfirmed || !authority.source_id || !authority.source_event_id || actions.readReceipt.isPending} onClick={async () => { try { const value = await actions.readReceipt.mutateAsync({ source_type: authority.source_type, source_id: authority.source_id, source_event_id: authority.source_event_id }); setReceipt(value); setNotice("Immutable posting receipt loaded."); } catch (cause) { fail(cause); } }}>Read existing receipt</Button>
      <Button type="button" variant="secondary" disabled={!identified} onClick={() => loadJournal(false)}>Load existing journal</Button>
      {canPrepare && (!prepared || prepared.status === "draft") &&
        <Button disabled={!identified} onClick={() => loadJournal(true)}>Prepare selected source fact</Button>}
      {prepared && <div className="rounded border p-3 text-sm">
        <p><strong>Journal {prepared.id}</strong> <Badge>{prepared.status}</Badge> version {prepared.version}</p>
        <p>{prepared.effective_date} · {prepared.currency} · {prepared.total_debits} debit / {prepared.total_credits} credit · rule {prepared.posting_rule_version}</p>
        <table className="w-full text-left">
          <thead><tr><th>Account</th><th>Branch</th><th>Description</th><th>Debit</th><th>Credit</th></tr></thead>
          <tbody>{prepared.lines.map((line) => {
            const account = accounts.data?.find((item) => item.id === line.account_id);
            return <tr key={line.id}>
              <td>{account ? `${account.code} · ${account.name}` : line.account_id}</td>
              <td>{line.branch_id ?? "Company"}</td><td>{line.description}</td>
              <td>{line.debit}</td><td>{line.credit}</td>
            </tr>;
          })}</tbody>
        </table>
        <code className="break-all">{prepared.source_digest}</code>
      </div>}
      {prepared?.status === "prepared" && canApprove && <div className="space-y-2">
        <label>Finance approval reason<Input value={approvalReason} onChange={(e) => { setApprovalReason(e.target.value); setReviewed(false); }} /></label>
        <label><input type="checkbox" checked={reviewed} onChange={(e) => setReviewed(e.target.checked)} />I independently reviewed the prepared journal and source authority.</label>
        <Button disabled={!reviewed || !approvalReason.trim()} onClick={approve}>Approve source journal</Button>
      </div>}
      {prepared?.status === "approved" && canPost && <div className="space-y-2">
        <label><input type="checkbox" checked={reviewed} onChange={(e) => setReviewed(e.target.checked)} />I explicitly authorize posting this exact approved journal and recording its receipt.</label>
        <Button disabled={!reviewed} onClick={post}>Post journal and record receipt</Button>
      </div>}
      {prepared?.status === "posted" && canPost && <div className="space-y-2">
        <label><input type="checkbox" checked={reviewed} onChange={(e) => setReviewed(e.target.checked)} />I verified the posted journal and authorize receipt delivery only.</label>
        <Button disabled={!reviewed} onClick={() => finalize(prepared)}>Record or redeliver receipt only</Button>
      </div>}
      </fieldset>
      {receipt && <Alert variant="success" title="Immutable posting receipt"><p>Status: {receipt.status} · posted {receipt.posted_at}</p><p>Source: {receipt.source_identity}</p><p>Journal: {receipt.journal_id} version {receipt.journal_version} · policy {receipt.policy_version}</p><code className="break-all">Receipt {receipt.id}</code></Alert>}
    </CardContent></Card>
  </div>;
}
