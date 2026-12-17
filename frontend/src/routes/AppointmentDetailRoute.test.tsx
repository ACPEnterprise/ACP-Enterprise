import { apiClient } from "../api/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useCustomerDetail } from "../hooks/useCustomers";
import {
  useCreateJobFromAppointment,
  useJobForAppointment,
} from "../hooks/useJobs";
import { useAppointment, useCancelAppointment } from "../hooks/useScheduling";
import {
  useDispatchAssignment,
  useDispatchAssignmentHistory,
  useEligibleTechnicians,
} from "../hooks/useDispatch";
import type { AppointmentDetail } from "../types/scheduling";
import { AppointmentDetailRoute } from "./AppointmentDetailRoute";

let permissions = new Set([
  "COMPANY_SCHEDULING_READ",
  "COMPANY_JOB_READ",
  "COMPANY_JOB_MANAGE",
  "COMPANY_CUSTOMER_READ",
  "COMPANY_DISPATCH_READ",
]);
vi.mock("../auth", () => ({
  useAuth: () => ({
    permissionCodes: [...permissions],
    activeCompany: {
      id: "company",
      branches: [{ id: "branch-1", name: "Main Branch", code: "MAIN" }],
    },
  }),
  useHasPermission: (code: string) => permissions.has(code),
}));
vi.mock("../hooks/useCustomers");
vi.mock("../hooks/useJobs");
vi.mock("../hooks/useScheduling");
vi.mock("../hooks/useDispatch");

const appointment = {
  company_id: "company",
  id: "appointment-1",
  appointment_number: "APT-000001",
  branch_id: "branch-1",
  customer_id: "customer-1",
  service_location_id: "location-1",
  status: "scheduled",
  arrival_window_start_at: "2026-07-24T13:00:00Z",
  arrival_window_end_at: "2026-07-24T15:00:00Z",
  expected_duration_minutes: 90,
  concurrency_version: 4,
} as AppointmentDetail;

const relatedJob = { id: "job-1", job_number: "JOB-000001", status: "ready",
  customer_id: appointment.customer_id, service_location_id: appointment.service_location_id,
  branch_id: appointment.branch_id };

function renderRoute(entry = "/appointments/appointment-1") {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route
          path="/appointments/:appointmentId"
          element={<QueryClientProvider client={new QueryClient()}><AppointmentDetailRoute /></QueryClientProvider>}
        />
      </Routes>
    </MemoryRouter>,
  );
}

