import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { apiClient } from "../../api/client";
import { ImportedServiceHistory } from "./ImportedServiceHistory";

const permissions = new Set<string>();
vi.mock("../../api/client", () => ({ apiClient: { get: vi.fn() } }));
vi.mock("../../auth", () => ({
  useAuth: () => ({ activeCompany: { id: "company", default_branch_id: "branch" },
    sessionId: "session", permissionCodes: [...permissions] }),
  useHasPermission: (permission: string) => permissions.has(permission),
}));

const pin = "a".repeat(64);
const response = {
  branch_id: "branch", source_customer_id: "source", source_manifest_sha256: pin,
  contract: "hcp-service-history/v1", mutation_authority: "none", locations: [],
  jobs: Array.from({ length: 11 }, (_, i) => ({
    source_id: "job-" + i, number: "J" + i, status: "completed",
    address: { street: "Maple", unit: "Suite " + i }, description: "Visit " + i,
    notes: i === 0 ? ["Repair valve"] : [], attachments: [],
    created_at: new Date(Date.UTC(2026, 1, i + 1)).toISOString(),
    appointments: [{ source_id: "visit-" + i, start: "2026-02-14T10:00:00Z" }],
  })),
};
const get = vi.mocked(apiClient.get);
beforeEach(() => {
  get.mockReset();
  permissions.clear();
  permissions.add("COMPANY_CUSTOMER_READ");
  permissions.add("COMPANY_JOB_READ");
});

it("loads native service records on demand and searches notes beyond the first page", async () => {
  get.mockResolvedValueOnce({ data: { ...response, native_customer_id: "native", attachment_index_unavailable: true } })
    .mockResolvedValueOnce({ data: { ...response, native_customer_id: "native" } });
  render(<QueryClientProvider client={new QueryClient()}><ImportedServiceHistory customerId="native" /></QueryClientProvider>);
  expect(get).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("View imported service history"));
  expect(await screen.findByText("Visit 10")).toBeVisible();
  expect(get).toHaveBeenCalledWith("/api/v1/migration/source-history/service",
    expect.objectContaining({ params: { customer_id: "native" } }));
  expect(screen.queryByText("Visit 0")).toBeNull();
  expect(screen.queryByText(/Appointment visit-/)).toBeNull();
  fireEvent.click(screen.getByText("More imported jobs"));
  expect(screen.getByText("Visit 0")).toBeVisible();
  fireEvent.click(screen.getByText("Previous imported jobs"));
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "maple valve" } });
  expect(screen.getByText("Job note · Repair valve")).toBeVisible();
  expect(screen.queryByText("Visit 10")).toBeNull();
  fireEvent.click(screen.getByText("Retry imported files"));
  await waitFor(() => expect(screen.queryByText("Imported file list unavailable")).toBeNull());
  expect(await screen.findByText("Visit 0")).toBeVisible();
  expect(screen.getByRole("searchbox")).toHaveValue("maple valve");
  expect(screen.queryByText("Imported file list unavailable")).toBeNull();
});

it("matches the directory manifest and removes service evidence when job permission is revoked", async () => {
  permissions.add("COMPANY_SCHEDULING_READ");
  get.mockResolvedValueOnce({ data: { ...response, source_manifest_sha256: "b".repeat(64) } })
    .mockResolvedValueOnce({ data: response });
  const client = new QueryClient();
  const view = () => <QueryClientProvider client={client}><ImportedServiceHistory sourceId="source" manifest={pin} /></QueryClientProvider>;
  const mounted = render(view());
  fireEvent.click(await screen.findByText("Retry service history"));
  expect(await screen.findByText(/Appointment visit-10/)).toBeVisible();
  expect(get).toHaveBeenLastCalledWith(expect.any(String),
    expect.objectContaining({ params: { source_customer_id: "source" } }));
  permissions.delete("COMPANY_JOB_READ");
  mounted.rerender(view());
  expect(screen.queryByText("Visit 10")).toBeNull();
  expect(get).toHaveBeenCalledTimes(2);
});

it("distinguishes a missing binding from a response for another customer", async () => {
  get.mockResolvedValueOnce({ data: { ...response, native_customer_id: "wrong" } })
    .mockResolvedValueOnce({ data: { native_customer_id: "native", contract: "hcp-customer-history-unlinked/v1", mutation_authority: "none" } });
  render(<QueryClientProvider client={new QueryClient()}><ImportedServiceHistory customerId="native" /></QueryClientProvider>);
  fireEvent.click(screen.getByText("View imported service history"));
  fireEvent.click(await screen.findByText("Retry service history"));
  expect(await screen.findByText(/No Housecall Pro history is linked/)).toBeVisible();
  expect(screen.queryByText("Visit 10")).toBeNull();
});

it("flags disputed jobs without claiming that the customer had no work", async () => {
  get.mockResolvedValueOnce({ data: { ...response, held_job_count: 2, jobs: [] } });
  render(<QueryClientProvider client={new QueryClient()}><ImportedServiceHistory sourceId="source" manifest={pin} /></QueryClientProvider>);
  expect(await screen.findByText(/2 jobs are withheld/)).toBeVisible();
  expect(screen.getByText("No verified jobs to display.")).toBeVisible();
  expect(screen.queryByText("No jobs in this source record.")).toBeNull();
});
