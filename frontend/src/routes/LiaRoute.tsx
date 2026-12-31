import { useState, type FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { Bot, Settings2 } from "lucide-react";

import { getOperatorApiError } from "../api/errors";
import { LiaResponseRenderer, LiaStructuredResponseRenderer } from "../components/lia/LiaResponseRenderer";
import { useAskLia } from "../hooks/useLia";
import type { LiaContextMetric, LiaContextRecord, LiaResponse, LiaTemporalContext } from "../types/lia";
import { Alert, Button, Input, Spinner } from "../ui";

const contextualDomains = new Set([
  "customers", "jobs", "scheduling", "estimates", "invoicing", "payments", "purchasing",
  "inventory", "assets", "workforce", "payroll", "dispatch", "accounting", "business-economics",
  "luminary", "beacon", "price-book", "migration",
]);
const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

function contextFromSearch(searchParams: URLSearchParams) {
  const domain = searchParams.get("contextDomain");
  const entityId = searchParams.get("contextId");
  const records = searchParams.getAll("contextRecord").map((value): LiaContextRecord | null => {
    const separator = value.indexOf(":");
    return separator > 0 && uuidPattern.test(value.slice(separator + 1))
      ? { entity_type: value.slice(0, separator), entity_id: value.slice(separator + 1) }
      : null;
  }).filter((value): value is LiaContextRecord => Boolean(value));
  const metrics = searchParams.getAll("contextMetric").map((value): LiaContextMetric | null => {
    const [name, metricValue, unit] = value.split(":");
    return name && metricValue !== undefined ? { name, value: metricValue, ...(unit ? { unit } : {}) } : null;
  }).filter((value): value is LiaContextMetric => Boolean(value));
  const valid = !entityId || uuidPattern.test(entityId);
  if (!domain || !contextualDomains.has(domain) || !valid) return undefined;
  return { domain, ...(entityId ? { entity_id: entityId } : {}), ...(records.length ? { records } : {}), ...(metrics.length ? { metrics } : {}) };
}

function Answer({ result }: { result: LiaResponse }) {
  const limitations = result.limitations ?? [];
  const evidence = result.evidence ?? [];
  const materialLimitation = limitations.find((item) => item.trim());
  return (
    <div className="space-y-3" aria-live="polite">
      <div className="text-content">
        <LiaResponseRenderer text={result.answer} />
        {result.structured_result?.blocks.length ? <LiaStructuredResponseRenderer blocks={result.structured_result.blocks} /> : null}
      </div>
      {materialLimitation ? <p className="rounded-lg bg-surface-muted px-3 py-2 text-sm text-content-muted">Note: {materialLimitation}</p> : null}
      <details className="rounded-lg border border-stroke px-3 py-2 text-sm">
        <summary className="cursor-pointer font-medium">Sources and details</summary>
        <div className="mt-3 space-y-3 text-content-muted">
          <p>Based on {result.authority.toLowerCase().replaceAll("_", " ")} information as of {new Date(result.as_of).toLocaleString()}.</p>
          {evidence.length ? <ul className="list-disc space-y-1 pl-5">{evidence.map((item) => <li key={item.evidence_digest}>{item.label}{item.count === null ? "" : ` (${item.count} records)`}</li>)}</ul> : <p>No source records were used for this answer.</p>}
          {limitations.length > 1 ? <ul className="list-disc space-y-1 pl-5">{limitations.slice(1).map((item) => <li key={item}>{item}</li>)}</ul> : null}
        </div>
      </details>
    </div>
  );
}

export function LiaRoute() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const context = contextFromSearch(searchParams);
  const ask = useAskLia();
  const [question, setQuestion] = useState("");
  const [history, setHistory] = useState<Array<{ question: string; result: LiaResponse }>>([]);
  const [conversationId, setConversationId] = useState<string>();
  const [continuation, setContinuation] = useState<{ authorization_version: number; evidence_digest: string; as_of: string; topic_domains: string[]; temporal?: LiaTemporalContext | null }>();
  const askQuestion = (value: string) => {
    const trimmed = value.trim();
    if (!trimmed) return;
    ask.mutate({ question: trimmed, conversation_id: conversationId, context: context ? { ...context, ...continuation } : undefined }, {
      onSuccess: (result) => {
        setHistory((current) => [...current, { question: trimmed, result }]);
        setConversationId(result.conversation_id);
        setContinuation({ authorization_version: result.authorization_version, evidence_digest: result.evidence_digest, as_of: result.as_of, topic_domains: result.source_systems, temporal: result.temporal });
        setQuestion("");
      },
    });
  };
  const submit = (event: FormEvent) => { event.preventDefault(); askQuestion(question); };
  const askError = ask.isError ? getOperatorApiError(ask.error, "LIA request") : undefined;
  return (
    <main className="mx-auto max-w-4xl space-y-5 pb-24 sm:pb-12">
      <header className="flex items-center justify-between gap-4">
        <div className="flex items-center gap-3"><div className="rounded-xl bg-action-primary p-3 text-white"><Bot aria-hidden className="size-5" /></div><h1 className="text-2xl font-bold">Ask LIA</h1></div>
        <Button aria-label="LIA settings" variant="secondary" onClick={() => navigate("/lia/diagnostics")}><Settings2 aria-hidden className="mr-2 size-4" /> Settings</Button>
      </header>
      <form className="rounded-xl border border-stroke bg-surface p-4 shadow-sm" onSubmit={submit}>
        <label className="mb-2 block text-sm font-semibold" htmlFor="lia-question">What would you like to know?</label>
        <div className="flex gap-2"><Input id="lia-question" aria-label="Ask LIA a question" autoComplete="off" placeholder="Ask about your customers, work, finances, or operations…" value={question} onChange={(event) => setQuestion(event.target.value)} /><Button disabled={ask.isPending || !question.trim()} type="submit">{ask.isPending ? "Thinking…" : "Ask"}</Button></div>
      </form>
      {ask.isPending ? <Spinner label="Preparing your answer" /> : null}
      {askError ? <Alert variant="danger" title="LIA could not answer">{askError.message}</Alert> : null}
      <section aria-label="Conversation" className="space-y-5">
        {history.map((item, index) => <article className="space-y-3" key={`${item.result.request_id}-${index}`}><div className="rounded-xl bg-surface-muted px-4 py-3"><p className="text-xs font-semibold uppercase tracking-wide text-content-muted">You</p><p className="mt-1">{item.question}</p></div><div className="rounded-xl border border-stroke bg-surface px-4 py-4 shadow-sm"><p className="mb-3 text-xs font-semibold uppercase tracking-wide text-action-primary">LIA</p><Answer result={item.result} /></div></article>)}
      </section>
      {history.length ? <form className="rounded-xl border border-stroke bg-surface p-4" onSubmit={submit}><label className="mb-2 block text-sm font-semibold" htmlFor="lia-follow-up">Ask a follow-up question</label><div className="flex gap-2"><Input id="lia-follow-up" aria-label="Ask a follow-up question" autoComplete="off" placeholder="Ask a follow-up…" value={question} onChange={(event) => setQuestion(event.target.value)} /><Button disabled={ask.isPending || !question.trim()} type="submit">Ask</Button></div></form> : null}
    </main>
  );
}
