import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";

import * as auth from "../auth";
import * as jobHooks from "../hooks/useJobs";
import { JobsRoute } from "./JobsRoute";

vi.mock("../auth");
vi.mock("../hooks/useJobs");

describe("JobsRoute Customer context", () => {
  it("retains the service location when opening work on mobile or desktop", () => {
    vi.mocked(auth.useHasPermission).mockReturnValue(true);
    vi.mocked(auth.useAuth).mockReturnValue({ activeCompany: { branches: [] } } as never);
    vi.mocked(jobHooks.useJobs).mockReturnValue({ data: { items: [{
      id: "job-1", job_number: "JOB-1", customer_id: "customer-1", service_location_id: "site-2",
      status: "ready", priority: "normal", updated_at: "2026-01-01",
    }], page: 1, total_pages: 1 } } as never);
    render(<MemoryRouter initialEntries={["/jobs?customerId=customer-1&locationId=site-2"]}><JobsRoute /></MemoryRouter>);
    const links = screen.getAllByRole("link", { name: "JOB-1" });
    expect(links).toHaveLength(2);
    for (const link of links) {
      expect(link).toHaveAttribute("href", "/jobs/job-1?returnTo=%2Fcustomers%2Fcustomer-1%23service-location-site-2");
    }
  });

  it("filters the paginated Job workspace to the Customer selected on Customer detail", () => {
    vi.mocked(auth.useHasPermission).mockImplementation((permission) => permission === "COMPANY_JOB_READ");
    vi.mocked(auth.useAuth).mockReturnValue({ activeCompany: { branches: [] } } as never);
    vi.mocked(jobHooks.useJobs).mockReturnValue({ data: { items: [], page: 1, page_size: 20, total_count: 0, total_pages: 0 }, isLoading: false, isError: false } as never);
    render(<MemoryRouter initialEntries={["/jobs?customerId=customer-1"]}><JobsRoute /></MemoryRouter>);
    expect(jobHooks.useJobs).toHaveBeenCalledWith(expect.objectContaining({ customerId: "customer-1" }), true);
    expect(screen.getByRole("link", { name: "Return to Customer" })).toHaveAttribute("href", "/customers/customer-1");
  });
});
