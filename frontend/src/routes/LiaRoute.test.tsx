import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LiaRoute } from "./LiaRoute";

const state = vi.hoisted(() => ({ askMutate: vi.fn(), askError: undefined as unknown }));

vi.mock("../hooks/useLia", () => ({
  useAskLia: () => ({ mutate: state.askMutate, isPending: false, isError: Boolean(state.askError), error: state.askError }),
  useLiaFeedback: () => ({ mutate: vi.fn(), isPending: false, isSuccess: false, isError: false }),
}));

const response = {
  request_id: "request-1",
  conversation_id: "conversation-1",
  classification: "DERIVED" as const,
  authority: "SOURCE_BACKED" as const,
  answer: "Revenue was calculated from authorized records.",
  structured_result: {
    contract_version: "lia.structured-response.v1",
    blocks: [{
      type: "table" as const,
      title: "Monthly revenue",
      columns: [
        { key: "month", label: "Month", format: "text" as const },
        { key: "amount", label: "Revenue", format: "currency" as const },
      ],
      rows: [{ month: "January", amount: 1200 }],
      totals: { label: "Total", amount: 1200 },
      missing_periods: ["December"],
    }],
  },
  evidence: [{ domain: "accounting", label: "Revenue records", authority: "SOURCE_BACKED", observed_at: "2026-12-30T00:00:00Z", freshness: "CURRENT_QUERY", entity_id: null, evidence_digest: "digest", count: 12, state: "ready" }],
  limitations: ["December is incomplete."],
  navigation: [], proposals: [], completeness: "PARTIAL", freshness: "CURRENT_QUERY", provider: "deterministic-acp", provider_version: "v1", policy_version: "v1", evidence_digest: "digest", authorization_version: 1, company_id: "11111111-1111-4111-8111-111111111111", branch_ids: [], subject_domain: null, subject_id: null, source_systems: ["accounting"], missing_evidence: [], safe_next_action: null, as_of: "2026-12-30T00:00:00Z", generated_at: "2026-12-30T00:00:00Z",
};

describe("LIA conversation workspace", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    state.askError = undefined;
    state.askMutate.mockImplementation((_input, options) => options?.onSuccess?.(response));
  });

  it("contains only the conversation controls on the ordinary route", () => {
    render(<MemoryRouter><LiaRoute /></MemoryRouter>);
    expect(screen.getByRole("heading", { name: "Ask LIA" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Ask LIA a question" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "LIA settings" })).toBeInTheDocument();
    expect(screen.queryByText(/readiness|provider|owner briefing|authorized context sources|voice|suggested questions/i)).not.toBeInTheDocument();
  });

  it("renders the submitted question and answer together without intervening panels", () => {
    render(<MemoryRouter><LiaRoute /></MemoryRouter>);
    const input = screen.getByRole("textbox", { name: "Ask LIA a question" });
    fireEvent.change(input, { target: { value: "How much revenue did we generate each month?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    const article = screen.getByRole("article");
    expect(within(article).getByText("How much revenue did we generate each month?")).toBeInTheDocument();
    expect(within(article).getByText("Revenue was calculated from authorized records.")).toBeInTheDocument();
    expect(within(article).getByRole("region", { name: "Monthly revenue" })).toBeInTheDocument();
    expect(within(article).getByText(/Incomplete periods:.*December/)).toBeInTheDocument();
    expect(screen.queryByText(/LIA foundation readiness|Governed intelligence|Deterministic capable/i)).not.toBeInTheDocument();
  });

  it("keeps source details compact and exposes material limitations in ordinary language", () => {
    render(<MemoryRouter><LiaRoute /></MemoryRouter>);
    fireEvent.change(screen.getByRole("textbox", { name: "Ask LIA a question" }), { target: { value: "What is our revenue?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(screen.getAllByText("December is incomplete.")).toHaveLength(2);
    expect(screen.getByText("Sources and details")).toBeInTheDocument();
    expect(screen.getByText(/Revenue records/)).toBeInTheDocument();
  });

  it("keeps the conversation and structured table reachable at mobile width", () => {
    Object.defineProperty(window, "innerWidth", { value: 390, configurable: true });
    render(<MemoryRouter><LiaRoute /></MemoryRouter>);
    fireEvent.change(screen.getByRole("textbox", { name: "Ask LIA a question" }), { target: { value: "What is our revenue?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(screen.getByRole("main")).toHaveClass("pb-24");
    expect(screen.getByRole("region", { name: "Monthly revenue" }).querySelector("div.overflow-x-auto")).not.toBeNull();
    expect(screen.getByRole("textbox", { name: "Ask a follow-up question" })).toBeVisible();
  });

  it("passes bounded record context without exposing engineering details", () => {
    const customerId = "11111111-1111-4111-8111-111111111111";
    render(<MemoryRouter initialEntries={[`/lia?contextDomain=customers&contextId=${customerId}`]}><LiaRoute /></MemoryRouter>);
    fireEvent.change(screen.getByRole("textbox", { name: "Ask LIA a question" }), { target: { value: "What open work exists?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(state.askMutate).toHaveBeenCalledWith({ question: "What open work exists?", conversation_id: undefined, context: { domain: "customers", entity_id: customerId } }, expect.any(Object));
  });
});
