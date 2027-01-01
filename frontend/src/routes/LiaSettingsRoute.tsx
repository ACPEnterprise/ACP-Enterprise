import { Link, useNavigate, useSearchParams } from "react-router";
import { ShieldCheck, Sparkles } from "lucide-react";
import { useLiaScope } from "../hooks/useLiaScope";
import { useHasPermission } from "../auth";
import { useLiaFoundationReadiness, useLiaReadiness, useOwnerBriefing } from "../hooks/useLia";
import { Alert, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, Spinner } from "../ui";
import { Answer } from "../components/lia/Answer";

const prompts = [
  "How are we doing?",
  "Why does Luminary show this revenue figure?",
  "Compare the source revenue with my planning revenue.",
  "Which period and accounts were included in the calculation?",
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


export function LiaSettingsRoute() {
  const authorized = useHasPermission("COMPANY_ADMINISTER");
  return authorized ? <Settings /> : <Alert variant="warning">Company administrator access is required.</Alert>;
}

function Settings() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const chat = { pathname: "/lia", search: params.toString() };
  const askPrompt = (draft: string) => navigate(chat, { state: { draft } });
  const scope = useLiaScope();
  const readiness = useLiaReadiness(scope);
  const foundation = useLiaFoundationReadiness(scope);
  const briefing = useOwnerBriefing(true, scope);
  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-bold">LIA settings</h1>
        <Link className="underline" to={chat}>Ask LIA</Link>
      </header>
      <Button variant="secondary" onClick={() => navigate("/luminary")}>Open Luminary evidence</Button>
      {params.get("contextDomain") === "luminary" && params.has("contextMetric") && (
        <Card>
          <CardHeader><CardTitle>Selected assessment values</CardTitle></CardHeader>
          <CardContent>
            <ul>{params.getAll("contextMetric").map((entry, index) => {
              const [name, value, unit] = entry.split(":");
              return name && value ? <li key={index}>{name.replaceAll("_", " ")} · {value} {unit}</li> : null;
            })}</ul>
          </CardContent>
        </Card>
      )}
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
      {foundation.data ? (
        <Card>
          <CardHeader>
            <CardTitle>LIA foundation readiness</CardTitle>
            <CardDescription>
              Review the safety checks and available information sources.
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
    </div>
  );
}
