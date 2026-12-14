import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useTechnicianField } from "../hooks/useTechnicianField";
import { TechnicianJobRoute } from "./TechnicianJobRoute";

vi.mock("../hooks/useTechnicianField", () => ({ useTechnicianField: vi.fn() }));
vi.mock("../auth", () => ({ useHasPermission: vi.fn(() => false) }));
vi.mock("../hooks/useInventory", () => ({
  useInventory: vi.fn(() => ({ data: undefined, isLoading: false, isError: false })),
  useInventoryMutations: vi.fn(() => ({ issueMaterial: { isPending: false, isError: false, mutate: vi.fn() } })),
  useJobMaterials: vi.fn(() => ({ data: undefined, isLoading: false, isError: false })),
}));

const mutate = vi.fn();
const state = {
  job_id: "job-1", assignment_id: "assignment-1", appointment_id: "appointment-1",
  job_number: "JOB-000001", job_status: "in_progress", job_type_code: "repair", priority: "normal",
  customer_display_name: "Jamie Customer", contact_display_name: "Jamie Customer",
  contact_phone: "555-0100", contact_email: "jamie@example.com",
  service_location_label: "12 Main St, Towson, MD 21204",
  customer_reported_problem: "Leaking fixture", internal_description: "Inspect and repair",
  window_start_at: "2026-11-14T14:00:00Z", window_end_at: "2026-11-14T16:00:00Z",
  job_version: 3, appointment_version: 2, active_activity: "working" as const,
  visit_finished: false, work_summary_recorded: false, customer_disposition: null,
  completion_ready: false, requirement_snapshot_version: null,
  missing_requirements: ["work_performed_summary"], commercial_authorization: "missing" as const,
  non_billable_reason: null, invoice_handoff_status: null, invoice_id: null,
};

describe("Technician Job activity", () => {
  const renderRoute = () => render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={["/technician/jobs/job-1"]}>
        <Routes><Route path="/technician/jobs/:jobId" element={<TechnicianJobRoute />} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );

  beforeEach(() => {
    mutate.mockReset();
    vi.mocked(useTechnicianField).mockReturnValue({
      state: { data: state, isLoading: false, isError: false },
      jobClock: { data: { active: false }, isLoading: false, isError: false },
      jobClockMutation: { mutate: vi.fn(), isPending: false, isError: false },
      activity: { mutate, isError: false }, continuation: { mutate: vi.fn(), isError: false },
      lifecycle: { mutate: vi.fn(), isError: false },
      note: { mutate: vi.fn(), isPending: false, isError: false },
    } as never);
  });

  it("keeps Job activity separate from paid workday and records Parts Run", async () => {
    renderRoute();
    expect(screen.getByText(/does not clock you in or out/i)).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Parts Run" }));
    expect(mutate).toHaveBeenCalledWith({ action: "change", activity: "parts_run", jobVersion: 3, appointmentVersion: 2 });
  });

  it("keeps assigned customer and Job context usable at mobile scale", () => {
    renderRoute();
    expect(screen.getByRole("heading", { name: "Jamie Customer" })).toBeVisible();
    expect(screen.getByText("12 Main St, Towson, MD 21204")).toBeVisible();
    expect(screen.getByRole("link", { name: "Call customer" })).toHaveAttribute("href", "tel:555-0100");
    expect(screen.getByText("Leaking fixture")).toBeVisible();
    expect(screen.getByLabelText("Work performed")).toBeVisible();
  });
});
