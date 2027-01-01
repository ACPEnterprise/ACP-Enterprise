import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";
import { ArrowUp, History, Settings } from "lucide-react";
import { useHasPermission } from "../auth";
import { Answer } from "../components/lia/Answer";
import { matchingAuthorizedNavigation } from "../components/lia/voiceIntent";
import { getOperatorApiError } from "../api/errors";
import { useAskLia } from "../hooks/useLia";
import { Alert } from "../ui";
import { useLiaScope } from "../hooks/useLiaScope";
import "./LiaRoute.css";
import type {
  LiaContextMetric,
  LiaContextRecord,
  LiaResponse,
  LiaTemporalContext,
} from "../types/lia";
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

export function LiaRoute() {
  const scope = useLiaScope();
  const { search } = useLocation();
  return <Conversation key={scope + search} />;
}

function Conversation() {
  const canAdminister = useHasPermission("COMPANY_ADMINISTER");
  const location = useLocation();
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
  const ask = useAskLia();
  const askError = ask.isError
    ? getOperatorApiError(ask.error, "LIA request")
    : undefined;
  const [question, setQuestion] = useState(() =>
    typeof location.state?.draft === "string" ? location.state.draft.slice(0, 1000) as string : "",
  );
  const [submitted, setSubmitted] = useState("");
  const log = useRef<HTMLDivElement>(null);
  const composer = useRef<HTMLTextAreaElement>(null);
  const menu = useRef<HTMLDetailsElement>(null);
  const [history, setHistory] = useState<
    Array<{ question: string; result: LiaResponse }>
  >([]);
  const [conversationId, setConversationId] = useState<string>();
  const [conversationContext, setConversationContext] = useState<{
    domain?: string;
    entity_id?: string;
    records?: LiaContextRecord[];
    metrics?: LiaContextMetric[];
  }>();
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
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const value = question.trim();
    if (!value || ask.isPending) return;
    const subject = conversationContext ?? context;
    setSubmitted(value);
    setQuestion("");
    ask.mutate(
      {
        question: value,
        conversation_id: conversationId,
        context: subject ? { ...subject, ...continuation } : undefined,
      },
      {
        onSuccess: (result) => {
          preserveContinuation(result, value);
          setSubmitted("");
          const destination = matchingAuthorizedNavigation(value, result.navigation ?? []);
          if (destination) navigate(destination.internal_path);
        },
        onError: () => {
          setSubmitted("");
          setQuestion(value);
        },
      },
    );
  };

  useEffect(() => {
    const last = log.current?.lastElementChild;
    if (last && log.current) log.current.scrollTop = (last as HTMLElement).offsetTop;
    if (!submitted && history.length) composer.current?.focus({ preventScroll: true });
  }, [history.length, submitted]);

  const started = history.length > 0 || Boolean(submitted);
  const empty = !started && !askError && !invalidContext;
  return (
    <div className="lia-chat mx-auto flex max-w-3xl flex-col gap-4">
      <header className="flex items-center justify-between gap-2">
        {!empty && <h1 className="text-2xl font-semibold tracking-tight">Ask LIA</h1>}
        <div className="ml-auto flex items-center gap-1">
          <details ref={menu} className="relative" onBlur={event => {
            if (!event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false;
          }} onKeyDown={event => {
            if (event.key === "Escape" && menu.current) menu.current.open = false;
          }}>
            <summary aria-label="Conversation history" title="Conversation history" className="flex size-10 cursor-pointer list-none items-center justify-center rounded-full hover:bg-surface-muted">
              <History aria-hidden size={19} />
            </summary>
            <div className="absolute right-0 z-10 max-h-64 w-[min(16rem,70vw)] overflow-auto rounded-xl border border-stroke bg-surface p-2 shadow-lg">
              {!history.length && <p className="p-2 text-sm">No questions yet.</p>}
              {history.map(({ question, result }, index) => (
                <button type="button" className="block w-full truncate rounded-lg p-2 text-left text-sm hover:bg-surface-muted"
                  key={result.request_id} onClick={() => {
                    if (menu.current) menu.current.open = false;
                    const turn = log.current?.children[index] as HTMLElement | undefined;
                    turn?.focus();
                    turn?.scrollIntoView?.({ block: "start" });
                  }}>{question}</button>
              ))}
            </div>
          </details>
          {canAdminister && <Link to={{ pathname: "/lia/settings", search: location.search }}
            className="grid size-10 place-items-center rounded-full hover:bg-surface-muted"
            title="LIA settings" aria-label="LIA settings"><Settings aria-hidden size={19} /></Link>}
        </div>
      </header>
      {invalidContext && <Alert variant="warning" title="Record context unavailable">
        LIA did not use the supplied record identifier. Open the record and choose Ask LIA again.
      </Alert>}
      <div ref={log} role="log" aria-label="Conversation" aria-live="polite"
        className={started ? "relative min-h-0 flex-1 space-y-8 overflow-y-auto overscroll-contain pr-1" : "hidden"}>
        {history.map(({question, result}) => (
          <section key={result.request_id} tabIndex={-1} className="space-y-4 focus:outline-none">
            <p className="lia-question">{question}</p>
            <Answer result={result} />
          </section>
        ))}
        {submitted && <section className="space-y-4"><p className="lia-question">{submitted}</p><p role="status">Thinking…</p></section>}
      </div>
      {askError && <Alert variant="danger" title={askError.title}>{askError.message} No answer was inferred.</Alert>}
      <form className={started ? "relative" : "relative my-auto"} onSubmit={submit}>
        {empty && <h1 className="mb-6 text-center text-3xl font-semibold tracking-tight sm:text-4xl">Ask LIA</h1>}
        <textarea ref={composer} id="lia-question" rows={1} maxLength={1000}
          aria-label={history.length ? "Ask a follow-up" : "Ask LIA a question"}
          placeholder={history.length ? "Ask a follow-up" : "Ask LIA a question"}
          value={question} readOnly={ask.isPending} autoComplete="off"
          onChange={event => setQuestion(event.target.value)}
          onKeyDown={event => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              event.currentTarget.form?.requestSubmit();
            }
          }}
          className="block w-full resize-none rounded-3xl border border-stroke py-4 pl-5 pr-16 text-base leading-6"
        />
        <button className="absolute bottom-2 right-2 grid size-10 place-items-center rounded-full bg-action-primary text-white disabled:opacity-50"
          aria-label="Ask" disabled={ask.isPending || !question.trim()} type="submit"><ArrowUp aria-hidden size={20} /></button>
      </form>
    </div>
  );
}