describe("AppointmentDetailRoute", () => {
  const cancelMutate = vi.fn();
  beforeEach(() => {
    permissions = new Set([
      "COMPANY_SCHEDULING_READ",
      "COMPANY_SCHEDULING_MANAGE",
      "COMPANY_JOB_READ",
      "COMPANY_JOB_MANAGE",
      "COMPANY_CUSTOMER_READ",
      "COMPANY_DISPATCH_READ",
    ]);
    vi.clearAllMocks();
    vi.mocked(useAppointment).mockReturnValue({
      isLoading: false,
      isError: false,
      data: appointment,
    } as never);
    vi.mocked(useCancelAppointment).mockReturnValue({
      mutate: cancelMutate,
      isPending: false,
      error: null,
    } as never);
    vi.mocked(useCreateJobFromAppointment).mockReturnValue({
      mutate: vi.fn(),
      isPending: false,
      error: null,
    } as never);
    vi.mocked(useDispatchAssignment).mockReturnValue({
      isLoading: false,
      data: undefined,
    } as never);
    vi.mocked(useDispatchAssignmentHistory).mockReturnValue({
      isLoading: false,
      data: [],
    } as never);
    vi.mocked(useEligibleTechnicians).mockReturnValue({
      isLoading: false,
      data: [],
    } as never);
    vi.mocked(useCustomerDetail).mockReturnValue({
      data: {
        id: "customer-1",
        first_name: "Alex",
        last_name: "Taylor",
        business_name: null,
        properties: [
          {
            id: "location-1",
            customer_id: "customer-1",
            address_line_1: "10 Main Street",
            address_line_2: null,
            city: "Albany",
            state: "NY",
            postal_code: "12207",
          },
        ],
      },
    } as never);
  });
  it("binds imported job history to the appointment and withholds a mismatched response", async () => {
    vi.mocked(useJobForAppointment).mockReturnValue({ data: { items: [relatedJob], total_count: 1 } } as never);
    const data = {
      contract: "hcp-service-history/v1", mutation_authority: "none", branch_id: appointment.branch_id,
      native_job_id: relatedJob.id, native_job_number: relatedJob.job_number, native_customer_id: appointment.customer_id,
      native_location_id: appointment.service_location_id, source_customer_id: "hcp", source_job_id: "repair",
      source_location_id: "site", source_manifest_sha256: "a".repeat(64), locations: [],
      jobs: [{ source_id: "repair", notes: ["Imported repair"], address: { source_id: "site" }, attachments: [],
        appointments: [{ source_id: "old-visit", start: "2026-01-01" }] }],
    };
    const get = vi.spyOn(apiClient, "get")
      .mockResolvedValueOnce({ data: { ...data, native_appointment_id: "another" } } as never)
      .mockResolvedValueOnce({ data: { ...data, native_appointment_id: appointment.id } } as never);
    try {
      renderRoute();
      expect(get).not.toHaveBeenCalled();
      await userEvent.click(screen.getByText("View imported history for JOB-000001"));
      expect(await screen.findByText("Retry service history")).toBeVisible();
      expect(screen.queryByText(/Imported repair|old-visit/)).toBeNull();
      expect(screen.getByRole("link", { name: "Open Job" })).toBeVisible();
      expect(screen.getByRole("button", { name: "Cancel appointment" })).toBeVisible();
      await userEvent.click(screen.getByText("Retry service history"));
      expect(await screen.findByText("Job note · Imported repair")).toBeVisible();
      expect(screen.getByText(/Appointment old-visit/)).toBeVisible();
      expect(get).toHaveBeenCalledWith("/api/v1/migration/source-history/service/jobs/job-1",
        expect.objectContaining({ params: { customer_id: appointment.customer_id, location_id: appointment.service_location_id,
          appointment_id: appointment.id, job_number: relatedJob.job_number } }));
    } finally { get.mockRestore(); }
  });

  it("keeps customer files read-only for scheduling managers and retries without losing the appointment", async () => {
    vi.mocked(useJobForAppointment).mockReturnValue({ data: { items: [], total_count: 0 } } as never);
    const get = vi.spyOn(apiClient, "get").mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValue({ data: { items: [], has_more: false } });
    try {
      renderRoute();
      await userEvent.click(screen.getByText("Customer photos and documents"));
      expect(await screen.findByText(/Could not load customer files/)).toBeVisible();
      expect(screen.getByRole("button", { name: "Cancel appointment" })).toBeVisible();
      await userEvent.click(screen.getByText("Refresh files"));
      expect(await screen.findByText("No files match these filters.")).toBeVisible();
      expect(get).toHaveBeenLastCalledWith("/api/v1/customers/customer-1/files",
        expect.objectContaining({ params: expect.objectContaining({ branch_id: "branch-1", page: 1, location_id: "location-1" }) }));
      expect(screen.queryByText("Add photo or document")).toBeNull();
      expect(screen.getByRole("option", { name: /10 Main Street/ })).toHaveValue("location-1");
    } finally {
      get.mockRestore();
    }
  });
  it("requires confirmation and submits the controlled cancellation reason", async () => {
    vi.mocked(useJobForAppointment).mockReturnValue({ isLoading: false, isError: false, data: { items: [], total_count: 0 } } as never);
    renderRoute();
    await userEvent.selectOptions(screen.getByLabelText("Cancellation reason"), "scheduling_conflict");
    await userEvent.click(screen.getByRole("button", { name: "Cancel appointment" }));
    expect(cancelMutate).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog", { name: "Cancel this appointment?" })).toHaveTextContent("related job is not canceled");
    await userEvent.click(screen.getByRole("button", { name: "Confirm cancellation" }));
    expect(cancelMutate).toHaveBeenCalledWith(
      {
        appointmentId: "appointment-1",
        input: { expected_version: 4, reason_code: "scheduling_conflict" },
      },
      expect.objectContaining({ onSuccess: expect.any(Function), onError: expect.any(Function) }),
    );
  });

  it("does not expose cancellation to a scheduling reader", () => {
    permissions = new Set(["COMPANY_SCHEDULING_READ"]);
    vi.mocked(useJobForAppointment).mockReturnValue({ isLoading: false, isError: false } as never);
    renderRoute();
    expect(screen.queryByRole("button", { name: "Cancel appointment" })).not.toBeInTheDocument();
  });
  it("shows the authoritative related Job and navigates by business number", () => {
    vi.mocked(useJobForAppointment).mockReturnValue({
      isLoading: false,
      isError: false,
      data: {
        items: [relatedJob], total_count: 1,
      },
    } as never);
    renderRoute();
    expect(
      screen.getByRole("heading", { name: "APT-000001" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "JOB-000001" })).toHaveAttribute(
      "href",
      "/jobs/job-1",
    );
    expect(
      screen.queryByRole("button", { name: "Create Job" }),
    ).not.toBeInTheDocument();
  });
  it("shows versioned Scheduling history and direct Customer and Location navigation", () => {
    vi.mocked(useAppointment).mockReturnValue({
      isLoading: false,
      isError: false,
      data: {
        ...appointment,
        concurrency_version: 4,
        reschedule_count: 2,
        rescheduled_at: "2026-07-23T14:00:00Z",
        updated_at: "2026-07-23T14:00:00Z",
      },
    } as never);
    vi.mocked(useJobForAppointment).mockReturnValue({
      isLoading: false,
      isError: false,
      data: {
        items: [relatedJob], total_count: 1,
      },
    } as never);
    renderRoute(
      "/appointments/appointment-1?returnTo=%2Fscheduling%3Fdate%3D2026-07-24",
    );
    expect(screen.getByText("Scheduling history and source")).toBeVisible();
    expect(
      screen.getByText("Source identity is not exposed by this read contract"),
    ).toBeVisible();
    expect(screen.getByRole("link", { name: "Open Customer" })).toHaveAttribute(
      "href",
      expect.stringContaining("returnTo="),
    );
    expect(screen.getByRole("link", { name: "Open Location" })).toHaveAttribute(
      "href",
      expect.stringContaining("#service-location-location-1"),
    );
  });
  it("shows assignment, crew, Workforce readiness, and durable actor history", () => {
    vi.mocked(useJobForAppointment).mockReturnValue({
      isLoading: false,
      isError: false,
      data: { items: [], total_count: 0 },
    } as never);
    vi.mocked(useDispatchAssignment).mockReturnValue({
      isLoading: false,
      data: {
        primary_employee_name: "Melvin Santiago",
        status: "assigned",
        arrival_state: "pending",
        version: 3,
        crew_members: [
          {
            id: "crew-1",
            employee_id: "employee-2",
            display_name: "Adam Mari",
          },
        ],
      },
    } as never);
    vi.mocked(useEligibleTechnicians).mockReturnValue({
      data: [
        {
          employee_id: "employee-3",
          display_name: "Dakota Wilcox",
          eligible: false,
          reasons: ["availability_unknown"],
        },
      ],
    } as never);
    vi.mocked(useDispatchAssignmentHistory).mockReturnValue({
      data: [
        {
          event_type: "replaced",
          prior_status: "assigned",
          new_status: "assigned",
          actor_display_name: "Lianne Hernandez",
          reason: "Coverage change",
          version: 3,
          occurred_at: "2026-07-23T14:00:00Z",
        },
      ],
    } as never);
    renderRoute();
    expect(screen.getByText("Melvin Santiago")).toBeVisible();
    expect(screen.getByText("Adam Mari")).toBeVisible();
    expect(screen.getByText(/AVAILABILITY NOT READY/)).toBeVisible();
    expect(screen.getByText(/Lianne Hernandez/)).toBeVisible();
    expect(screen.getByText(/Coverage change/)).toBeVisible();
  });
  it("does not present a released technician as the current assignment", () => {
    vi.mocked(useJobForAppointment).mockReturnValue({
      isLoading: false,
      isError: false,
      data: { items: [], total_count: 0 },
    } as never);
    vi.mocked(useDispatchAssignment).mockReturnValue({
      isLoading: false,
      data: {
        primary_employee_name: "Former Technician",
        status: "released",
        arrival_state: "pending",
        released_at: "2026-07-23T14:00:00Z",
        version: 4,
        crew_members: [],
      },
    } as never);
    renderRoute();
    expect(
      screen.getByText(
        "No current technician assignment is active for this Appointment.",
      ),
    ).toBeVisible();
    expect(
      screen.getByText(/Latest retained assignment history: released/),
    ).toBeVisible();
    expect(screen.queryByText("Former Technician")).not.toBeInTheDocument();
  });
  it("preserves a validated Scheduling return path through Appointment and Job detail", () => {
    vi.mocked(useJobForAppointment).mockReturnValue({
      isLoading: false,
      isError: false,
      data: {
        items: [relatedJob], total_count: 1,
      },
    } as never);
    renderRoute(
      "/appointments/appointment-1?returnTo=%2Fscheduling%3Fdate%3D2026-08-13%26view%3Dmonth",
    );
    expect(
      screen.getByRole("link", { name: "Back to Scheduling" }),
    ).toHaveAttribute("href", "/scheduling?date=2026-08-13&view=month");
    expect(screen.getByRole("link", { name: "Open Job" })).toHaveAttribute(
      "href",
      "/jobs/job-1?returnTo=%2Fscheduling%3Fdate%3D2026-08-13%26view%3Dmonth",
    );
  });
  it.each([
    ["customer-1", "Back to Customer", "/customers/customer-1"],
    ["customer-2", "Back to Scheduling", "/scheduling"],
    ["customer-1%23service-location-location-1", "Back to Customer", "/customers/customer-1#service-location-location-1"],
    ["customer-1%23service-location-other", "Back to Customer", "/customers/customer-1"],
  ])("checks the appointment owner for a return to %s", (id, label, href) => {
    vi.mocked(useJobForAppointment).mockReturnValue({
      isLoading: false, isError: false, data: { items: [], total_count: 0 },
    } as never);
    renderRoute(`/appointments/appointment-1?returnTo=%2Fcustomers%2F${id}`);
    expect(screen.getByRole("link", { name: label })).toHaveAttribute("href", href);
  });

  it("rejects a foreign return URL", () => {
    vi.mocked(useJobForAppointment).mockReturnValue({
      isLoading: false,
      isError: false,
      data: { items: [], total_count: 0 },
    } as never);
    renderRoute(
      "/appointments/appointment-1?returnTo=https%3A%2F%2Fevil.example%2Fsteal",
    );
    expect(
      screen.getByRole("link", { name: "Back to Scheduling" }),
    ).toHaveAttribute("href", "/scheduling");
  });
  it.each([{ company_id: "other" }, { branch_id: "other" }, { id: "other" }])(
    "withholds a different appointment and its linked records %j", override => {
      vi.mocked(useAppointment).mockReturnValue({ data: { ...appointment, ...override } } as never);
      vi.mocked(useJobForAppointment).mockReturnValue({ data: { items: [relatedJob], total_count: 1 } } as never);
      renderRoute();
      expect(screen.getByText("Appointment details unavailable")).toBeVisible();
      expect(screen.queryByText("Alex Taylor")).toBeNull();
      expect(screen.queryByText("Customer photos and documents")).toBeNull();
      expect(useCustomerDetail).toHaveBeenCalledWith("customer-1", false);
      expect(useJobForAppointment).toHaveBeenCalledWith("appointment-1", false);
    },
  );
  it.each([{ customer_id: "other" }, { branch_id: "other" }, { service_location_id: "other" }, { total_count: 2 }])(
    "keeps the appointment usable while a disputed link is rechecked %j", async override => {
      const refetch = vi.fn();
      vi.mocked(useJobForAppointment).mockReturnValue({ refetch, data: {
        items: [{ ...relatedJob, ...override }], total_count: override.total_count ?? 1,
      } } as never);
      renderRoute();
      expect(screen.queryByText("JOB-000001")).toBeNull();
      expect(screen.queryByText(/View imported history/)).toBeNull();
      expect(screen.queryByRole("button", { name: "Create Job" })).toBeNull();
      expect(screen.getByRole("link", { name: "Open Location" })).toBeVisible();
      await userEvent.click(screen.getByText("Retry related job"));
      expect(refetch).toHaveBeenCalledOnce();
    },
  );
  it("ignores cached customer and job data when access is lost", () => {
    permissions = new Set(["COMPANY_SCHEDULING_READ", "COMPANY_JOB_MANAGE"]);
    vi.mocked(useJobForAppointment).mockReturnValue({ data: { items: [relatedJob], total_count: 1 } } as never);
    renderRoute();
    expect(screen.queryByText("Alex Taylor")).toBeNull();
    expect(screen.queryByText(/10 Main Street/)).toBeNull();
    expect(screen.queryByText("JOB-000001")).toBeNull();
    expect(screen.queryByRole("button", { name: "Create Job" })).toBeNull();
    expect(screen.getByText("Customer details unavailable")).toBeVisible();
  });
  it("never reuses an open creation draft after access changes", async () => {
    vi.mocked(useJobForAppointment).mockReturnValue({ data: { items: [], total_count: 0 } } as never);
    const page = () => <MemoryRouter initialEntries={["/appointments/appointment-1"]}>
      <Routes><Route path="/appointments/:appointmentId" element={<AppointmentDetailRoute />} /></Routes>
    </MemoryRouter>;
    const view = render(page());
    await userEvent.click(screen.getByRole("button", { name: "Create Job" }));
    expect(screen.getByText("Create Job from APT-000001")).toBeVisible();
    vi.mocked(useJobForAppointment).mockReturnValue({ data: { items: [], total_count: 0 }, isFetching: true } as never);
    view.rerender(page());
    expect(screen.getByText("Create Job from APT-000001").closest("fieldset")).toBeDisabled();
    permissions.delete("COMPANY_JOB_MANAGE");
    view.rerender(page());
    permissions.add("COMPANY_JOB_MANAGE");
    vi.mocked(useJobForAppointment).mockReturnValue({ data: { items: [], total_count: 0 } } as never);
    view.rerender(page());
    expect(screen.queryByText("Create Job from APT-000001")).toBeNull();
  });
  it("offers creation for an eligible unlinked Appointment", async () => {
    vi.mocked(useJobForAppointment).mockReturnValue({
      isLoading: false,
      isError: false,
      data: { items: [], total_count: 0 },
    } as never);
    renderRoute();
    expect(
      screen.getByText("No Job has been created from this Appointment."),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Create Job" }));
    expect(
      screen.getByRole("heading", { name: "Create Job from APT-000001" }),
    ).toBeInTheDocument();
  });
  it("keeps Appointment rendering intact when Job relationship access is denied", () => {
    vi.mocked(useJobForAppointment).mockReturnValue({
      isLoading: false,
      isError: true,
      error: new Error("denied"),
    } as never);
    renderRoute();
    expect(
      screen.getByRole("heading", { name: "APT-000001" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create Job" })).toBeNull();
    expect(
      screen.getByText(
        "Related Job information is unavailable with your current access.",
      ),
    ).toBeInTheDocument();
  });
  it("does not request an Appointment without scheduling read authority", () => {
    permissions = new Set();
    vi.mocked(useJobForAppointment).mockReturnValue({
      isLoading: false,
    } as never);
    renderRoute();
    expect(
      screen.getByText(/not authorized to view this Appointment/i),
    ).toBeVisible();
    expect(useAppointment).toHaveBeenCalledWith("appointment-1", false);
    expect(useJobForAppointment).toHaveBeenCalledWith("appointment-1", false);
  });
  it("does not compose Customer or Job authority into scheduling read", () => {
    permissions = new Set(["COMPANY_SCHEDULING_READ"]);
    vi.mocked(useJobForAppointment).mockReturnValue({
      isLoading: false,
      isError: false,
    } as never);
    renderRoute();
    expect(screen.getByRole("heading", { name: "APT-000001" })).toBeVisible();
    expect(useJobForAppointment).toHaveBeenCalledWith("appointment-1", false);
    expect(useCustomerDetail).toHaveBeenCalledWith("customer-1", false);
    expect(useDispatchAssignment).toHaveBeenCalledWith("appointment-1", false);
    expect(
      screen.getByText("Job details require Job read authority."),
    ).toBeVisible();
    expect(
      screen.queryByRole("button", { name: "Create Job" }),
    ).not.toBeInTheDocument();
  });
});
