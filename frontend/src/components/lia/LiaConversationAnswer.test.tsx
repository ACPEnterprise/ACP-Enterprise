import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { LiaConversationAnswer } from "./LiaConversationAnswer";

const feedback = vi.fn();

function LocationProbe() {
  return <span data-testid="current-path">{useLocation().pathname}</span>;
}

vi.mock("../../hooks/useLia", () => ({
  useLiaFeedback: () => ({ mutate: feedback, isPending: false, isSuccess: false, isError: false }),
}));

const response = {
  request_id: "request-1",
  conversation_id: "conversation-1",
  classification: "INCOMPLETE" as const,
  authority: "PARTIAL" as const,
  answer: "Revenue is available for the recorded period.",
  structured_result: { contract_version: "lia.structured-response.v1", blocks: [] },
  response_mode: "NORMAL" as const,
  evidence: [],
  limitations: ["AI_PROVIDER_NOT_CONFIGURED", "April is unavailable."],
  navigation: [{ label: "Open revenue", internal_path: "/accounting", required_permission: "COMPANY_ACCOUNTING_READ", available: true }],
  proposals: [], completeness: "PARTIAL", freshness: "CURRENT_QUERY", provider: "deterministic-acp", provider_version: "v1", policy_version: "v1", evidence_digest: "digest", authorization_version: 1, company_id: "company", branch_ids: [], subject_domain: null, subject_id: null, source_systems: ["accounting"], missing_evidence: ["April revenue"], safe_next_action: "Review the source period.", as_of: "2026-12-30T00:00:00Z", generated_at: "2026-12-30T00:00:00Z",
};

describe("LiaConversationAnswer", () => {
  it("keeps business limitations, safe navigation, and feedback in the ordinary answer", () => {
    render(<MemoryRouter><LiaConversationAnswer result={response} /><LocationProbe /></MemoryRouter>);
    expect(screen.getByText("Revenue is available for the recorded period.")).toBeVisible();
    expect(screen.getByLabelText("Important limitations")).toHaveTextContent("Some records are missing");
    expect(screen.queryByText("AI_PROVIDER_NOT_CONFIGURED")).not.toBeInTheDocument();
    expect(screen.getByText("Safe next step: Review the source period.")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Open revenue" }));
    expect(screen.getByTestId("current-path")).toHaveTextContent("/accounting");
    fireEvent.click(screen.getByText("Sources and details"));
    fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
    expect(feedback).toHaveBeenCalledWith({ request_id: "request-1", rating: "HELPFUL" });
  });

  it("keeps unavailable navigation visibly disabled", () => {
    render(<MemoryRouter><LiaConversationAnswer result={{ ...response, navigation: [{ label: "Open payroll", internal_path: "/payroll", required_permission: null, available: false, unavailable_reason: "Payroll access is not available." }] }} /></MemoryRouter>);
    expect(screen.getByRole("button", { name: "Open payroll" })).toBeDisabled();
    expect(screen.getByText("Payroll access is not available.")).toBeVisible();
  });
});
