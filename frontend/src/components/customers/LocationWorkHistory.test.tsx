import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes, useLocation, useNavigate } from "react-router";
import { beforeEach, expect, it, vi } from "vitest";

import { apiClient } from "../../api/client";
import { listAppointments } from "../../api/scheduling";
import { listEstimates } from "../../api/estimates";
import { useCustomerRosterState } from "../../hooks/useCustomerRosterState";
import { LocationWorkHistory } from "./LocationWorkHistory";

const access = vi.fn();
const auth = vi.hoisted(() => ({ activeCompany: { id: "company", default_branch_id: "branch" }, sessionId: "session", permissionCodes: ["read"] }));
const get = vi.mocked(apiClient.get);
vi.mock("../../auth", () => ({ useAuth: () => auth, useHasPermission: (code: string) => access(code) }));
vi.mock("../../api/client", () => ({ apiClient: { get: vi.fn(), post: vi.fn() } }));

const row = { customer_id: "customer", service_location_id: "site", id: "item", status: "draft" };
const mount = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<MemoryRouter><QueryClientProvider client={client}>
    <LocationWorkHistory customerId="customer" locationId="site" />
  </QueryClientProvider></MemoryRouter>);
};
beforeEach(() => {
  auth.permissionCodes = ["read"];
  vi.mocked(apiClient.post).mockReset();
  get.mockReset();
  access.mockReturnValue(true);
});

it("reads the exact site on demand and independently pages jobs, visits and estimates", async () => {
  const visits = { data: { items: [{ ...row, appointment_number: "VISIT" }], total_count: 1 } };
  get.mockResolvedValueOnce({ data: { items: [{ ...row, job_number: "JOB", updated_at: "2026-01-01" }], total_count: 11 } })
    .mockResolvedValueOnce({ data: { items: [], total_count: 11 } })
    .mockResolvedValueOnce(visits).mockResolvedValueOnce(visits)
    .mockResolvedValueOnce({ data: { items: [{ ...row, estimate_number: "EST", proposal_title: "Work" }], total: 11 } })
    .mockResolvedValueOnce({ data: { items: [], total: 11 } });
  mount();
  expect(get).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Show location history"));
  const back = "?returnTo=%2Fcustomers%2Fcustomer%23service-location-site";
  expect(await screen.findByRole("link", { name: /JOB/ })).toHaveAttribute("href", "/jobs/item" + back);
  fireEvent.click(screen.getByText("More location records"));
  await screen.findByText(/11 jobs at this location · Page 2/);
  expect(get.mock.calls[1][1]).toMatchObject({ params: { page: 2, page_size: 10 } });
  fireEvent.click(screen.getByText("Appointments"));
  expect(await screen.findByRole("link", { name: /VISIT/ })).toHaveAttribute("href", "/appointments/item" + back);
  fireEvent.change(screen.getByLabelText("Location appointment start"), { target: { value: "2026-01-01" } });
  await waitFor(() => expect(get.mock.calls[3][1]).toMatchObject({ params: {
    start_at: "2026-01-01T00:00:00.000Z", end_at: "2026-04-02T00:00:00.000Z",
    include_unscheduled: true, page: 1,
  } }));
  fireEvent.click(screen.getByText("Estimates"));
  expect(await screen.findByRole("link", { name: /EST/ })).toHaveAttribute("href", "/estimates?id=item&" + back.slice(1));
  fireEvent.click(screen.getByText("More location records"));
  await screen.findByText(/11 estimates at this location · Page 2/);
  expect(get.mock.calls[5][1]).toMatchObject({ params: { offset: 10, limit: 10 } });
  for (const [, config] of get.mock.calls) {
    expect(config).toMatchObject({ params: { customer_id: "customer", service_location_id: "site" } });
  }
});

