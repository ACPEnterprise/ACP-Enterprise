import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { LiaSettingsRoute } from "./LiaSettingsRoute";
import { LiaRoute } from "./LiaRoute";

const state = vi.hoisted(() => ({
  admin: true,
  settingsReads: vi.fn(),
  readinessError: false,
  briefingError: false,
  readinessRefetch: vi.fn(),
  briefingRefetch: vi.fn(),
  askMutate: vi.fn(),
  feedbackMutate: vi.fn(),
  askError: undefined as unknown,
}));

vi.mock("../auth", () => ({
  useAuth: () => ({ user: { id: "operator" } }),
  useHasPermission: (code: string) => state.admin && code === "COMPANY_ADMINISTER",
}));

vi.mock("../hooks/useLia", () => ({
  useLiaReadiness: () => ({
    marker: state.settingsReads("readiness"),
    isPending: false,
    isError: state.readinessError,
    refetch: state.readinessRefetch,
    data: state.readinessError
      ? undefined
      : {
          state: "DETERMINISTIC_CAPABLE",
          provider_state: "AI_PROVIDER_NOT_CONFIGURED",
          policy_state: "POLICY_REQUIRED",
        },
  }),
  useLiaFoundationReadiness: () => ({
    marker: state.settingsReads("foundation"),
    isPending: false,
    isError: false,
    data: {
      foundation_version: "LIA.FOUNDATION.v1",
      release_profile: "LIA.READ_ONLY.v1",
      provider_state: "NOT_CONFIGURED",
      provider_configured: false,
      autonomous_mutation: false,
      production_mutation: false,
      source_states: {
        BEACON_INTELLIGENCE: "READY",
        ECONOMICS_INTELLIGENCE: "PARTIAL",
      },
      tool_count: 6,
      executable_tool_count: 0,
      permission_propagation: "REAUTHORIZE_AND_SCOPE_BEFORE_RETRIEVAL",
      conversation_retention: "NOT_CONFIGURED_NO_DURABLE_TRANSCRIPT",
      evaluation_status: "DETERMINISTIC_HARNESS_AVAILABLE",
      blockers: ["Economics adapter is pending."],
    },
  }),
  useOwnerBriefing: () => ({
    marker: state.settingsReads("briefing"),
    isPending: false,
    isError: state.briefingError,
    refetch: state.briefingRefetch,
    data: state.briefingError
      ? undefined
      : {
          request_id: "request",
          conversation_id: "conversation",
          classification: "KNOWN",
          authority: "ACP_AUTHORITATIVE",
          answer: "Here is current authorized evidence.",
          evidence: [
            {
              domain: "jobs",
              label: "Jobs",
              authority: "AUTHORITATIVE_FACT",
              observed_at: "2026-08-30T00:00:00Z",
              freshness: "CURRENT_QUERY",
              entity_id: null,
              evidence_digest: "digest",
              count: 2,
              state: "ready=2",
            },
          ],
          limitations: ["No external provider was invoked."],
          navigation: [{ label: "Open Jobs", internal_path: "/jobs", required_permission: "COMPANY_JOB_READ" }],
          proposals: [],
          completeness: "COMPLETE_FOR_AUTHORIZED_ADAPTERS",
          freshness: "CURRENT_QUERY",
          provider: "deterministic-acp",
          provider_version: "v1",
          policy_version: "v1",
          evidence_digest: "digest",
          authorization_version: 1,
          company_id: "11111111-1111-4111-8111-111111111111",
          branch_ids: ["22222222-2222-4222-8222-222222222222"],
          subject_domain: null,
          subject_id: null,
          source_systems: ["jobs"],
          missing_evidence: [],
          safe_next_action: "Open Jobs",
          as_of: "2026-08-30T00:00:00Z",
          generated_at: "2026-08-30T00:00:00Z",
        },
  }),
  useAskLia: () => ({
    mutate: state.askMutate,
    isPending: false,
    isError: Boolean(state.askError),
    error: state.askError,
    data: undefined,
  }),
  useLiaFeedback: () => ({
    mutate: state.feedbackMutate,
    isPending: false,
    isSuccess: false,
    isError: false,
  }),
}));

