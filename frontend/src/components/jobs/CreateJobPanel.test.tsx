import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useCustomerDetail, useCustomerSearch } from "../../hooks/useCustomers";
import { useCreateJob } from "../../hooks/useJobs";
import { CreateJobPanel } from "./CreateJobPanel";

vi.mock("../../auth", () => ({ useAuth: () => ({ activeCompany: { default_branch_id: "branch-1", branches: [{ id: "branch-1", name: "Main", code: "MAIN" }] } }) }));
vi.mock("../../hooks/useCustomers"); vi.mock("../../hooks/useJobs");
const mutate = vi.fn();

describe("CreateJobPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(useCustomerSearch).mockReturnValue({ isLoading: false, isError: false, data: { items: [{ id: "customer-1", first_name: "Alex", last_name: "Taylor", business_name: null }], page: 1, page_size: 25, total_count: 1, total_pages: 1 } } as never);
    vi.mocked(useCustomerDetail).mockReturnValue({ isLoading: false, data: { id: "customer-1", status: "active", properties: [{ customer_id: "customer-1", id: "location-1", address_line_1: "10 Main Street", city: "Albany" }] } } as never);
    vi.mocked(useCreateJob).mockReturnValue({ mutate, isPending: false, error: null } as never);
  });
  it("holds inactive, archived and foreign locations even with an initial selection", () => {
    vi.mocked(useCustomerDetail).mockReturnValue({ data: {
      id: "customer-1", status: "active", properties: [
        { id: "inactive", customer_id: "customer-1", active: false },
        { id: "archived", customer_id: "customer-1", archived_at: "2026-01-01" },
        { id: "foreign", customer_id: "other" },
      ],
    } } as never);
    render(<MemoryRouter><CreateJobPanel initialCustomerId="customer-1" initialLocationId="inactive" onCancel={vi.fn()} /></MemoryRouter>);
    expect(screen.getByRole("button", { name: "Create Job" })).toBeDisabled();
    expect(screen.getByRole("combobox", { name: /^Service Location/ }).querySelectorAll("option")).toHaveLength(1);
  });

  it("requires authoritative references and submits the typed create request", async () => {
    render(<MemoryRouter><CreateJobPanel onCancel={vi.fn()} /></MemoryRouter>);
    const submit = screen.getByRole("button", { name: "Create Job" }); expect(submit).toBeDisabled();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: /^Customer/ }), "customer-1");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: /^Service Location/ }), "location-1");
    await userEvent.type(screen.getByLabelText("Customer-reported problem"), "No cooling");
    await userEvent.click(submit);
    expect(mutate).toHaveBeenCalledWith(expect.objectContaining({ branch_id: "branch-1", customer_id: "customer-1", service_location_id: "location-1", customer_reported_problem: "No cooling" }), expect.objectContaining({ onSuccess: expect.any(Function) }));
  });
  it("prevents duplicate submissions while creation is pending", () => {
    vi.mocked(useCreateJob).mockReturnValue({ mutate, isPending: true, error: null } as never);
    render(<MemoryRouter><CreateJobPanel onCancel={vi.fn()} /></MemoryRouter>);
    expect(screen.getByRole("button", { name: /Create Job/ })).toBeDisabled();
  });
  it("preserves Customer and Location context from Customer detail navigation", () => {
    render(<MemoryRouter><CreateJobPanel onCancel={vi.fn()} initialCustomerId="customer-1" initialLocationId="location-1" /></MemoryRouter>);
    expect(screen.getByRole("combobox", { name: /^Customer/ })).toHaveValue("customer-1");
    expect(screen.getByRole("combobox", { name: /^Service Location/ })).toHaveValue("location-1");
    expect(screen.getByText(/Showing 1 of 1 admitted Customers/)).toBeInTheDocument();
  });
  it("pages through the admitted Customer population during Job creation", async () => {
    vi.mocked(useCustomerSearch).mockReturnValue({ isLoading: false, isError: false, data: { items: [{ id: "customer-1", display_name: "First Page" }], page: 1, page_size: 25, total_count: 51, total_pages: 3 } } as never);
    render(<MemoryRouter><CreateJobPanel onCancel={vi.fn()} /></MemoryRouter>);
    expect(screen.getByText(/Showing 1 of 51 admitted Customers · page 1 of 3/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Next Customers" }));

    expect(useCustomerSearch).toHaveBeenLastCalledWith(expect.objectContaining({ page: 2, page_size: 25 }));
  });
});