it("only offers authorized history and retries the location without showing a different site's data", async () => {
  access.mockImplementation(code => code === "COMPANY_ESTIMATE_READ");
  get.mockResolvedValueOnce({ data: { items: [{ ...row, service_location_id: "elsewhere", estimate_number: "PRIVATE" }], total: 1 } })
    .mockResolvedValueOnce({ data: { items: [], total: 0 } });
  mount();
  fireEvent.click(screen.getByText("Show location history"));
  expect(await screen.findByText("Estimates unavailable for this location.")).toBeVisible();
  expect(screen.queryByText(/PRIVATE|Appointments|Jobs/)).toBeNull();
  fireEvent.click(screen.getByText("Retry location history"));
  expect(await screen.findByText(/0 estimates at this location/)).toBeVisible();
  expect(get).toHaveBeenCalledTimes(2);
});

it.each([{ service_location_id: "wrong" }, { customer_id: "wrong" }])("rejects mismatched site or customer %o", async wrong => {
  get.mockResolvedValue({ data: { items: [{ ...row, ...wrong }] } });
  await expect(listAppointments({
    startAt: "2026-01-01", endAt: "2026-02-01", customerId: "customer", serviceLocationId: "site",
  })).rejects.toThrow("ownership mismatch");
  await expect(listEstimates(undefined, "customer", 10, 0, "site")).rejects.toThrow("ownership mismatch");
});

function Detail() {
  const state = useCustomerRosterState();
  const { search } = useLocation();
  const navigate = useNavigate();
  const back = new URLSearchParams(search).get("returnTo")!;
  return <>
    <output>{JSON.stringify(state)}</output>
    <Link state={state} to={back}>Return to property</Link>
    <button onClick={() => navigate(-1)}>Go back</button>
  </>;
}

function journey() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[
    { pathname: "/customers/customer", state: { rosterKey: "directory", ignored: "private" } },
  ]}>
    <Routes>
      <Route path="/customers/customer" element={<>
        <LocationWorkHistory customerId="customer" locationId="site" />
        <LocationWorkHistory customerId="customer" locationId="other" />
      </>} />
      <Route path="*" element={<Detail />} />
    </Routes>
  </MemoryRouter></QueryClientProvider>);
}

it("returns to the selected property and page across repeated detail visits and browser Back", async () => {
  get.mockResolvedValue({ data: { items: [{ ...row, job_number: "JOB", updated_at: "2026-01-01" }], total_count: 11 } });
  journey();
  fireEvent.click(screen.getAllByText("Show location history")[0]);
  fireEvent.click(await screen.findByText("More location records"));
  await screen.findByText(/11 jobs at this location · Page 2/);
  for (const button of ["Go back", "Return to property", "Return to property"]) {
    fireEvent.click(await screen.findByRole("link", { name: /JOB/ }));
    expect(JSON.parse(screen.getByRole("status").textContent!)).toEqual({
      rosterKey: "directory", historyKey: expect.any(String),
    });
    fireEvent.click(screen.getByText(button));
    expect(await screen.findByText(/11 jobs at this location · Page 2/)).toBeVisible();
    expect(screen.getAllByText("Show location history")).toHaveLength(1);
  }
  fireEvent.click(screen.getByText("Hide location history"));
  fireEvent.click(screen.getAllByText("Show location history")[0]);
  expect(await screen.findByText(/11 jobs at this location · Page 1/)).toBeVisible();
  expect(get.mock.calls.every(([, config]) => (config?.params as { service_location_id: string }).service_location_id === "site")).toBe(true);
});

