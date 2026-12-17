import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useJobs } from "../hooks/useJobs";
import { JobsRoute } from "./JobsRoute";

let permissions = new Set<string>();

vi.mock("../auth", () => ({
  useAuth: () => ({ activeCompany: { branches: [] } }),
  useHasPermission: (code: string) => permissions.has(code),
}));
vi.mock("../hooks/useJobs", () => ({
  useJobs: vi.fn(() => ({ isLoading: false, isError: false })),
}));
vi.mock("../components/jobs/CreateJobPanel", () => ({
  CreateJobPanel: () => <div>Create Job panel</div>,
}));

const renderRoute = (entry = "/jobs") => render(<MemoryRouter initialEntries={[entry]}><JobsRoute /></MemoryRouter>);

describe("JobsRoute authorization", () => {
  beforeEach(() => {
    permissions = new Set();
    vi.clearAllMocks();
  });

  it("disables the Job query without read authority", () => {
    renderRoute();
    expect(screen.getByText(/not authorized to view Jobs/i)).toBeVisible();
    expect(useJobs).toHaveBeenCalledWith(expect.any(Object), false);
  });

  it("does not expose creation to a read-only user", () => {
    permissions = new Set(["COMPANY_JOB_READ"]);
    renderRoute();
    expect(screen.getByRole("heading", { name: "Jobs" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Create Job" })).not.toBeInTheDocument();
    expect(useJobs).toHaveBeenCalledWith(expect.any(Object), true);
  });

  it("keeps the creation panel closed for a read-only location link", () => {
    permissions = new Set(["COMPANY_JOB_READ"]);
    renderRoute("/jobs?create=1&customerId=customer-1&locationId=location-1");
    expect(screen.queryByText("Create Job panel")).toBeNull();
    expect(screen.getByRole("link", { name: "Return to Customer" }))
      .toHaveAttribute("href", "/customers/customer-1#service-location-location-1");
  });

  it("exposes creation only with Job manage authority", () => {
    permissions = new Set(["COMPANY_JOB_READ", "COMPANY_JOB_MANAGE"]);
    renderRoute();
    expect(screen.getByRole("button", { name: "Create Job" })).toBeVisible();
  });

  it("filters existing Jobs by Customer and Service Location context", () => {
    permissions = new Set(["COMPANY_JOB_READ"]);
    renderRoute("/jobs?customerId=customer-1&locationId=location-1");
    expect(screen.getByText(/Showing only Jobs for the Customer and Service Location/)).toBeVisible();
    expect(screen.getByRole("link", { name: "Show all Jobs" })).toHaveAttribute("href", "/jobs");
    expect(useJobs).toHaveBeenCalledWith(expect.objectContaining({ customerId: "customer-1", serviceLocationId: "location-1" }), true);
  });
});
