import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, expect, it, vi } from "vitest";

import { apiClient } from "../../api/client";
import { listAppointments } from "../../api/scheduling";
import { listEstimates } from "../../api/estimates";
import { LocationWorkHistory } from "./LocationWorkHistory";

const access = vi.fn();
const get = vi.mocked(apiClient.get);
vi.mock("../../auth", () => ({ useAuth: () => ({ sessionId: "session" }), useHasPermission: (code: string) => access(code) }));
vi.mock("../../api/client", () => ({ apiClient: { get: vi.fn() } }));

const row = { customer_id: "customer", service_location_id: "site", id: "item", status: "draft" };
const mount = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<MemoryRouter><QueryClientProvider client={client}>
    <LocationWorkHistory customerId="customer" locationId="site" />
  </QueryClientProvider></MemoryRouter>);
};
beforeEach(() => {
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