it("restores the appointment window and all-date filters privately and discards them on a grant change", async () => {
  access.mockImplementation(code => code === "COMPANY_SCHEDULING_READ");
  get.mockResolvedValue({ data: { items: [], total_count: 0 } });
  const post = vi.mocked(apiClient.post);
  post.mockImplementation(async (_, body) => {
    const { page } = body as { page: number };
    return { data: { page, has_more: page === 1, items: [{
      ...row, branch_id: "branch", display_name: "Alex", customer_number: "CUS-1", appointment_number: "APT-20",
      address: "Private street", arrival_window_start_at: null, arrival_window_end_at: null,
    }] } };
  });
  journey();
  fireEvent.click(screen.getAllByText("Show location history")[0]);
  fireEvent.change(screen.getByLabelText("Location appointment start"), { target: { value: "2002-01-11" } });
  fireEvent.click(screen.getByText("Browse all appointment dates"));
  fireEvent.change(screen.getByLabelText("Appointment number or address"), { target: { value: "Private" } });
  fireEvent.change(screen.getByLabelText("Appointment status"), { target: { value: "draft" } });
  fireEvent.click(await screen.findByText("More appointments across all dates"));
  fireEvent.click(await screen.findByText("APT-20"));
  expect(screen.getByRole("status").textContent).not.toMatch(/Private|2002|draft/);
  fireEvent.click(screen.getByText("Return to property"));
  expect(screen.getByLabelText("Location appointment start")).toHaveValue("2002-01-11");
  expect(screen.getByLabelText("Appointment number or address")).toHaveValue("Private");
  expect(screen.getByLabelText("Appointment status")).toHaveValue("draft");
  expect(await screen.findByText(/All dates · Page 2/)).toBeVisible();
  fireEvent.click(await screen.findByText("APT-20"));
  expect(post).toHaveBeenLastCalledWith(expect.anything(), expect.objectContaining({
    term: "Private", status: "draft", page: 2, customer_id: "customer", service_location_id: "site",
  }), expect.anything());
  auth.permissionCodes = ["read", "new"];
  fireEvent.click(screen.getByText("Return to property"));
  expect(screen.getAllByText("Show location history")).toHaveLength(2);
  expect(screen.queryByText(/Private/)).toBeNull();
});

it("returns from an estimate to its property and offset without loading a different tab", async () => {
  get.mockImplementation(async url => ({ data: url.includes("estimates")
    ? { items: [{ ...row, estimate_number: "EST-20", proposal_title: "Repair" }], total: 11 }
    : { items: [], total_count: 0 } }));
  journey();
  fireEvent.click(screen.getAllByText("Show location history")[0]);
  fireEvent.click(screen.getByText("Estimates"));
  fireEvent.click(await screen.findByText("More location records"));
  await screen.findByText(/11 estimates at this location · Page 2/);
  fireEvent.click(await screen.findByText(/EST-20/));
  get.mockClear();
  fireEvent.click(screen.getByText("Return to property"));
  expect(await screen.findByText(/11 estimates at this location · Page 2/)).toBeVisible();
  expect(screen.getByRole("button", { name: "Estimates" })).toHaveAttribute("aria-pressed", "true");
  expect(get.mock.calls.every(([url]) => url.includes("estimates"))).toBe(true);
});

it("opens imported history for one saved property, rechecks on reopen and leaves native jobs available", async () => {
  const address = { source_id: "source-site", street: "12 Main St" };
  const job = { source_id: "job1", address, description: "Kitchen repair", notes: [], attachments: [] };
  const sibling = { ...job, source_id: "job2", address: { ...address, source_id: "other" }, description: "Sibling" };
  const data = {
    contract: "hcp-service-history/v1", mutation_authority: "none", branch_id: "branch",
    native_customer_id: "customer", native_location_id: "site", source_location_id: "source-site",
    source_customer_id: "source-owner", source_manifest_sha256: "a".repeat(64), locations: [],
    jobs: [job, sibling, { ...sibling, source_id: "moved", earlier: { address, address_changed: true,
      cutoff: "2026-01-01", notes: [], service_times: {}, description: "Former repair" } }],
  };
  get.mockResolvedValueOnce({ data: { items: [{ ...row, job_number: "SAVED" }], total_count: 1 } })
    .mockRejectedValueOnce(new Error("Unavailable")).mockResolvedValueOnce({ data })
    .mockResolvedValueOnce({ data: { ...data, native_location_id: "other" } });
  mount();
  fireEvent.click(screen.getByText("Show location history"));
  await screen.findByRole("link", { name: /SAVED/ });
  expect(get).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText("View imported history for this location"));
  await screen.findByText(/Saved records remain available/);
  expect(get.mock.calls[1]).toMatchObject(["/api/v1/migration/source-history/service/locations/site",
    { params: { customer_id: "customer" } }]);
  fireEvent.click(screen.getByText("Retry service history"));
  await screen.findByText(/Kitchen repair/);
  expect(screen.getByText(/Former repair/)).toBeInTheDocument();
  expect(screen.queryByText(/Sibling/)).toBeNull();
  fireEvent.click(screen.getByText("Hide imported history for this location"));
  fireEvent.click(screen.getByText("View imported history for this location"));
  await screen.findByText(/Saved records remain available/);
  expect(screen.queryByText(/Kitchen repair/)).toBeNull();
  expect(screen.getByRole("link", { name: /SAVED/ })).toBeInTheDocument();
});

