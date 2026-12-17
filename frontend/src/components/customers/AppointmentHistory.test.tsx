import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { expect, it, vi } from "vitest";
import { apiClient } from "../../api/client";
import { AppointmentHistory } from "./AppointmentHistory";

vi.mock("../../auth", () => ({ useAuth: () => ({ activeCompany: { id: "company" } }) }));
const visit = {
  id: "v1", branch_id: "b1", customer_id: "c1", service_location_id: "s1",
  address: "12 Oak", appointment_number: "APT-000001", customer_number: "CUS-1", display_name: "Ada",
  arrival_window_start_at: "1999-02-01T15:00:00Z", arrival_window_end_at: "1999-02-01T17:00:00Z", status: "completed",
};
function setup(locationId?: string) {
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter>
    <AppointmentHistory customerId="c1" locationId={locationId} />
  </MemoryRouter></QueryClientProvider>);
  return userEvent.setup();
}

it("pages older visits, opens the customer and resets to page one on a status filter", async () => {
  const post = vi.spyOn(apiClient, "post")
    .mockResolvedValueOnce({ data: { page: 1, items: [visit], has_more: true } })
    .mockResolvedValueOnce({ data: { page: 2, items: [], has_more: false } })
    .mockResolvedValueOnce({ data: { page: 1, items: [{ ...visit, service_location_id: null,
      address: "", status: "draft", arrival_window_start_at: null, arrival_window_end_at: null }], has_more: false } });
  try {
    const user = setup();
    expect(post).not.toHaveBeenCalled();
    await user.click(screen.getByText("Browse all appointment dates"));
    expect(await screen.findByText(/1999.*completed/)).toBeVisible();
    expect(screen.getByText("APT-000001")).toHaveAttribute("href", "/appointments/v1?returnTo=%2Fcustomers%2Fc1");
    await user.click(screen.getByText("More appointments across all dates"));
    expect(await screen.findByText(/No matching appointments/)).toBeVisible();
    await user.type(screen.getByLabelText("Appointment number or address"), "APT");
    await user.selectOptions(screen.getByLabelText("Appointment status"), "unscheduled");
    expect(await screen.findByText("Unscheduled · draft")).toBeVisible();
    expect(screen.getByText(/Location unavailable/)).toHaveAttribute("href", "/customers/c1");
    expect(post).toHaveBeenLastCalledWith(expect.anything(), expect.objectContaining({
      page: 1, customer_id: "c1", term: "APT", status: "unscheduled",
    }), expect.anything());
  } finally { post.mockRestore(); }
});

it("rejects mismatched site results and retries within the original location", async () => {
  const post = vi.spyOn(apiClient, "post")
    .mockResolvedValueOnce({ data: { page: 1, items: [{ ...visit, service_location_id: "other" }], has_more: false } })
    .mockResolvedValueOnce({ data: { page: 1, items: [visit], has_more: false } });
  try {
    const user = setup("s1");
    await user.click(screen.getByText("Browse all appointment dates"));
    const retry = await screen.findByText("Retry appointment search");
    expect(screen.queryByText("12 Oak")).toBeNull();
    await user.click(retry);
    expect(await screen.findByText("APT-000001")).toHaveAttribute("href", "/appointments/v1?returnTo=%2Fcustomers%2Fc1%23service-location-s1");
    expect(post).toHaveBeenLastCalledWith(expect.anything(), expect.objectContaining({
      customer_id: "c1", service_location_id: "s1",
    }), expect.anything());
  } finally { post.mockRestore(); }
});

it("keeps visits visible beside mismatched or ambiguous appointments and pages past them", async () => {
  const post = vi.spyOn(apiClient, "post")
    .mockResolvedValueOnce({ data: { page: 1, items: [visit, null,
      { ...visit, id: "v2", appointment_number: "Other visit", customer_id: "other" },
      ...["s1", "s2"].map(service_location_id => ({ ...visit, id: "v3", appointment_number: "Conflict", service_location_id })),
    ], has_more: true } })
    .mockResolvedValueOnce({ data: { page: 2, items: [{ ...visit, id: "v4", appointment_number: "Older" }], has_more: false } });
  try {
    const user = setup("s1");
    await user.click(screen.getByText("Browse all appointment dates"));
    expect(await screen.findByText("APT-000001")).toBeVisible();
    expect(screen.getByText(/4 results were withheld/)).toBeVisible();
    expect(screen.queryByText(/Other visit|Conflict/)).toBeNull();
    await user.click(screen.getByText("More appointments across all dates"));
    expect(await screen.findByText("Older")).toBeVisible();
    expect(screen.queryByText(/results were withheld/)).toBeNull();
  } finally { post.mockRestore(); }
});
