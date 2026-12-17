import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useCustomerDetail, useCustomerSearch } from "../../hooks/useCustomers";
import { useCreateServiceRequest } from "../../hooks/useOperations";
import { addCustomerProperty, checkCustomerDuplicates, createCustomer } from "../../api/customers";
import { BookCustomerWorkPanel } from "./BookCustomerWorkPanel";

const mutate = vi.hoisted(() => vi.fn());
const fieldInput = (label: string) =>
  screen.getByText(label).parentElement?.querySelector("input") as HTMLInputElement;
vi.mock("../../auth", () => ({
  useAuth: () => ({ activeCompany: { id: "company-1", default_branch_id: "branch-1", branches: [{ id: "branch-1", name: "Main" }] } }),
}));
vi.mock("../../hooks/useCustomers");
vi.mock("../../hooks/useOperations");
vi.mock("../../api/customers", () => ({ checkCustomerDuplicates: vi.fn(), createCustomer: vi.fn(), addCustomerProperty: vi.fn() }));

describe("BookCustomerWorkPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(checkCustomerDuplicates).mockResolvedValue([]);
    vi.mocked(useCustomerSearch).mockReturnValue({
      data: { total_count: 1, total_pages: 1, items: [{ id: "customer-1", first_name: "Alex", last_name: "County", business_name: null }] },
      isError: false,
    } as never);
    vi.mocked(useCustomerDetail).mockImplementation((id) => ({
      data: id ? { id, status: "active", properties: [{ customer_id: id, id: "location-1", address_line_1: "10 Main St", city: "Albany" }] } : undefined,
      isLoading: false,
    }) as never);
    vi.mocked(useCreateServiceRequest).mockReturnValue({
      mutate,
      isPending: false,
      error: null,
      data: null,
    } as never);
  });

  it("finds an active customer beyond the first page and confirms the selected identity", async () => {
    const user = userEvent.setup();
    const later = { id: "customer-26", display_name: "West Annex", customer_number: "CUS-026" };
    vi.mocked(useCustomerSearch).mockImplementation(({ page }) => ({
      data: { items: page === 2 ? [later] : [], page, total_count: 26, total_pages: 2 },
    }) as never);
    vi.mocked(useCustomerDetail).mockImplementation(id => ({
      data: id ? { ...later, status: "active", properties: [
        { customer_id: id, id: "site", address_line_1: "10 Main", city: "Albany", state: "NY", postal_code: "12207" },
      ] } : undefined,
    }) as never);
    render(<MemoryRouter><BookCustomerWorkPanel onClose={vi.fn()} /></MemoryRouter>);
    const search = screen.getByRole("textbox", { name: /Find Customer/ });
    await user.type(search, "Main{Enter}");
    expect(screen.queryByRole("dialog")).toBeNull();
    await user.click(screen.getByText("Next customers"));
    expect(useCustomerSearch).toHaveBeenLastCalledWith(expect.objectContaining({
      query: "Main", status: "active", record_state: "current", page: 2, page_size: 25,
    }), true);
    await user.selectOptions(screen.getByRole("combobox", { name: /Customer/ }), later.id);
    await user.selectOptions(screen.getByRole("combobox", { name: /Service Location/ }), "site");
    await user.click(screen.getByText("Previous customers"));
    expect(screen.getByRole("option", { name: "West Annex · CUS-026" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Review booking" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("West Annex · CUS-026 · 10 Main");
    await user.click(screen.getByText("Confirm booking"));
    expect(mutate).toHaveBeenCalledWith(expect.objectContaining({
      customer_id: later.id, service_location_id: "site",
    }), expect.anything());
  });

  it("cannot book a hidden selection while entering a new customer or changing the search", async () => {
    const user = userEvent.setup();
    render(<MemoryRouter><BookCustomerWorkPanel onClose={vi.fn()} /></MemoryRouter>);
    await user.selectOptions(screen.getByRole("combobox", { name: /Customer/ }), "customer-1");
    await user.selectOptions(screen.getByRole("combobox", { name: /Service Location/ }), "location-1");
    expect(screen.getByRole("button", { name: "Review booking" })).toBeEnabled();
    await user.click(screen.getByText("New Customer intake"));
    expect(screen.getByRole("button", { name: "Review booking" })).toBeDisabled();
    await user.click(screen.getByText("Existing Customer"));
    await user.type(screen.getByRole("textbox", { name: /Find Customer/ }), "different{Enter}");
    expect(screen.getByRole("combobox", { name: /Customer/ })).toHaveValue("");
    expect(screen.getByRole("button", { name: "Review booking" })).toBeDisabled();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(mutate).not.toHaveBeenCalled();
  });

  it("requires a separate human confirmation before atomic Appointment and Job booking", async () => {
    render(<MemoryRouter><BookCustomerWorkPanel onClose={vi.fn()} /></MemoryRouter>);
    await userEvent.selectOptions(screen.getByRole("combobox", { name: /Customer/ }), "customer-1");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: /Service Location/ }), "location-1");
    await userEvent.clear(fieldInput("Arrival window starts"));
    await userEvent.type(fieldInput("Arrival window starts"), "2026-09-14T09:00");
    await userEvent.clear(fieldInput("Arrival window ends"));
    await userEvent.type(fieldInput("Arrival window ends"), "2026-09-14T12:00");
    await userEvent.clear(screen.getByRole("spinbutton", { name: /Expected duration \(minutes\)/ }));
    await userEvent.type(screen.getByRole("spinbutton", { name: /Expected duration \(minutes\)/ }), "90");
    await userEvent.type(screen.getByRole("textbox", { name: "Customer-reported problem" }), "No cooling");
    await userEvent.click(screen.getByRole("button", { name: "Review booking" }));
    expect(mutate).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog", { name: "Book this customer work?" })).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Confirm booking" }));
    expect(mutate).toHaveBeenCalledWith(
      expect.objectContaining({
        branch_id: "branch-1",
        customer_id: "customer-1",
        service_location_id: "location-1",
        arrival_window_start_at: new Date("2026-09-14T09:00").toISOString(),
        arrival_window_end_at: new Date("2026-09-14T12:00").toISOString(),
        expected_duration_minutes: 90,
        customer_reported_problem: "No cooling",
      }),
      expect.objectContaining({ onSuccess: expect.any(Function) }),
    );
  });

  it("holds both creation steps when the submitted service address matches", async () => {
    vi.mocked(createCustomer).mockResolvedValue({
      customer: { id: "customer-new", display_name: "Jamie New", status: "active", properties: [{
        id: "location-new", customer_id: "customer-new", is_primary: true, active: true,
        address_line_1: "20 Main St", city: "Albany", state: "NY", postal_code: "12207", country: "US",
      }] },
      duplicate_warnings: [],
    } as never);
    vi.mocked(checkCustomerDuplicates).mockResolvedValue([{ id: "match", display_name: "Existing address", status: "active", reasons: ["address"] }] as never);
    render(<MemoryRouter><BookCustomerWorkPanel onClose={vi.fn()} /></MemoryRouter>);
    await userEvent.click(screen.getByRole("button", { name: "New Customer intake" }));
    await userEvent.type(screen.getByRole("textbox", { name: /Customer name/ }), "Jamie New");
    await userEvent.type(screen.getByRole("textbox", { name: /Phone/ }), "5551234567");
    await userEvent.type(screen.getByRole("textbox", { name: /Service address/ }), "20 Main St");
    await userEvent.type(screen.getByRole("textbox", { name: /City/ }), "Albany");
    await userEvent.type(screen.getByRole("textbox", { name: /State/ }), "NY");
    await userEvent.type(screen.getByRole("textbox", { name: /Postal code/ }), "12207");
    expect(createCustomer).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Confirm Customer and Location" }));
    expect(await screen.findByRole("link", { name: "Existing address" })).toHaveAttribute("href", "/customers/match");
    expect(createCustomer).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Use existing customer" }));
    expect(screen.getByRole("combobox", { name: /Customer/ })).toHaveValue("match");
    expect(screen.getByRole("combobox", { name: /Service Location/ })).toHaveValue("");
    expect(createCustomer).not.toHaveBeenCalled();
    expect(addCustomerProperty).not.toHaveBeenCalled();
  });

  it("keeps an archived match out of booking until restore and permits a confirmed separate intake", async () => {
    const id = "5e758d1c-0ab7-466a-b611-9f81c97a8c13";
    vi.mocked(checkCustomerDuplicates).mockResolvedValue([
      { id, display_name: "Prior", status: "active", reasons: ["phone"], archived_at: "2026-01-01" },
    ] as never);
    vi.mocked(createCustomer).mockRejectedValueOnce(new Error("offline"));
    const user = userEvent.setup();
    render(<MemoryRouter><BookCustomerWorkPanel onClose={vi.fn()} /></MemoryRouter>);
    await user.click(screen.getByRole("button", { name: "New Customer intake" }));
    for (const [name, value] of [
      ["Customer name", "Jamie New"], ["Phone", "5551234567"], ["Service address", "20 Main St"],
      ["City", "Albany"], ["State", "NY"], ["Postal code", "12207"],
    ]) await user.type(fieldInput(name), value);
    await user.click(screen.getByRole("button", { name: "Confirm Customer and Location" }));
    expect(checkCustomerDuplicates).toHaveBeenCalledWith(expect.objectContaining({ include_archived: true }));
    expect(screen.getByRole("link", { name: "Prior" })).toHaveAttribute("href", "/customers?reviewCustomer=" + id);
    expect(screen.queryByText("Use existing customer")).toBeNull();
    expect(createCustomer).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Create separate Customer and Location" }));
    expect(createCustomer).toHaveBeenCalledWith(expect.objectContaining({ reviewed_duplicate_ids: [] }), "company-1");
    expect(mutate).not.toHaveBeenCalled();
  });

  it("requires explicit confirmation before creating a new Customer and Location", async () => {
    vi.mocked(createCustomer).mockResolvedValue({
      customer: { id: "customer-new", display_name: "Jamie New", status: "active", properties: [{
        id: "location-new", customer_id: "customer-new", is_primary: true, active: true,
        address_line_1: "20 Main St", city: "Albany", state: "NY", postal_code: "12207", country: "US",
      }] },
      duplicate_warnings: [],
    } as never);
    render(<MemoryRouter><BookCustomerWorkPanel onClose={vi.fn()} /></MemoryRouter>);
    await userEvent.click(screen.getByRole("button", { name: "New Customer intake" }));
    await userEvent.type(screen.getByRole("textbox", { name: /Customer name/ }), "Jamie New");
    await userEvent.type(screen.getByRole("textbox", { name: /Phone/ }), "5551234567");
    await userEvent.type(screen.getByRole("textbox", { name: /Service address/ }), "20 Main St");
    await userEvent.type(screen.getByRole("textbox", { name: /City/ }), "Albany");
    await userEvent.type(screen.getByRole("textbox", { name: /State/ }), "NY");
    await userEvent.type(screen.getByRole("textbox", { name: /Postal code/ }), "12207");
    expect(createCustomer).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Confirm Customer and Location" }));
    expect(createCustomer).toHaveBeenCalledWith(expect.objectContaining({ first_name: "Jamie", last_name: "New", source: "csr_dispatch_intake", status: "active" }), "company-1");
    expect(createCustomer).toHaveBeenCalledWith(expect.objectContaining({
      initial_location: { address: "20 Main St", city: "Albany", state: "NY", postal_code: "12207", country: "US" },
      request_id: expect.any(String),
    }), "company-1");
    expect(addCustomerProperty).not.toHaveBeenCalled();
  });

  it("uses the newly created customer and address in booking review", async () => {
    vi.mocked(createCustomer).mockResolvedValue({
      customer: { id: "customer-new", display_name: "Jamie New", status: "active", properties: [{
        id: "location-new", customer_id: "customer-new", is_primary: true, active: true,
        address_line_1: "20 Main St", city: "Albany", state: "NY", postal_code: "12207", country: "US",
      }] },
      duplicate_warnings: [],
    } as never);
    vi.mocked(createCustomer).mockRejectedValueOnce(new Error("Lost response"));
    render(<MemoryRouter><BookCustomerWorkPanel onClose={vi.fn()} /></MemoryRouter>);
    await userEvent.click(screen.getByRole("button", { name: "New Customer intake" }));
    await userEvent.type(screen.getByRole("textbox", { name: /Customer name/ }), "Jamie New");
    await userEvent.type(screen.getByRole("textbox", { name: /Phone/ }), "5551234567");
    await userEvent.type(screen.getByRole("textbox", { name: /Service address/ }), "20 Main St");
    await userEvent.type(screen.getByRole("textbox", { name: /City/ }), "Albany");
    await userEvent.type(screen.getByRole("textbox", { name: /State/ }), "NY");
    await userEvent.type(screen.getByRole("textbox", { name: /Postal code/ }), "12207");
    await userEvent.click(screen.getByRole("button", { name: "Confirm Customer and Location" }));
    expect(await screen.findByText("Customer intake unconfirmed")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Confirm Customer and Location" }));
    expect(checkCustomerDuplicates).toHaveBeenCalledTimes(1);
    expect(createCustomer).toHaveBeenCalledTimes(2);
    expect(vi.mocked(createCustomer).mock.calls[0][0]).toEqual(vi.mocked(createCustomer).mock.calls[1][0]);
    expect(addCustomerProperty).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Review booking" }));
    expect(screen.getByRole("dialog", { name: "Book this customer work?" })).toHaveTextContent("Jamie New · 20 Main St");
  });

  it("fails closed when the customer arrival window ends before it starts", async () => {
    render(<MemoryRouter><BookCustomerWorkPanel onClose={vi.fn()} /></MemoryRouter>);
    await userEvent.selectOptions(screen.getByRole("combobox", { name: /Customer/ }), "customer-1");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: /Service Location/ }), "location-1");
    await userEvent.clear(fieldInput("Arrival window starts"));
    await userEvent.type(fieldInput("Arrival window starts"), "2026-09-14T12:00");
    await userEvent.clear(fieldInput("Arrival window ends"));
    await userEvent.type(fieldInput("Arrival window ends"), "2026-09-14T09:00");
    expect(screen.getByText("Arrival window must end after it starts.")).toBeVisible();
    expect(screen.getByRole("button", { name: "Review booking" })).toBeDisabled();
    expect(mutate).not.toHaveBeenCalled();
  });

  it("blocks an off-grid customer-work booking before review", async () => {
    render(<MemoryRouter><BookCustomerWorkPanel onClose={vi.fn()} /></MemoryRouter>);
    await userEvent.selectOptions(screen.getByRole("combobox", { name: /Customer/ }), "customer-1");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: /Service Location/ }), "location-1");
    await userEvent.clear(fieldInput("Arrival window starts"));
    await userEvent.type(fieldInput("Arrival window starts"), "2026-09-14T09:50");
    expect(screen.getByText(/choose :00, :15, :30, or :45/i)).toBeVisible();
    expect(screen.getByRole("button", { name: "Review booking" })).toBeDisabled();
    expect(mutate).not.toHaveBeenCalled();
  });

  it("truthfully keeps technician assignment separate after persistence", () => {
    vi.mocked(useCreateServiceRequest).mockReturnValue({
      mutate,
      isPending: false,
      error: null,
      data: {
        appointment: { id: "appointment-1", appointment_number: "APT-1" },
        job: { id: "job-1", job_number: "JOB-1" },
      },
    } as never);
    render(<MemoryRouter><BookCustomerWorkPanel onClose={vi.fn()} returnTo="/scheduling?view=unassigned&queue=needs_attention&order=oldest&search=County" /></MemoryRouter>);
    expect(screen.getByText(/Choose Assign in Dispatch when you are ready to select a technician/)).toBeVisible();
    expect(screen.getByRole("link", { name: "Open Appointment" })).toHaveAttribute("href", expect.stringMatching(/^\/appointments\/appointment-1\?returnTo=/));
    expect(screen.getByRole("link", { name: "Open Job" })).toHaveAttribute("href", expect.stringMatching(/^\/jobs\/job-1\?returnTo=/));
    expect(screen.getByRole("link", { name: "Assign in Dispatch" })).toHaveAttribute("href", "/dispatch");
    expect(screen.getByRole("link", { name: "Return to prior Schedule view" })).toHaveAttribute("href", "/scheduling?view=unassigned&queue=needs_attention&order=oldest&search=County");
  });

  it("replays the exact request identity after an uncertain booking outcome", async () => {
    mutate.mockImplementation((_input, callbacks) => callbacks.onError());
    vi.mocked(useCreateServiceRequest).mockReturnValue({
      mutate,
      isPending: false,
      error: { isAxiosError: true },
      data: null,
    } as never);
    render(<MemoryRouter><BookCustomerWorkPanel onClose={vi.fn()} /></MemoryRouter>);
    await userEvent.selectOptions(screen.getByRole("combobox", { name: /Customer/ }), "customer-1");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: /Service Location/ }), "location-1");
    await userEvent.click(screen.getByRole("button", { name: "Review booking" }));
    await userEvent.click(screen.getByRole("button", { name: "Confirm booking" }));
    await userEvent.click(screen.getByRole("button", { name: "Retry same request" }));
    await userEvent.click(screen.getByRole("button", { name: "Confirm booking" }));
    expect(screen.getByText(/UNKNOWN REQUIRES REFRESH/)).toBeVisible();
    expect(mutate.mock.calls[1][0]).toEqual(mutate.mock.calls[0][0]);
    expect(mutate.mock.calls[1][0].request_id).toBe(mutate.mock.calls[0][0].request_id);
    await userEvent.type(screen.getByRole("textbox", { name: "Customer-reported problem" }), "New scope");
    expect(screen.queryByText("Retry same request")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Review booking" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("This is a different request");
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await userEvent.clear(screen.getByRole("textbox", { name: "Customer-reported problem" }));
    expect(screen.getByText("Retry same request")).toBeVisible();
    await userEvent.type(screen.getByRole("textbox", { name: "Customer-reported problem" }), "New scope");
    await userEvent.click(screen.getByRole("button", { name: "Review booking" }));
    await userEvent.click(screen.getByText("Confirm booking"));
    expect(mutate.mock.calls[2][0].request_id).not.toBe(mutate.mock.calls[0][0].request_id);
    expect(mutate.mock.calls[2][0].customer_reported_problem).toBe("New scope");
  });
});