it("keeps imported property estimates independent of jobs and rechecks the property on retry", async () => {
  access.mockImplementation(code => ["COMPANY_CUSTOMER_READ", "COMPANY_ESTIMATE_READ"].includes(code));
  const option = { name: "Restore", notes: ["Use side gate"] };
  const estimate = { id: "est1", customer_id: "owner", location_id: "source-site", address: "12 Main",
    number: "310", options: [option] };
  const sibling = { ...estimate, location_id: "elsewhere", options: [{ notes: ["Private access"] }] };
  const data = {
    contract: "hcp-customer-estimates/v1", mutation_authority: "none", branch_id: "branch",
    source_customer_id: "owner", source_manifest_sha256: "b".repeat(64), withheld: 0,
    native_customer_id: "customer", native_location_id: "site", location_id: "source-site",
    items: [{ ...estimate, earlier: { ...sibling, cutoff: "2026-01-01" } },
      { ...sibling, id: "other" }, { ...sibling, id: "unknown", location_id: null },
      { ...estimate, id: "moved", number: "210", earlier_cutoff: "2026-01-01", options: [] }],
  };
  get.mockResolvedValueOnce({ data: { items: [{ ...row, estimate_number: "SAVED" }], total: 1 } })
    .mockResolvedValueOnce({ data: { ...data, native_location_id: "elsewhere" } })
    .mockResolvedValueOnce({ data })
    .mockResolvedValueOnce({ data: { ...data, location_id: undefined } })
    .mockResolvedValueOnce({ data: { ...data, items: [] } });
  mount();
  fireEvent.click(screen.getByText("Show location history"));
  await screen.findByRole("link", { name: /SAVED/ });
  expect(screen.queryByText(/View imported history for this location/)).toBeNull();
  expect(get).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText("View imported estimates for this location"));
  await screen.findByText(/imported estimate link for this location/);
  expect(get.mock.calls[1]).toMatchObject(["/api/v1/migration/source-history/estimates",
    { params: { customer_id: "customer", native_location_id: "site" } }]);
  expect(screen.queryByText(/Use side gate/)).toBeNull();
  fireEvent.click(screen.getByText("Retry estimate history"));
  fireEvent.click(await screen.findByText(/Estimate 310/));
  expect(screen.getByText(/Use side gate/)).toBeVisible();
  expect(screen.getByText(/Earlier estimate 210/)).toBeVisible();
  expect(screen.queryByText(/Private access/)).toBeNull();
  expect(screen.getByText(/Estimate history is incomplete/)).toBeVisible();
  fireEvent.change(screen.getByLabelText("Filter imported estimates"), { target: { value: "side gate" } });
  expect(screen.queryByText(/Earlier estimate 210/)).toBeNull();
  fireEvent.click(screen.getByText("Refresh estimates"));
  await screen.findByText(/imported estimate link for this location/);
  expect(screen.queryByText(/Use side gate/)).toBeNull();
  fireEvent.click(screen.getByText("Hide imported estimates for this location"));
  fireEvent.click(screen.getByText("View imported estimates for this location"));
  expect(await screen.findByText("No imported estimates at this location.")).toBeVisible();
  expect(screen.getByRole("link", { name: /SAVED/ })).toBeVisible();
});
