import { describe, expect, it, vi } from "vitest";

import { createServiceRequest, placeCalendarAppointment } from "./operations";
import { BookingConfirmationError, type ServiceRequestCreateInput } from "../types/operations";
import { activeCompanyId, apiClient } from "./client";

vi.mock("./client", () => ({ activeCompanyId: vi.fn(() => "company"), apiClient: { post: vi.fn() } }));

describe("operations API", () => {
  const scope = { branch_id: "branch", customer_id: "customer", service_location_id: "location" };
  const window = { arrival_window_start_at: "2030-01-01T14:00:00Z", arrival_window_end_at: "2030-01-01T16:00:00Z", expected_duration_minutes: 60 };
  const input: ServiceRequestCreateInput = {
    ...scope, ...window, request_id: "request-1", priority: "normal", job_type_code: null, capacity_units: "1.00",
    customer_reported_problem: null, internal_description: null,
  };
  const data = {
    request_id: input.request_id,
    job: { ...scope, company_id: "company", id: "job", job_number: "JOB-1" },
    appointment: { ...scope, ...window, arrival_window_start_at: "2030-01-01T09:00:00-05:00",
      company_id: "company", id: "appointment", appointment_number: "APT-1" },
  };

  it("verifies both records and accepts equivalent time zones", async () => {
    vi.mocked(apiClient.post).mockResolvedValue({ data });
    await expect(createServiceRequest(input)).resolves.toEqual(data);
    expect(apiClient.post).toHaveBeenCalledWith("/api/v1/operations/service-requests", input);
  });

  it.each([
    { request_id: "another" }, { job: null }, { appointment: null },
    { job: { ...data.job, company_id: "other" } }, { job: { ...data.job, service_location_id: "other" } },
    { appointment: { ...data.appointment, customer_id: "other" } },
    { appointment: { ...data.appointment, branch_id: "other" } },
    { appointment: { ...data.appointment, expected_duration_minutes: 15 } },
    { appointment: { ...data.appointment, arrival_window_start_at: window.arrival_window_end_at } },
  ])("withholds unconfirmed booking links for response %#", async changes => {
    vi.mocked(apiClient.post).mockResolvedValue({ data: { ...data, ...changes } });
    await expect(createServiceRequest(input)).rejects.toThrow(BookingConfirmationError);
  });

  it("drops a confirmation after switching companies", async () => {
    vi.mocked(activeCompanyId).mockReturnValueOnce("company").mockReturnValueOnce("other");
    vi.mocked(apiClient.post).mockResolvedValue({ data });
    await expect(createServiceRequest(input)).rejects.toThrow(BookingConfirmationError);
  });

  it("uses the atomic Calendar placement endpoint", async () => {
    const input = { request_id: "request-2", employee_id: "employee-1" } as never;
    vi.mocked(apiClient.post).mockResolvedValue({ data: {} });
    await placeCalendarAppointment("appointment-1", input);
    expect(apiClient.post).toHaveBeenCalledWith(
      "/api/v1/operations/appointments/appointment-1/calendar-placement",
      input,
    );
  });
});
