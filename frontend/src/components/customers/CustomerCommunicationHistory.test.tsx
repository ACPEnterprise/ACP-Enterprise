import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import * as communicationsApi from "../../api/communications";
import { CustomerCommunicationHistory } from "./CustomerCommunicationHistory";

vi.mock("../../api/communications");
const scope = vi.hoisted(() => ({ current: "session-a" }));
vi.mock("../../hooks/useCustomerScope", () => ({ useCustomerScope: () => scope.current }));

describe("CustomerCommunicationHistory", () => {
  it("shows scoped delivery evidence without mutation controls", async () => {
    vi.mocked(communicationsApi.listCustomerCommunicationHistory).mockResolvedValue({ items: [{
      id: "communication-1", communication_type: "appointment_reminder",
      channel: "sms", customer_id: "customer-1", contact_id: "contact-1",
      recipient_display: "SMS ending in 0123", state: "failed", retry_count: 2,
      terminal_failure: true, scheduled_at: "2026-08-30T12:00:00Z",
      sent_at: null, failed_at: "2026-08-30T12:05:00Z",
      error_code: "provider_rejected", error_category: "terminal",
      created_at: "2026-08-30T11:59:00Z",
    }] });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><CustomerCommunicationHistory customerId="customer-1" /></QueryClientProvider>);

    expect(await screen.findByText("appointment reminder")).toBeInTheDocument();
    expect(screen.getByText("Needs attention")).toBeInTheDocument();
    expect(screen.getByText(/will not retry automatically/)).toBeInTheDocument();
    expect(screen.getByText(/SMS ending in 0123/)).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(communicationsApi.listCustomerCommunicationHistory).toHaveBeenCalledWith("customer-1", null);
  });

  it("does not reflect protected provider details from a failed history request", async () => {
    vi.mocked(communicationsApi.listCustomerCommunicationHistory).mockRejectedValue({
      isAxiosError: true,
      response: {
        status: 503,
        data: { detail: "/srv/provider/customer-communication-secret-canary" },
      },
    });
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <CustomerCommunicationHistory customerId="customer-1" />
      </QueryClientProvider>,
    );

    expect(
      await screen.findByText("The service could not be reached. Try again."),
    ).toBeVisible();
    expect(screen.queryByText(/communication-secret-canary/)).not.toBeInTheDocument();
    expect(screen.queryByText(/\/srv\/provider/)).not.toBeInTheDocument();
  });

  it("keeps provider acceptance distinct from confirmed delivery and hides private details", async () => {
    vi.mocked(communicationsApi.listCustomerCommunicationHistory).mockResolvedValue({ items: [{
      id: "communication-accepted", communication_type: "technician_en_route",
      channel: "sms", customer_id: "customer-1", contact_id: "contact-1",
      recipient_display: "SMS ending in 0123", state: "accepted", retry_count: 0,
      terminal_failure: false, scheduled_at: "2026-08-30T12:00:00Z",
      sent_at: null, failed_at: null, error_code: "sql-provider-secret-canary",
      error_category: "provider_internal_canary", created_at: "2026-08-30T11:59:00Z",
    }] });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><CustomerCommunicationHistory customerId="customer-1" /></QueryClientProvider>);

    expect(await screen.findByText("Pending delivery")).toBeInTheDocument();
    expect(screen.getByText(/accepted this message/)).toBeInTheDocument();
    expect(screen.queryByText("Delivered")).not.toBeInTheDocument();
    expect(screen.queryByText(/sql-provider-secret-canary/)).not.toBeInTheDocument();
    expect(screen.queryByText(/provider_internal_canary/)).not.toBeInTheDocument();
    expect(screen.queryByText(/\+15555550123/)).not.toBeInTheDocument();
  });

  it("announces loading and shows a truthful empty state", async () => {
    let resolveHistory: (value: []) => void = () => undefined;
    vi.mocked(communicationsApi.listCustomerCommunicationHistory).mockReturnValue(
      new Promise<communicationsApi.CommunicationPage>((resolve) => { resolveHistory = (items) => resolve({ items }); }),
    );
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><CustomerCommunicationHistory customerId="customer-1" /></QueryClientProvider>);

    expect(screen.getByLabelText("Loading communication history")).toBeInTheDocument();
    resolveHistory([]);
    expect(await screen.findByText(/No communication requests appear in the available records.*Earlier Housecall Pro messages may be missing/)).toBeInTheDocument();
  });

  it("shows historical source lineage and unavailable evidence without send controls", async () => {
    vi.mocked(communicationsApi.listCustomerCommunicationHistory).mockResolvedValue({ items: [{
      id: "historical-1", communication_type: "appointment_reminder",
      channel: "sms", customer_id: "customer-1", contact_id: "contact-1",
      recipient_display: "Historical recipient withheld", state: "delivered", retry_count: 0,
      terminal_failure: false, scheduled_at: "2025-01-01T12:00:00Z",
      sent_at: "2025-01-01T12:00:00Z", failed_at: null, error_code: null,
      error_category: null, created_at: "2025-01-01T12:00:00Z",
      authority: "source_backed_history", source_provider: "housecall_pro",
      source_id: "message-100", evidence_digest: null, evidence_state: "unavailable",
    }] });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><CustomerCommunicationHistory customerId="customer-1" /></QueryClientProvider>);

    expect(await screen.findByText("Historical source evidence")).toBeVisible();
    expect(screen.getByText(/Source ID message-100/)).toBeVisible();
    expect(screen.getByText(/No message content was fabricated/)).toBeVisible();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("retries an older page after a withheld page and searches across loaded records", async () => {
    const cursor = { created_at: "2026-01-01T00:00:00.123456Z", id: "last" };
    const row: communicationsApi.CommunicationHistoryItem = {
      id: "one", customer_id: "customer-1", contact_id: "a", channel: "sms",
      communication_type: "appointment_reminder", recipient_display: "***1234",
      state: "accepted", terminal_failure: false, retry_count: 0, sent_at: null,
      failed_at: null, scheduled_at: cursor.created_at, created_at: cursor.created_at,
      error_code: null, error_category: null,
    };
    const read = vi.mocked(communicationsApi.listCustomerCommunicationHistory)
      .mockResolvedValueOnce({ items: [], withheld_count: 3, next_cursor: cursor })
      .mockRejectedValueOnce(new Error("private"))
      .mockResolvedValueOnce({ items: [
        row, { ...row, id: "two", communication_type: "job_complete", state: "delivered" },
        { ...row, id: "three", customer_id: "other", recipient_display: "wrong recipient" },
      ] });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><CustomerCommunicationHistory customerId="customer-1" /></QueryClientProvider>);
    expect(await screen.findByText(/3 withheld/)).toBeVisible();
    expect(screen.queryByText(/No communication requests/)).toBeNull();
    fireEvent.click(screen.getByText("Load older communications"));
    fireEvent.click(await screen.findByText("Reload communication history"));
    expect(await screen.findByText("job complete")).toBeVisible();
    expect(read).toHaveBeenLastCalledWith("customer-1", cursor);
    expect(screen.queryByText(/wrong recipient/)).toBeNull();
    expect(screen.queryByText("Load older communications")).toBeNull();
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "PENDING delivery" } });
    expect(screen.queryByText("job complete")).toBeNull();
    expect(screen.getByText("appointment reminder")).toBeVisible();
  });

  it("clears saved pages when the authorization scope changes", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
    vi.mocked(communicationsApi.listCustomerCommunicationHistory)
      .mockResolvedValueOnce({ items: [], withheld_count: 2 })
      .mockResolvedValueOnce({ items: [] });
    const view = () => <QueryClientProvider client={client}><CustomerCommunicationHistory customerId="customer-1" /></QueryClientProvider>;
    const { rerender } = render(view());
    expect(await screen.findByText(/2 withheld/)).toBeVisible();
    scope.current = "session-b";
    rerender(view());
    expect(screen.queryByText(/2 withheld/)).toBeNull();
    expect(await screen.findByText(/No communication requests/)).toBeVisible();
  });
});
