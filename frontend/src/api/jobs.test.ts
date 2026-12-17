import axios from "axios";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiClient } from "./client";
import {
  activateJob,
  cancelJob,
  completeJob,
  createJob,
  createJobFromAppointment,
  getCompletedJobTrend,
  getJob,
  listJobs,
  pauseJob,
  reopenJob,
  resumeJob,
  startJob,
} from "./jobs";

vi.mock("./client", () => ({ apiClient: { get: vi.fn(), post: vi.fn() } }));
const get = vi.mocked(apiClient.get);
const post = vi.mocked(apiClient.post);

describe("Jobs API", () => {
  beforeEach(() => vi.clearAllMocks());
  it("serializes all customer job states under the backend status parameter", async () => {
    get.mockResolvedValueOnce({ data: { items: [] } });
    await listJobs({ customerId: "customer-1", status: ["completed", "cancelled"], page: 1, pageSize: 25, sortField: "updated_at", sortDirection: "desc" });
    const [url, config] = get.mock.calls[0];
    const params = new URL(axios.getUri({ ...config, url }), "https://example.test").searchParams;
    expect(params.getAll("status")).toEqual(["completed", "cancelled"]);
    expect(params.has("status[]")).toBe(false);
    expect(params.get("customer_id")).toBe("customer-1");
  });

  it("withholds jobs from a different customer or location and rejects the wrong job detail", async () => {
    const query = { customerId: "c", serviceLocationId: "s", page: 1, pageSize: 20 };
    for (const [customer_id, service_location_id] of [["other", "s"], ["c", "other"]]) {
      get.mockResolvedValueOnce({ data: { items: [{ customer_id, service_location_id }] } });
      await expect(listJobs(query)).rejects.toThrow("ownership mismatch");
    }
    get.mockResolvedValueOnce({ data: { items: [{ branch_id: "other" }] } });
    await expect(listJobs({ branchId: "main", page: 1, pageSize: 20 })).rejects.toThrow("ownership mismatch");
    get.mockResolvedValueOnce({ data: { id: "other" } });
    await expect(getJob("job-1")).rejects.toThrow("identity mismatch");
  });

  it("maps list filters and detail to the canonical endpoint", async () => {
    get.mockResolvedValueOnce({
      data: {
        items: [],
        page: 2,
        page_size: 20,
        total_count: 0,
        total_pages: 0,
      },
    });
    await listJobs({
      searchText: " boiler ",
      status: ["ready"],
      priority: ["urgent"],
      jobType: ["repair"],
      branchId: "branch-1",
      customerId: "customer-1",
      serviceLocationId: "location-1",
      page: 2,
      pageSize: 20,
      sortField: "priority",
      sortDirection: "asc",
    });
    expect(get).toHaveBeenCalledWith("/api/v1/jobs", {
      paramsSerializer: { indexes: null },
      params: expect.objectContaining({
        search_text: " boiler ",
        status: ["ready"],
        priority: ["urgent"],
        branch_id: "branch-1",
        customer_id: "customer-1",
        service_location_id: "location-1",
        page: 2,
      }),
    });
    get.mockResolvedValueOnce({ data: { id: "job-1" } });
    await getJob("job-1");
    expect(get).toHaveBeenLastCalledWith("/api/v1/jobs/job-1");
  });
  it("uses one canonical URL family for create and lifecycle requests", async () => {
    post.mockResolvedValue({ data: { id: "job-1" } });
    await createJob({
      branch_id: "b",
      customer_id: "c",
      service_location_id: "l",
    });
    await activateJob("job-1", { expected_version: 1 });
    await startJob("job-1", { expected_version: 2 });
    await pauseJob("job-1", { expected_version: 3, reason_code: "weather" });
    await resumeJob("job-1", { expected_version: 4 });
    await completeJob("job-1", { expected_version: 5 });
    await cancelJob("job-1", { expected_version: 1, reason_code: "duplicate" });
    await reopenJob("job-1", {
      expected_version: 6,
      reason_code: "correction_required",
    });
    expect(post.mock.calls.map(([url]) => url)).toEqual([
      "/api/v1/jobs",
      "/api/v1/jobs/job-1/activate",
      "/api/v1/jobs/job-1/start",
      "/api/v1/jobs/job-1/pause",
      "/api/v1/jobs/job-1/resume",
      "/api/v1/jobs/job-1/complete",
      "/api/v1/jobs/job-1/cancel",
      "/api/v1/jobs/job-1/reopen",
    ]);
  });
  it("uses the Jobs-owned create-from-Appointment endpoint and relationship filter", async () => {
    post.mockResolvedValueOnce({ data: { id: "job-1" } });
    await createJobFromAppointment({
      appointment_id: "appointment-1",
      priority: "urgent",
    });
    expect(post).toHaveBeenCalledWith("/api/v1/jobs/from-appointment", {
      appointment_id: "appointment-1",
      priority: "urgent",
    });
    get.mockResolvedValueOnce({
      data: {
        items: [],
        page: 1,
        page_size: 1,
        total_count: 0,
        total_pages: 0,
      },
    });
    await listJobs({ appointmentId: "appointment-1", page: 1, pageSize: 1 });
    expect(get).toHaveBeenCalledWith("/api/v1/jobs", {
      params: expect.objectContaining({ appointment_id: "appointment-1" }),
    });
  });
  it("preserves exact completed-job reporting scope", async () => {
    get.mockResolvedValueOnce({ data: { points: [] } });
    await getCompletedJobTrend("2026-09-01", "2026-09-22", "day", "branch-1");
    expect(get).toHaveBeenCalledWith("/api/v1/jobs/reporting/completed-trend", {
      params: {
        start: "2026-09-01",
        end: "2026-09-22",
        granularity: "day",
        branch_id: "branch-1",
      },
    });
  });
});
