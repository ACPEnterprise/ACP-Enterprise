import { Fragment } from "react";
import { useNavigate } from "react-router";
import type { LiaFeedbackRating } from "../../api/lia";
import { useLiaFeedback } from "../../hooks/useLia";
import type { LiaResponse } from "../../types/lia";
import { Button } from "../../ui";
import { LiaResponseRenderer } from "./LiaResponseRenderer";

const ownerStatus = (value: string) => {
  const labels: Record<string, string> = {
    ACP_AUTHORITATIVE: "ACP records",
    DERIVED: "Derived from records",
    INCOMPLETE: "Partly answered",
    INSUFFICIENT_EVIDENCE: "Not enough evidence",
    KNOWN: "Answered from records",
    PARTIAL: "Partial evidence",
    POLICY_REQUIRED: "Owner policy needed",
    SOURCE_BACKED: "Source records",
    STALE: "Needs refresh",
    UNAVAILABLE: "Not available",
    UNAUTHORIZED: "Not authorized",
    CONFLICTING: "Conflicting evidence",
    CURRENT_QUERY: "Current records",
    DETERMINISTIC_CAPABLE: "Ready for evidence questions",
    NO_ACCEPTED_EVIDENCE: "No accepted evidence",
    NOT_APPLICABLE: "Not applicable",
    PERSISTED_EVIDENCE: "Saved evidence",
  };
  return labels[value] ?? value.replaceAll("_", " ");
};

const caveats: Partial<Record<LiaResponse["classification"], string>> = {
  INCOMPLETE: "Some records are missing. This answer is partial.",
  STALE: "These records may be out of date.",
  CONFLICTING: "The records disagree. Check the sources before acting.",
  UNAVAILABLE: "The records needed for this answer are unavailable.",
  UNAUTHORIZED: "Your access does not cover these records.",
  POLICY_REQUIRED: "An owner decision is needed before proceeding.",
  EXTERNAL_GATE: "This answer depends on an external confirmation.",
};

// Keep the source response intact. Translate known boilerplate only, so new
// or unfamiliar business restrictions remain visible without guessing.
const businessNotes = new Map([
  ["AI_PROVIDER_NOT_CONFIGURED", ""],
  ["No external provider was invoked.", ""],
  ["No external AI provider was invoked.", ""],
  ["No generative provider was used.", ""],
  ["This deterministic response summarizes current ACP records; no external AI provider was invoked.", ""],
  ["This explanation is deterministic and did not invoke an external generative provider.", ""],
  ["No external AI provider was invoked and no estimate was sent or approved.", "No estimate was sent or approved."],
  ["No broad database search or external AI provider was used.", "Only the selected records were searched."],
  ["No eligible source adapter returned evidence.", "No matching records were available."],
  ["Counts are not a substitute for domain approval, settlement, posting, or payroll authority.", "These counts do not confirm approval, settlement, posting or payroll authorization."],
  ["This deterministic answer uses the best authorized Luminary planning and sealed QuickBooks evidence available to this company.", "This uses available Luminary plans and saved QuickBooks records."],
]);

function limitations(result: LiaResponse) {
  const notes = new Set<string>();
  const warning = caveats[result.classification];
  if (warning) notes.add(warning);
  if (!warning && (result.authority === "PARTIAL" || result.authority === "INSUFFICIENT_EVIDENCE" || result.missing_evidence.length)) {
    notes.add("Some records are missing. This answer is partial.");
  }
  if (result.freshness === "STALE") notes.add("These records may be out of date.");
  for (const text of result.limitations) {
    notes.add(businessNotes.get(text.trim()) ?? text.trim().replaceAll("_", " "));
  }
  return [...notes].filter(Boolean);
}

export function Answer({ result }: { result: LiaResponse }) {
  const navigate = useNavigate();
  const feedback = useLiaFeedback();
  const submitFeedback = (rating: LiaFeedbackRating) => {
    feedback.mutate({ request_id: result.request_id, rating });
  };
  const notes = limitations(result);
  return (
    <article aria-label="LIA answer" className="min-w-0 space-y-3 [overflow-wrap:anywhere]">
      <LiaResponseRenderer text={result.answer} />
      {notes.length > 0 && (
        <ul aria-label="Important limitations" className="space-y-1 border-l-2 border-current pl-3 text-sm">
          {notes.map(note => <li key={note}>{note}</li>)}
        </ul>
      )}
      {result.safe_next_action ? (
        <p className="text-sm text-content-muted">
          Safe next step: {result.safe_next_action}
        </p>
      ) : null}
      {result.navigation.length ? (
        <div className="flex flex-wrap gap-2">
          {result.navigation.map((item) => (
            <Fragment key={`${item.label}:${item.internal_path}`}>
              <Button
                variant="secondary"
                disabled={item.available === false || !item.internal_path || !item.required_permission}
                onClick={() => {
                  if (item.available !== false && item.internal_path && item.required_permission) navigate(item.internal_path);
                }}
              >
                {item.label}
              </Button>
              {(item.available === false || !item.required_permission) && (
                <span className="self-center text-sm text-content-muted">
                  {item.unavailable_reason ?? "Destination authorization metadata is unavailable."}
                </span>
              )}
            </Fragment>
          ))}
        </div>
      ) : null}
      <details className="text-sm text-content-muted">
        <summary className="w-fit cursor-pointer py-2 font-medium">Sources and limitations</summary>
        <p>{ownerStatus(result.classification)} · {ownerStatus(result.authority)} · {new Date(result.as_of).toLocaleString()}</p>
        <ul className="my-2 space-y-2">
          {result.evidence.map(item => (
            <li key={item.evidence_digest}>
              <strong>{item.label}</strong> · {item.count ?? "—"} records · {ownerStatus(item.state ?? "UNKNOWN")} · {ownerStatus(item.authority)} · {ownerStatus(item.freshness)}
            </li>
          ))}
          {result.limitations.filter(item => businessNotes.get(item.trim()) !== "").map(item =>
            <li key={item}>{businessNotes.get(item.trim()) ?? item}</li>)}
          {result.missing_evidence.map(item => <li key={item}>Missing evidence — {item}</li>)}
        </ul>
        <p className="mb-2">Rate this answer. Feedback leaves business records unchanged.</p>
          <div className="flex flex-wrap gap-2">
            {([
              ["HELPFUL", "Helpful"],
              ["NOT_HELPFUL", "Not helpful"],
              ["INCOMPLETE", "Incomplete"],
              ["STALE", "Stale"],
              ["CONFUSING", "Confusing"],
              ["HUMAN_REVIEW", "Needs human review"],
            ] as const).map(([rating, label]) => (
              <Button key={rating} variant="secondary" disabled={feedback.isPending} onClick={() => submitFeedback(rating)}>
                {label}
              </Button>
            ))}
          </div>
          {feedback.isSuccess ? <p className="text-sm text-content-muted">Feedback recorded for quality review.</p> : null}
          {feedback.isError ? <p className="text-sm text-content-muted">Feedback could not be recorded. No business evidence changed.</p> : null}
      </details>
    </article>
  );
}