describe("LIA workspace", () => {
  it("keeps even contextual chats free of settings queries and panels", () => {
    state.settingsReads.mockClear();
    render(<MemoryRouter initialEntries={["/lia?contextDomain=luminary&contextMetric=revenue:100:USD"]}><LiaRoute /></MemoryRouter>);
    expect(screen.getByRole("heading", { name: "Ask LIA" })).toBeVisible();
    expect(screen.getByRole("link", { name: "LIA settings" })).toHaveAttribute("href", "/lia/settings?contextDomain=luminary&contextMetric=revenue:100:USD");
    expect(screen.queryByText(/Financial investigation|Try asking|Owner briefing|Voice features|foundation readiness|Question context ready/i)).toBeNull();
    expect(state.settingsReads).not.toHaveBeenCalled();
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "What changed?" } });
    fireEvent.click(screen.getByRole("button", {name: "Ask"}));
    const [request, callbacks] = state.askMutate.mock.calls.at(-1)!;
    expect(request.context.metrics).toEqual([{ name: "revenue", value: "100", unit: "USD" }]);
    act(() => callbacks.onSuccess({
      request_id: "first", conversation_id: "thread", answer: "Revenue rose.",
      classification: "INCOMPLETE", authority: "PARTIAL", source_systems: ["jobs"],
      limitations: ["April is missing.", "AI_PROVIDER_NOT_CONFIGURED"], missing_evidence: ["April sales"],
      evidence: [], navigation: [], as_of: "2026-12-01T00:00:00Z",
    }));
    const turn = screen.getByRole("log").firstElementChild!;
    expect(turn.firstElementChild).toHaveTextContent("What changed?");
    expect(turn.firstElementChild?.nextElementSibling).toBe(screen.getByRole("article"));
    expect(screen.getByText("Revenue rose.")).toBeVisible();
    expect(screen.getByLabelText("Important limitations")).toHaveTextContent("April is missing.");
    expect(screen.queryByText(/AI_PROVIDER_NOT_CONFIGURED/)).toBeNull();
    expect(screen.getByText(/Missing evidence — April sales/)).not.toBeVisible();
    fireEvent.click(screen.getByText("Sources and limitations"));
    expect(screen.getByText(/Missing evidence — April sales/)).toBeVisible();
    expect(screen.getByRole("textbox", {name: "Ask a follow-up"})).toHaveValue("");
    expect(state.settingsReads).not.toHaveBeenCalled();
  });

  it("blocks direct settings access before loading any diagnostics", () => {
    state.admin = false;
    state.settingsReads.mockClear();
    const view = render(<MemoryRouter><LiaSettingsRoute /></MemoryRouter>);
    expect(screen.getByText(/administrator access is required/)).toBeVisible();
    expect(state.settingsReads).not.toHaveBeenCalled();
    view.rerender(<MemoryRouter><LiaRoute /></MemoryRouter>);
    expect(screen.queryByRole("link", { name: "LIA settings" })).toBeNull();
    state.admin = true;
  });

  it("renders truthful provider gating and evidence on phone-sized content", () => {
    render(
      <MemoryRouter>
        <LiaSettingsRoute />
      </MemoryRouter>,
    );
    expect(
      screen.getByRole("heading", { name: "LIA settings" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Generative explanations await/),
    ).toBeInTheDocument();
    expect(screen.getByText("LIA.READ_ONLY.v1")).toBeInTheDocument();
    expect(screen.getByText("Autonomous mutation")).toBeInTheDocument();
    expect(screen.getByText("Disabled")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Sources and limitations"));
    fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
    expect(state.feedbackMutate).toHaveBeenCalledWith({
      request_id: "request",
      rating: "HELPFUL",
    });
    expect(
      screen.getByRole("link", { name: "Ask LIA" }),
    ).toBeInTheDocument();
  });

  it("offers explicit recovery for readiness and briefing failures", () => {
    state.readinessError = true;
    state.briefingError = true;
    render(
      <MemoryRouter>
        <LiaSettingsRoute />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Retry readiness" }));
    fireEvent.click(screen.getByRole("button", { name: "Retry briefing" }));
    expect(state.readinessRefetch).toHaveBeenCalledOnce();
    expect(state.briefingRefetch).toHaveBeenCalledOnce();
    state.readinessError = false;
    state.briefingError = false;
  });

  it("explains a disconnected LIA service without implying a business answer", () => {
    state.askError = new Error("network unavailable");
    render(
      <MemoryRouter>
        <LiaRoute />
      </MemoryRouter>,
    );
    expect(screen.getByText("Unexpected error")).toBeVisible();
    expect(
      screen.getByText(/operation could not be completed.*No answer was inferred/i),
    ).toBeVisible();
    state.askError = undefined;
  });

  it("passes only opaque Customer context for server-side authorization", () => {
    const customerId = "11111111-1111-4111-8111-111111111111";
    render(
      <MemoryRouter
        initialEntries={[
          `/lia?contextDomain=customers&contextId=${customerId}`,
        ]}
      >
        <LiaRoute />
      </MemoryRouter>,
    );
    expect(screen.queryByText(/Question context ready/i)).toBeNull();
    fireEvent.change(screen.getByRole("textbox", { name: "Ask LIA a question" }), {
      target: { value: "What open work exists?" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(state.askMutate).toHaveBeenCalledWith(
      {
        question: "What open work exists?",
        conversation_id: undefined,
        context: { domain: "customers", entity_id: customerId },
      },
      expect.any(Object),
    );
  });

  it("passes only opaque Invoice context for server-side authorization", () => {
    const invoiceId = "7dc24d7f-94cc-4a25-a9b6-5a5e8aa36947";
    render(
      <MemoryRouter
        initialEntries={[
          `/lia?contextDomain=invoicing&contextId=${invoiceId}`,
        ]}
      >
        <LiaRoute />
      </MemoryRouter>,
    );
    fireEvent.change(screen.getByRole("textbox", { name: "Ask LIA a question" }), {
      target: { value: "What is the Invoice state?" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(state.askMutate).toHaveBeenCalledWith(
      {
        question: "What is the Invoice state?",
        conversation_id: undefined,
        context: { domain: "invoicing", entity_id: invoiceId },
      },
      expect.any(Object),
    );
  });

  it("passes screen domain context without inventing an entity identifier", () => {
    render(
      <MemoryRouter initialEntries={["/lia?contextDomain=dispatch"]}>
        <LiaRoute />
      </MemoryRouter>,
    );
    expect(screen.queryByText(/Question context ready/i)).toBeNull();
    fireEvent.change(screen.getByRole("textbox", { name: "Ask LIA a question" }), {
      target: { value: "Who is unassigned?" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(state.askMutate).toHaveBeenLastCalledWith(
      {
        question: "Who is unassigned?",
        conversation_id: undefined,
        context: { domain: "dispatch" },
      },
      expect.any(Object),
    );
  });

  it("fails a malformed record-context link visibly instead of silently dropping it", () => {
    render(
      <MemoryRouter
        initialEntries={["/lia?contextDomain=customers&contextId=not-a-uuid"]}
      >
        <LiaRoute />
      </MemoryRouter>,
    );
    expect(screen.getByText("Record context unavailable")).toBeVisible();
    expect(screen.getByText(/did not use the supplied record identifier/i)).toBeVisible();
  });

  it("preserves a server-resolved Employee referent for payroll follow-up", () => {
    const employeeId = "33333333-3333-4333-8333-333333333333";
    render(
      <MemoryRouter>
        <LiaRoute />
      </MemoryRouter>,
    );
    const input = screen.getByRole("textbox", { name: "Ask LIA a question" });
    fireEvent.change(input, { target: { value: "Show me Lianne Hernandez" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    state.askMutate.mock.calls.at(-1)?.[1].onSuccess({
      conversation_id: "employee-conversation",
      subject_domain: "workforce",
      subject_id: employeeId,
      authorization_version: 12,
      evidence_digest: "a".repeat(64),
      as_of: "2026-09-14T20:00:00Z",
      source_systems: ["workforce"],
    });
    fireEvent.change(input, {
      target: { value: "Why is she blocked for payroll?" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(state.askMutate).toHaveBeenLastCalledWith(
      {
        question: "Why is she blocked for payroll?",
        conversation_id: "employee-conversation",
        context: {
          domain: "workforce",
          entity_id: employeeId,
          authorization_version: 12,
          evidence_digest: "a".repeat(64),
          as_of: "2026-09-14T20:00:00Z",
          topic_domains: ["workforce"],
        },
      },
      expect.any(Object),
    );
  });

  it("uses a server-confirmed topic switch instead of replaying route entity context", () => {
    const customerId = "11111111-1111-4111-8111-111111111111";
    render(
      <MemoryRouter
        initialEntries={[
          `/lia?contextDomain=customers&contextId=${customerId}`,
        ]}
      >
        <LiaRoute />
      </MemoryRouter>,
    );
    const input = screen.getByRole("textbox", { name: "Ask LIA a question" });
    fireEvent.change(input, {
      target: { value: "What is scheduled tomorrow?" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    state.askMutate.mock.calls.at(-1)?.[1].onSuccess({
      conversation_id: "switched-conversation",
      subject_domain: "scheduling",
      subject_id: null,
      authorization_version: 21,
      evidence_digest: "b".repeat(64),
      as_of: "2026-09-16T20:00:00Z",
      source_systems: ["scheduling"],
    });

    fireEvent.change(input, { target: { value: "What about next week?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));

    expect(state.askMutate).toHaveBeenLastCalledWith(
      {
        question: "What about next week?",
        conversation_id: "switched-conversation",
        context: {
          domain: "scheduling",
          authorization_version: 21,
          evidence_digest: "b".repeat(64),
          as_of: "2026-09-16T20:00:00Z",
          topic_domains: ["scheduling"],
        },
      },
      expect.any(Object),
    );
  });

  it("preserves resolved periods for comparison follow-ups", () => {
    render(
      <MemoryRouter>
        <LiaRoute />
      </MemoryRouter>,
    );
    const input = screen.getByRole("textbox", { name: "Ask LIA a question" });
    fireEvent.change(input, { target: { value: "Show me May 2026 P&L" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    state.askMutate.mock.calls.at(-1)?.[1].onSuccess({
      conversation_id: "period-conversation",
      subject_domain: "accounting",
      subject_id: null,
      authorization_version: 31,
      evidence_digest: "c".repeat(64),
      as_of: "2026-09-16T20:00:00Z",
      source_systems: ["accounting"],
      temporal: {
        start_date: "2026-05-01",
        end_date: "2026-05-31",
        as_of: "2026-09-16T20:00:00Z",
        timezone: "America/New_York",
        period_label: "May 2026",
      },
    });

    fireEvent.change(input, { target: { value: "What about June?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));

    expect(state.askMutate).toHaveBeenLastCalledWith(
      {
        question: "What about June?",
        conversation_id: "period-conversation",
        context: expect.objectContaining({
          domain: "accounting",
          temporal: expect.objectContaining({
            start_date: "2026-05-01",
            end_date: "2026-05-31",
            period_label: "May 2026",
          }),
        }),
      },
      expect.any(Object),
    );
  });
  it("preserves a bounded broad evidence set for a cross-domain follow-up", () => {
    const domains = [
      "customers",
      "jobs",
      "scheduling",
      "dispatch",
      "estimates",
      "invoicing",
      "payments",
      "workforce",
      "timekeeping",
    ];
    render(
      <MemoryRouter>
        <LiaRoute />
      </MemoryRouter>,
    );
    const input = screen.getByRole("textbox", { name: "Ask LIA a question" });
    fireEvent.change(input, { target: { value: "Give me the operating picture" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    state.askMutate.mock.calls.at(-1)?.[1].onSuccess({
      conversation_id: "broad-conversation",
      subject_domain: null,
      subject_id: null,
      authorization_version: 41,
      evidence_digest: "d".repeat(64),
      as_of: "2026-09-17T20:00:00Z",
      source_systems: domains,
    });

    fireEvent.change(input, { target: { value: "Why?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));

    expect(state.askMutate).toHaveBeenLastCalledWith(
      {
        question: "Why?",
        conversation_id: "broad-conversation",
        context: {
          authorization_version: 41,
          evidence_digest: "d".repeat(64),
          as_of: "2026-09-17T20:00:00Z",
          topic_domains: domains,
        },
      },
      expect.any(Object),
    );
  });
});
