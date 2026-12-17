import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useQuery } from "@tanstack/react-query";
import { AccountingAuditRoute } from "./AccountingAuditRoute";

let permitted = true;
vi.mock("../auth", () => ({ useAuth: () => ({ activeCompany: { id: "company-1", timezone: "America/New_York" } }), useHasPermission: () => permitted }));
vi.mock("@tanstack/react-query", () => ({ useQuery: vi.fn() }));

const entry = {
  id: "audit-1",
  occurred_at: "2026-12-16T14:00:00Z",
  action: "accounting.journal.posted",
  outcome: "success",
  actor_user_id: "actor-1",
  branch_id: "branch-1",
  resource_type: "accounting_journal",
  resource_id: "journal-1",
  reason_code: null,
  correlation_id: "correlation-1",
  details: {},
  evidence_digest: "a".repeat(64),
  journal: {
    id: "journal-1",
    status: "posted",
    effective_date: "2026-12-16",
    currency: "USD",
    total_debits: "125.00",
    total_credits: "125.00",
    source_system: "twelvehats",
    source_type: "bill",
    source_identity: "bill-1",
    source_digest: "b".repeat(64),
    posting_rule_version: "ap-v1",
    reversal_of_id: null,
    lines: [
      { id: "line-1", ordinal: 1, account_id: "expense", branch_id: "branch-1", debit: "125.00", credit: "0.00", description: "Source-backed expense" },
      { id: "line-2", ordinal: 2, account_id: "ap", branch_id: "branch-1", debit: "0.00", credit: "125.00", description: "A/P control" },
    ],
  },
  source: {
    source_system: "twelvehats",
    source_type: "bill",
    source_identity: "bill-1",
    source_digest: "b".repeat(64),
    posting_rule_version: "ap-v1",
    correlation_id: "correlation-1",
    receipt_id: "receipt-1",
    receipt_status: "posted",
    source_event_id: "event-1",
    fact_digest: "c".repeat(64),
  },
};

describe("AccountingAuditRoute", () => {
  beforeEach(() => {
    permitted = true;
    vi.mocked(useQuery).mockReturnValue({
      data: { entries: [entry], evidence_digest: "d".repeat(64), next_before_at: null, next_before_id: null },
      isLoading: false,
      isError: false,
    } as never);
  });

  it("requests the entire local audit day and disables incomplete exports", () => {
    render(<AccountingAuditRoute />);
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "2026-03-08" } });
    fireEvent.change(screen.getByLabelText("End date"), { target: { value: "2026-03-08" } });
    expect(useQuery).toHaveBeenLastCalledWith(expect.objectContaining({
      enabled: true,
      queryKey: ["accounting", "audit", "company-1", "2026-03-08T05:00:00.000Z", "2026-03-09T04:00:00.000Z", null, null],
    }));
    fireEvent.change(screen.getByLabelText("End date"), { target: { value: "" } });
    expect(screen.getByRole("button", { name: /Export complete paginated/ })).toBeDisabled();
    expect(useQuery).toHaveBeenLastCalledWith(expect.objectContaining({ enabled: false }));
  });

  it("navigates every cursor page in both directions", () => {
    vi.mocked(useQuery).mockReturnValue({
      data: {
        entries: [entry],
        evidence_digest: "d".repeat(64),
        next_before_at: "2026-12-16T14:00:00Z",
        next_before_id: "audit-1",
      },
      isLoading: false,
      isError: false,
    } as never);

    render(<AccountingAuditRoute />);
    fireEvent.click(screen.getByRole("button", { name: "Older records" }));
    expect(screen.getByText("Page 2")).toBeInTheDocument();
    expect(useQuery).toHaveBeenLastCalledWith(expect.objectContaining({
      queryKey: expect.arrayContaining([
        "2026-12-16T14:00:00Z",
        "audit-1",
      ]),
    }));
    fireEvent.click(screen.getByRole("button", { name: "Newer records" }));
    expect(screen.getByText("Page 1")).toBeInTheDocument();
  });

  it("renders journal, source, receipt, and immutable evidence drill-through", () => {
    render(<AccountingAuditRoute />);
    expect(screen.getByText("accounting.journal.posted")).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Journal journal-1" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/twelvehats \/ bill \/ bill-1/i)).toBeInTheDocument();
    expect(screen.getByText(/Receipt: receipt-1 \(posted\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Page evidence:/i)).toBeInTheDocument();
  });

  it("requires accounting report authority", () => {
    permitted = false;
    render(<AccountingAuditRoute />);
    expect(screen.getByText(/report permission is required/i)).toBeInTheDocument();
  });

  it("never renders protected audit detail payloads or credentials", () => {
    vi.mocked(useQuery).mockReturnValue({
      data: {
        entries: [{
          ...entry,
          details: {
            protected_source_payload: "raw-qbo-payload-must-not-render",
            access_token: "provider-token-must-not-render",
            bank_account_number: "0000111122223333",
          },
        }],
        evidence_digest: "d".repeat(64),
        next_before_at: null,
        next_before_id: null,
      },
      isLoading: false,
      isError: false,
    } as never);

    render(<AccountingAuditRoute />);

    expect(screen.queryByText(/raw-qbo-payload-must-not-render/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/provider-token-must-not-render/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/0000111122223333/i)).not.toBeInTheDocument();
    expect(screen.getByText(/Protected source payloads and credentials are excluded/i)).toBeVisible();
  });
});
