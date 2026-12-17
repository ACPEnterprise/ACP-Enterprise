import { apiClient } from "./client";
import type {
  JobCancellationReason,
  JobCreateFromAppointmentInput,
  JobCreateInput,
  JobDetail,
  JobListParams,
  JobMutationResponse,
  JobPauseReason,
  JobReopeningReason,
  JobTrendGranularity,
  JobTrendResponse,
  JobVersionInput,
  PaginatedJobs,
} from "../types/jobs";

const JOBS_PATH = "/api/v1/jobs";

export async function listJobs(query: JobListParams): Promise<PaginatedJobs> {
  const response = await apiClient.get<PaginatedJobs>(JOBS_PATH, {
    // FastAPI consumes repeated keys (status=a&status=b).
    ...(query.status || query.priority || query.jobType ? { paramsSerializer: { indexes: null } } : {}),
    params: {
      search_text: query.searchText || undefined,
      status: query.status,
      priority: query.priority,
      job_type: query.jobType,
      branch_id: query.branchId,
      page: query.page,
      page_size: query.pageSize,
      sort_field: query.sortField,
      sort_direction: query.sortDirection,
      appointment_id: query.appointmentId,
      customer_id: query.customerId,
      service_location_id: query.serviceLocationId,
      completed_start_at: query.completedStartAt,
      completed_end_at: query.completedEndAt,
    },
  });
  if ((query.branchId || query.customerId || query.serviceLocationId) && !response.data.items.every(job =>
    (!query.branchId || job.branch_id === query.branchId)
    && (!query.customerId || job.customer_id === query.customerId)
    && (!query.serviceLocationId || job.service_location_id === query.serviceLocationId))) {
    throw new Error("Job history ownership mismatch");
  }
  return response.data;
}
export async function getCompletedJobTrend(
  start: string,
  end: string,
  granularity: JobTrendGranularity,
  branchId?: string,
): Promise<JobTrendResponse> {
  return (
    await apiClient.get<JobTrendResponse>(
      `${JOBS_PATH}/reporting/completed-trend`,
      {
        params: { start, end, granularity, branch_id: branchId || undefined },
      },
    )
  ).data;
}
export async function getJob(jobId: string): Promise<JobDetail> {
  const { data } = await apiClient.get<JobDetail>(`${JOBS_PATH}/${jobId}`);
  if (data.id !== jobId) throw new Error("Job identity mismatch");
  return data;
}
export async function createJob(
  input: JobCreateInput,
): Promise<JobMutationResponse> {
  return (await apiClient.post<JobMutationResponse>(JOBS_PATH, input)).data;
}
export async function createJobFromAppointment(
  input: JobCreateFromAppointmentInput,
): Promise<JobMutationResponse> {
  return (
    await apiClient.post<JobMutationResponse>(
      `${JOBS_PATH}/from-appointment`,
      input,
    )
  ).data;
}
type LifecycleInput = JobVersionInput & {
  reason_code?: JobPauseReason | JobCancellationReason | JobReopeningReason;
};
async function lifecycle(
  jobId: string,
  action: string,
  input: LifecycleInput,
): Promise<JobMutationResponse> {
  return (
    await apiClient.post<JobMutationResponse>(
      `${JOBS_PATH}/${jobId}/${action}`,
      input,
    )
  ).data;
}
export const activateJob = (jobId: string, input: JobVersionInput) =>
  lifecycle(jobId, "activate", input);
export const startJob = (jobId: string, input: JobVersionInput) =>
  lifecycle(jobId, "start", input);
export const pauseJob = (
  jobId: string,
  input: JobVersionInput & { reason_code: JobPauseReason },
) => lifecycle(jobId, "pause", input);
export const resumeJob = (jobId: string, input: JobVersionInput) =>
  lifecycle(jobId, "resume", input);
export const completeJob = (jobId: string, input: JobVersionInput) =>
  lifecycle(jobId, "complete", input);
export const cancelJob = (
  jobId: string,
  input: JobVersionInput & { reason_code: JobCancellationReason },
) => lifecycle(jobId, "cancel", input);
export const reopenJob = (
  jobId: string,
  input: JobVersionInput & { reason_code: JobReopeningReason },
) => lifecycle(jobId, "reopen", input);
