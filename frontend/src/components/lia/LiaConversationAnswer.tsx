import { Fragment } from "react";
import { useNavigate } from "react-router";

import type { LiaFeedbackRating } from "../../api/lia";
import { useLiaFeedback } from "../../hooks/useLia";
import type { LiaResponse } from "../../types/lia";
import { Button } from "../../ui";
import { LiaResponseRenderer, LiaStructuredResponseRenderer } from "./LiaResponseRenderer";

const classificationNotes: Partial<Record<LiaResponse["classification"], string>> = {
  INCOMPLETE: "Some records are missing, so this answer is partial.",
  STALE: "These records may be out of date.",
  CONFLICTING: "The records disagree. Check the sources before acting.",
  UNAVAILABLE: "The records needed for this answer are unavailable.",
  UNAUTHORIZED: "Your access does not cover the records needed for this answer.",
  POLICY_REQUIRED: "An owner decision is needed before proceeding.",
  EXTERNAL_GATE: "This answer depends on an external confirmation.",
};

const plainLanguageLimitations = new Map([
  ["AI_PROVIDER_NOT_CONFIGURED", ""],
  ["No external provider was invoked.", ""],
  ["No external AI provider was invoked.", ""],
  ["No generative provider was used.", ""],
  ["This deterministic response summarizes current ACP records; no external AI provider was invoked.", ""],
  ["This explanation is deterministic and did not invoke an external generative provider.", ""],
  ["No external AI provider was invoked and no estimate was sent or approved.", "No estimate was sent or approved."],
  ["No broad database search or external AI provider was used.", "Only the selected records were searched."],
  ["Counts are not a substitute for domain approval, settlement, posting, or payroll authority.", "These counts do not confirm approval, settlement, posting, or payroll authorization."],
]);

function ownerLimitations(result: LiaResponse) {
  const notes = new Set<string>();
  const classificationNote = classificationNotes[result.classification];
  if (classificationNote) notes.add(classificationNote);
  if (result.missing_evidence.length && !classificationNote) notes.add("Some records are missing, so this answer is partial.");
  if (result.freshness === "STALE") notes.add("These records may be out of date.");
  for (const limitation of result.limitations) {
    const text = limitation.trim();
    notes.add(plainLanguageLimitations.has(text) ? plainLanguageLimitations.get(text)! : text.replaceAll("_", " "));
  }
  return [...notes].filter(Boolean);
}

const feedbackOptions: ReadonlyArray<readonly [LiaFeedbackRating, string]> = [
  ["HELPFUL", "Helpful"],
  ["NOT_HELPFUL", "Not helpful"],
  ["INCOMPLETE", "Incomplete"],
  ["STALE", "Stale"],
  ["CONFUSING", "Confusing"],
  ["HUMAN_REVIEW", "Needs human review"],
];

export function LiaConversationAnswer({ result }: { result: LiaResponse }) {
  const navigate = useNavigate();
  const feedback = useLiaFeedback();
  const limitations = ownerLimitations(result);
  return (
    <div className="min-w-0 space-y-3 [overflow-wrap:anywhere]" aria-live="polite">
      <LiaResponseRenderer text={result.answer} />
      {result.structured_result?.blocks.length ? <LiaStructuredResponseRenderer blocks={result.structured_result.blocks} /> : null}
      {limitations.length ? <ul aria-label="Important limitations" className="space-y-1 border-l-2 border-current pl-3 text-sm text-content-muted">{limitations.map((item) => <li key={item}>{item}</li>)}</ul> : null}
      {result.safe_next_action ? <p className="text-sm text-content-muted">Safe next step: {result.safe_next_action}</p> : null}
      {result.navigation.length ? (
        <div aria-label="Safe next steps" className="flex flex-wrap gap-2">
          {result.navigation.map((item) => {
            const usable = item.available !== false && Boolean(item.internal_path) && Boolean(item.required_permission);
            return (
              <Fragment key={`${item.label}:${item.internal_path}`}>
                <Button variant="secondary" disabled={!usable} onClick={() => { if (usable) navigate(item.internal_path); }}>{item.label}</Button>
                {!usable ? <span className="self-center text-sm text-content-muted">{item.unavailable_reason ?? "This destination is not available."}</span> : null}
              </Fragment>
            );
          })}
        </div>
      ) : null}
      <details className="rounded-lg border border-stroke px-3 py-2 text-sm">
        <summary className="cursor-pointer font-medium">Sources and details</summary>
        <div className="mt-3 space-y-3 text-content-muted">
          <p>Based on {result.authority.toLowerCase().replaceAll("_", " ")} information as of {new Date(result.as_of).toLocaleString()}.</p>
          {result.evidence.length ? <ul className="list-disc space-y-1 pl-5">{result.evidence.map((item) => <li key={item.evidence_digest}>{item.label}{item.count === null ? "" : ` (${item.count} records)`}</li>)}</ul> : <p>No source records were used for this answer.</p>}
          {limitations.length ? <ul className="list-disc space-y-1 pl-5">{limitations.map((item) => <li key={`detail-${item}`}>{item}</li>)}</ul> : null}
          {result.missing_evidence.length ? <ul className="list-disc space-y-1 pl-5">{result.missing_evidence.map((item) => <li key={item}>Missing evidence — {item}</li>)}</ul> : null}
          <p>Rate this answer. Feedback leaves business records unchanged.</p>
          <div className="flex flex-wrap gap-2">
            {feedbackOptions.map(([rating, label]) => <Button key={rating} variant="secondary" disabled={feedback.isPending} onClick={() => feedback.mutate({ request_id: result.request_id, rating })}>{label}</Button>)}
          </div>
          {feedback.isSuccess ? <p>Feedback recorded for quality review.</p> : null}
          {feedback.isError ? <p>Feedback could not be recorded. No business evidence changed.</p> : null}
        </div>
      </details>
    </div>
  );
}
