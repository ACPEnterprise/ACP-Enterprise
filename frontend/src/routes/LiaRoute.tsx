import { useEffect, useRef, useState, type FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { Bot, ChevronDown, ShieldCheck, Sparkles } from "lucide-react";

import { LiaResponseRenderer } from "../components/lia/LiaResponseRenderer";
import { matchingAuthorizedNavigation } from "../components/lia/voiceIntent";
import { getOperatorApiError } from "../api/errors";
import {
  useAskLia,
  useLiaFoundationReadiness,
  useLiaReadiness,
  useOwnerBriefing,
} from "../hooks/useLia";
import type {
  LiaContextMetric,
  LiaContextRecord,
  LiaResponse,
  LiaTemporalContext,
} from "../types/lia";
import {
  Alert,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Input,
  Spinner,
} from "../ui";

const prompts = [
  "How are we doing?",
  "What is scheduled today?",
  "What changed versus the prior period?",
  "Which Jobs are strongest and which are losing money?",
  "What is driving margin movement?",
  "What needs my attention?",
  "What does Beacon say?",
  "What is Migration blocking?",
  "What invoices remain outstanding?",
  "Where is financial evidence incomplete?",
  "What should I inspect next?",
];

const contextualDomains = new Set([
  "customers",
  "jobs",
  "scheduling",
  "estimates",
  "invoicing",
  "payments",
  "purchasing",
  "inventory",
  "assets",
  "workforce",
  "payroll",
  "dispatch",
  "accounting",
  "business-economics",
  "luminary",
  "beacon",
  "price-book",
  "migration",
]);
const uuidPattern =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

const tone = (classification: LiaResponse["classification"]) =>
  classification === "KNOWN" || classification === "DERIVED"
    ? "success"
    : classification === "UNAUTHORIZED" || classification === "CONFLICTING"
      ? "danger"
      : "warning";

function Answer({ result }: { result: LiaResponse }) {
  const navigate = useNavigate();
  return (
    <article aria-live="polite" className="space-y-4">
      <Alert
        variant={tone(result.classification)}
        title={result.classification.replaceAll("_", " ")}
      >
        <LiaResponseRenderer text={result.answer} />
        <p className="mt-2 text-sm font-semibold">
          Authority: {result.authority.replaceAll("_", " ")} · As of{" "}
          {new Date(result.as_of).toLocaleString()}
        </p>
      </Alert>
      {result.evidence.length ? (
        <Card>
          <CardHeader>
            <CardTitle>Why LIA said this</CardTitle>
            <CardDescription>
              Authorized ACP evidence queried for this answer.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {result.evidence.map((item) => (
              <details
                className="rounded-lg border border-stroke p-3"
                key={item.evidence_digest}
              >
                <summary className="flex cursor-pointer list-none items-center justify-between gap-3 font-medium">
                  <span>{item.label}</span>
                  <span className="text-sm text-content-muted">
                    {item.count ?? "—"} records{" "}
                    <ChevronDown className="ml-1 inline size-4" />
                  </span>
                </summary>
                <p className="mt-2 text-sm text-content-muted">
                  {item.state}. {item.authority.replaceAll("_", " ")} ·{" "}
                  {item.freshness.replaceAll("_", " ")}.
                </p>
              </details>
            ))}
          </CardContent>
        </Card>
      ) : null}
      {result.limitations.length ? (
        <Card>
          <CardHeader>
            <CardTitle>Limits</CardTitle>
          </CardHeader>
          <CardContent>
            <ul className="list-disc space-y-2 pl-5 text-sm text-content-muted">
              {result.limitations.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </CardContent>
        </Card>
      ) : null}
      {result.missing_evidence.length ? (
        <Alert variant="warning" title="Missing evidence">
          {result.missing_evidence.join(" · ")}
        </Alert>
      ) : null}
      {result.estimate_draft ? (
        <Card>
          <CardHeader>
            <CardTitle>Estimate draft</CardTitle>
            <CardDescription>
              {result.estimate_draft.state === "READY_FOR_ESTIMATE_WORKFLOW"
                ? "Prepared from the active native Price Book. Review and save it through Estimates."
                : result.estimate_draft.reason}
            </CardDescription>
          </CardHeader>
          {result.estimate_draft.lines.length ? (
            <CardContent className="space-y-3">
              {result.estimate_draft.lines.map((line) => (
                <div className="rounded-lg border border-stroke p-3" key={line.title}>
                  <div className="flex items-center justify-between gap-3">
                    <strong>{line.title}</strong>
                    <span>{line.quantity} × {line.unit_price} {result.estimate_draft?.currency}</span>
                  </div>
                  {line.description ? <p className="mt-1 text-sm text-content-muted">{line.description}</p> : null}
                  {line.components?.length ? (
                    <ul className="mt-2 list-disc pl-5 text-sm text-content-muted">
                      {line.components.map((component) => <li key={`${line.title}-${component.label}`}>{component.quantity} · {component.label}</li>)}
                    </ul>
                  ) : null}
                </div>
              ))}
              <Button
                variant="secondary"
                onClick={() => {
                  const draft = result.estimate_draft;
                  const params = new URLSearchParams();
                  if (draft?.customer_id) params.set("customerId", draft.customer_id);
                  if (draft?.branch_id) params.set("branchId", draft.branch_id);
                  if (draft?.service_item_id) params.set("serviceItemId", draft.service_item_id);
                  navigate(`/estimates?${params.toString()}`);
                }}
              >
                Open Estimates to edit and save
              </Button>
            </CardContent>
          ) : null}
        </Card>
      ) : null}
      {result.safe_next_action ? (
        <p className="text-sm text-content-muted">
          Safe next step: {result.safe_next_action}
        </p>
      ) : null}
      {result.navigation.length ? (
        <div className="flex flex-wrap gap-2">
          {result.navigation.map((item) => (
            <Button
              variant="secondary"
              key={item.internal_path}
              onClick={() => navigate(item.internal_path)}
            >
              {item.label}
            </Button>
          ))}
        </div>
      ) : null}
    </article>
  );
}

export function LiaRoute() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const contextDomain = searchParams.get("contextDomain");
  const contextId = searchParams.get("contextId");
  const contextRecords: LiaContextRecord[] = searchParams
    .getAll("contextRecord")
    .map((value) => {
      const separator = value.indexOf(":");
      return separator > 0 && uuidPattern.test(value.slice(separator + 1))
        ? {
            entity_type: value.slice(0, separator),
            entity_id: value.slice(separator + 1),
          }
        : null;
    })
    .filter((value): value is LiaContextRecord => Boolean(value));
  const contextMetrics: LiaContextMetric[] = searchParams
    .getAll("contextMetric")
    .map((value) => {
      const [name, metricValue, unit] = value.split(":");
      return name && metricValue !== undefined
        ? { name, value: metricValue, ...(unit ? { unit } : {}) }
        : null;
    })
    .filter((value): value is LiaContextMetric => Boolean(value));
  const validContextId = !contextId || uuidPattern.test(contextId);
  const invalidContext =
    contextDomain !== null &&
    (!contextualDomains.has(contextDomain) || !validContextId);
  const context =
    contextDomain !== null &&
    contextualDomains.has(contextDomain) &&
    validContextId
      ? {
          domain: contextDomain,
          ...(contextId ? { entity_id: contextId } : {}),
          ...(contextRecords.length ? { records: contextRecords } : {}),
          ...(contextMetrics.length ? { metrics: contextMetrics } : {}),
        }
      : undefined;
  const contextLabel = context
    ? {
        customers: "Customer",
        jobs: "Job",
        scheduling: "Scheduling",
        estimates: "Estimate",
        invoicing: "Invoice",
        payments: "Payment",
        purchasing: "Purchasing",
        inventory: "Inventory",
        assets: "Asset",
        workforce: "Employee",
        payroll: "Payroll",
        dispatch: "Dispatch",
        accounting: "Financial Reports",
        "business-economics": "Business Economics",
        luminary: "Luminary",
        beacon: "Beacon",
        "price-book": "Price Book",
        migration: "Migration",
      }[context.domain]
    : undefined;
  const routeContextKey = context
    ? `${context.domain}:${context.entity_id ?? ""}:${contextRecords.map((item) => `${item.entity_type}:${item.entity_id}`).join(",")}`
    : "";
  const readiness = useLiaReadiness();
  const foundation = useLiaFoundationReadiness();
  const briefing = useOwnerBriefing();
  const ask = useAskLia();
  const askError = ask.isError
    ? getOperatorApiError(ask.error, "LIA request")
    : undefined;
  const [question, setQuestion] = useState("");
  const [history, setHistory] = useState<
    Array<{ question: string; result: LiaResponse }>
  >([]);
  const pendingNavigation = useRef<string | undefined>(undefined);
  const [conversationId, setConversationId] = useState<string>();
  const [conversationContext, setConversationContext] = useState<{
    domain?: string;
    entity_id?: string;
    records?: LiaContextRecord[];
    metrics?: LiaContextMetric[];
  }>();
  const [conversationRouteKey, setConversationRouteKey] =
    useState(routeContextKey);
  const [continuation, setContinuation] = useState<{
    authorization_version: number;
    evidence_digest: string;
    as_of: string;
    topic_domains: string[];
    temporal?: LiaTemporalContext | null;
  }>();
  const preserveContinuation = (result: LiaResponse, askedQuestion?: string) => {
    if (askedQuestion && result.answer && result.classification) {
      setHistory((current) => [...current, { question: askedQuestion, result }]);
    }
    setConversationId(result.conversation_id);
    setConversationRouteKey(routeContextKey);
    setConversationContext(
      result.subject_domain
        ? {
            domain: result.subject_domain,
            ...(result.subject_id ? { entity_id: result.subject_id } : {}),
            ...(contextRecords.length ? { records: contextRecords } : {}),
            ...(contextMetrics.length ? { metrics: contextMetrics } : {}),
          }
        : {},
    );
    setContinuation({
      authorization_version: result.authorization_version,
      evidence_digest: result.evidence_digest,
      as_of: result.as_of,
      topic_domains: result.source_systems,
      temporal: result.temporal,
    });
  };
  const conversationMatchesRoute = conversationRouteKey === routeContextKey;
  const activeContext =
    conversationMatchesRoute && conversationContext
      ? conversationContext
      : context;
  const activeConversationId = conversationMatchesRoute
    ? conversationId
    : undefined;
  const activeContinuation = conversationMatchesRoute
    ? continuation
    : undefined;
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const value = question.trim();
    if (!value) return;
    pendingNavigation.current = value;
    ask.mutate(
      {
        question: value,
        conversation_id: activeConversationId,
        context: activeContext
          ? { ...activeContext, ...activeContinuation }
          : undefined,
      },
      { onSuccess: (result) => preserveContinuation(result, value) },
    );
  };
  const askPrompt = (value: string) => {
    setQuestion(value);
    pendingNavigation.current = value;
    ask.mutate(
      {
        question: value,
        conversation_id: activeConversationId,
        context: activeContext
          ? { ...activeContext, ...activeContinuation }
          : undefined,
      },
      { onSuccess: (result) => preserveContinuation(result, value) },
    );
  };
  useEffect(() => {
    if (!ask.data || !pendingNavigation.current) return;
    const destination = matchingAuthorizedNavigation(
      pendingNavigation.current,
      ask.data.navigation,
    );
    pendingNavigation.current = undefined;
    if (destination) navigate(destination.internal_path);
  }, [ask.data, navigate]);
  return (
    <div className="mx-auto max-w-5xl space-y-6 overflow-x-hidden pb-28 sm:pb-12">
      <header className="rounded-2xl bg-gradient-to-br from-action-primary/15 to-surface p-5 sm:p-8">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
          <div className="flex items-start gap-4">
            <div className="rounded-xl bg-action-primary p-3 text-white">
              <Bot aria-hidden className="size-6" />
            </div>
            <div>
              <p className="text-sm font-semibold text-action-primary">
                Governed intelligence
              </p>
              <h1 className="mt-1 text-2xl font-bold sm:text-3xl">Ask LIA</h1>
              <p className="mt-2 max-w-2xl text-content-muted">
                Understand ACP evidence, find what needs attention, and navigate
                to authoritative workflows. LIA explains and proposes—it does
                not silently execute business actions.
              </p>
            </div>
          </div>
          <Button variant="secondary" onClick={() => navigate("/luminary")}>
            Open Luminary evidence
          </Button>
        </div>
      </header>
      <form className="rounded-xl border border-stroke bg-surface p-4 shadow-sm" onSubmit={submit}>
        <label className="mb-2 block text-sm font-semibold" htmlFor="lia-question">
          Ask LIA a question
        </label>
        <div className="flex gap-2">
          <Input
            id="lia-question"
            aria-label="Ask LIA a question"
            autoComplete="off"
            placeholder="Ask about customers, Jobs, Estimates, pricing, or financial readiness…"
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
          />
          <Button disabled={ask.isPending || !question.trim()} type="submit">
            {ask.isPending ? "Checking…" : "Ask"}
          </Button>
        </div>
      </form>
      {readiness.isPending ? (
        <Spinner label="Checking LIA readiness" />
      ) : readiness.isError || !readiness.data ? (
        <Alert variant="danger" title="LIA readiness unavailable">
          <div className="space-y-3">
            <p>No readiness state was inferred.</p>
            <Button
              variant="secondary"
              onClick={() => void readiness.refetch()}
            >
              Retry readiness
            </Button>
          </div>
        </Alert>
      ) : (
        <Alert
          variant={
            readiness.data.provider_state === "AI_PROVIDER_NOT_CONFIGURED"
              ? "warning"
              : "success"
          }
          title={readiness.data.state.replaceAll("_", " ")}
        >
          <span className="inline-flex items-center gap-2">
            <ShieldCheck className="size-4" />
            Deterministic authorized retrieval is ready.{" "}
            {readiness.data.provider_state === "AI_PROVIDER_NOT_CONFIGURED"
              ? "Generative explanations await a separately configured provider."
              : "The configured provider is available."}
          </span>
          <p className="mt-2 text-sm">
            Conversation retention remains{" "}
            {readiness.data.policy_state.replaceAll("_", " ").toLowerCase()}.
          </p>
        </Alert>
      )}
      {context ? (
        <Alert variant="success" title="Entity context ready">
          LIA will retrieve only the server-authorized minimum-necessary{" "}
          {contextLabel} context. The entity identifier does not grant access.
          {contextRecords.length ? (
            <p className="mt-1 text-sm">
              Triggering records carried into this conversation:{" "}
              {contextRecords.length}.
            </p>
          ) : null}
          {contextMetrics.length ? (
            <p className="text-sm">
              Measured context:{" "}
              {contextMetrics.map((item) => item.name).join(", ")}.
            </p>
          ) : null}
        </Alert>
      ) : null}
      {invalidContext ? (
        <Alert variant="warning" title="Record context unavailable">
          This link does not contain a supported safe record context. LIA did
          not use the supplied record identifier; open the authoritative record
          and choose Ask LIA again.
        </Alert>
      ) : null}
      {foundation.data ? (
        <Card>
          <CardHeader>
            <CardTitle>LIA foundation readiness</CardTitle>
            <CardDescription>
              This is a safety and evidence substrate—not a configured AI
              provider.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <dl className="grid gap-3 text-sm sm:grid-cols-3">
              <div>
                <dt className="text-content-muted">Release profile</dt>
                <dd className="font-semibold">
                  {foundation.data.release_profile}
                </dd>
              </div>
              <div>
                <dt className="text-content-muted">Provider</dt>
                <dd className="font-semibold">
                  {foundation.data.provider_state.replaceAll("_", " ")}
                </dd>
              </div>
              <div>
                <dt className="text-content-muted">Autonomous mutation</dt>
                <dd className="font-semibold">
                  {foundation.data.autonomous_mutation ? "Enabled" : "Disabled"}
                </dd>
              </div>
            </dl>
            <div>
              <h2 className="font-semibold">Authorized context sources</h2>
              <ul className="mt-2 grid gap-2 sm:grid-cols-2">
                {Object.entries(foundation.data.source_states).map(
                  ([source, state]) => (
                    <li
                      className="flex justify-between rounded-md border border-stroke p-2 text-sm"
                      key={source}
                    >
                      <span>{source.replaceAll("_", " ")}</span>
                      <strong>{state}</strong>
                    </li>
                  ),
                )}
              </ul>
            </div>
            {foundation.data.blockers.length ? (
              <details>
                <summary className="cursor-pointer font-semibold">
                  Explicit readiness gates
                </summary>
                <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-content-muted">
                  {foundation.data.blockers.map((blocker) => (
                    <li key={blocker}>{blocker}</li>
                  ))}
                </ul>
              </details>
            ) : null}
          </CardContent>
        </Card>
      ) : foundation.isError ? (
        <Alert variant="danger" title="Foundation readiness unavailable">
          No safety readiness was inferred.
        </Alert>
      ) : null}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Sparkles className="size-5" />
            Owner briefing
          </CardTitle>
          <CardDescription>
            Current evidence across the domains you are permitted to read.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {briefing.isPending ? (
            <Spinner label="Preparing briefing" />
          ) : briefing.isError || !briefing.data ? (
            <Alert variant="danger">
              <div className="space-y-3">
                <p>
                  The briefing could not be verified. No summary was fabricated.
                </p>
                <Button
                  variant="secondary"
                  onClick={() => void briefing.refetch()}
                >
                  Retry briefing
                </Button>
              </div>
            </Alert>
          ) : (
            <Answer result={briefing.data} />
          )}
        </CardContent>
      </Card>
      <section>
        <h2 className="mb-3 text-lg font-semibold">Try asking</h2>
        <div className="flex snap-x gap-2 overflow-x-auto pb-2 sm:flex-wrap">
          {prompts.map((prompt) => (
            <Button
              className="shrink-0 snap-start"
              key={prompt}
              variant="secondary"
              onClick={() => askPrompt(prompt)}
            >
              {prompt}
            </Button>
          ))}
        </div>
      </section>
      <Card>
        <CardHeader>
          <CardTitle>Voice features</CardTitle>
          <CardDescription>
            Voice playback and voice conversation are disabled for this release. The reviewed voice implementation is preserved for a future owner-approved improvement.
          </CardDescription>
        </CardHeader>
      </Card>
      {history.length ? (
        <section aria-label="LIA conversation history" className="space-y-4">
          <h2 className="text-lg font-semibold">Conversation</h2>
          {history.map((item, index) => (
            <Card key={`${item.result.request_id}-${index}`}>
              <CardHeader>
                <CardDescription>You asked</CardDescription>
                <CardTitle className="text-base">{item.question}</CardTitle>
              </CardHeader>
              <CardContent><Answer result={item.result} /></CardContent>
            </Card>
          ))}
        </section>
      ) : null}
      {askError ? (
        <Alert variant="danger" title={askError.title}>
          {askError.message} No answer was inferred.
        </Alert>
      ) : null}
    </div>
  );
}
