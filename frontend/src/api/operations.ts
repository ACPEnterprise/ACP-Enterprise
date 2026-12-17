import { BookingConfirmationError } from "../types/operations";
import { activeCompanyId, apiClient } from "./client";
import type {
  ServiceRequestCreateInput,
  ServiceRequestResult,
  ExistingJobScheduleInput,
  ExistingJobScheduleResult,
  CalendarPlacementInput,
  CalendarPlacementResult,
} from "../types/operations";

export async function createServiceRequest(
  input: ServiceRequestCreateInput,
): Promise<ServiceRequestResult> {
  const company = activeCompanyId();
  if (!company) throw new Error("Select a company before booking.");
  const { data } = await apiClient.post<ServiceRequestResult>("/api/v1/operations/service-requests", input);
  const owns = (row: ServiceRequestResult["appointment"] | ServiceRequestResult["job"]) =>
    typeof row?.id === "string" && row.id.trim() && row.company_id === company
    && row.branch_id === input.branch_id && row.customer_id === input.customer_id
    && row.service_location_id === input.service_location_id;
  if (activeCompanyId() !== company || data?.request_id !== input.request_id
    || !owns(data.appointment) || !owns(data.job)
    || !data.appointment.appointment_number || !data.job.job_number
    || Date.parse(data.appointment.arrival_window_start_at) !== Date.parse(input.arrival_window_start_at)
    || Date.parse(data.appointment.arrival_window_end_at) !== Date.parse(input.arrival_window_end_at)
    || data.appointment.expected_duration_minutes !== input.expected_duration_minutes) {
    throw new BookingConfirmationError();
  }
  return data;
}

export async function placeCalendarAppointment(
  appointmentId: string,
  input: CalendarPlacementInput,
): Promise<CalendarPlacementResult> {
  return (
    await apiClient.post<CalendarPlacementResult>(
      `/api/v1/operations/appointments/${appointmentId}/calendar-placement`,
      input,
    )
  ).data;
}

export async function scheduleExistingJob(
  jobId: string,
  input: Omit<ExistingJobScheduleInput, "employee_id">,
): Promise<ExistingJobScheduleResult> {
  return (
    await apiClient.post<ExistingJobScheduleResult>(
      `/api/v1/operations/jobs/${jobId}/schedule`,
      input,
    )
  ).data;
}
