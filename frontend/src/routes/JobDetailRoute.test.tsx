import { createHash, webcrypto } from "node:crypto";
import { apiClient } from "../api/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useJob } from "../hooks/useJobs";
import type { JobDetail } from "../types/jobs";
import { JobDetailRoute } from "./JobDetailRoute";

let permissions = new Set(["COMPANY_JOB_READ", "COMPANY_JOB_EXECUTE"]);
vi.mock("../auth", () => ({ useAuth: () => ({ activeCompany: { id: "company", branches: [{ id: "branch-1", name: "Main Branch", code: "MAIN" }] } }), useHasPermission: (code: string) => permissions.has(code) }));
vi.mock("../hooks/useJobs");
vi.mock("../components/jobs/LifecycleActionButtons", () => ({ LifecycleActionButtons: () => <div>Lifecycle controls</div> }));
vi.mock("../components/jobs/JobCompletionStatus", () => ({ JobCompletionStatus: () => <div>Completion status</div> }));
vi.mock("../components/jobs/ScheduleJobPanel", () => ({ ScheduleJobPanel: () => <div>Schedule Job panel</div> }));

const job = { service_location_id: "location-1", company_id: "company", customer_id: "customer-1", id: "job-1", job_number: "JOB-000001", branch_id: "branch-1", status: "ready", priority: "high", concurrency_version: 2, job_type_code: "repair", customer_reported_problem: "No heat", internal_description: "Inspect furnace", created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-02T00:00:00Z", activated_at: "2026-01-02T00:00:00Z", started_at: null, paused_at: null, pause_reason_code: null, completed_at: null, completed_by_user_id: null, cancelled_at: null, cancelled_by_user_id: null, cancellation_reason_code: null, customer: { id: "customer-1", customer_number: "CUS-1", display_name: "Taylor Home" }, service_location: { id: "location-1", nickname: "Home", address_line_1: "10 Main", address_line_2: null, city: "Albany", state: "NY", postal_code: "12207", country: "US" }, appointments: [] } as unknown as JobDetail;
function renderRoute(entry = "/jobs/job-1") { const client = new QueryClient(); return render(<MemoryRouter initialEntries={[entry]}><QueryClientProvider client={client}><Routes><Route path="/jobs/:jobId" element={<JobDetailRoute />} /></Routes></QueryClientProvider></MemoryRouter>); }

describe("JobDetailRoute", () => {
  beforeEach(() => {
    permissions = new Set(["COMPANY_JOB_READ", "COMPANY_JOB_EXECUTE"]);
    vi.clearAllMocks();
  });
  it("opens exact imported job documents independently of the saved file panel and rechecks on reopen", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    vi.mocked(useJob).mockReturnValue({ data: job } as never);
    const data = {
      contract: "hcp-service-history/v1", mutation_authority: "none", branch_id: job.branch_id,
      native_job_id: job.id, native_job_number: job.job_number, native_customer_id: job.customer_id,
      native_location_id: job.service_location_id, source_customer_id: "hcp", source_job_id: "repair",
      source_location_id: "site", source_manifest_sha256: "a".repeat(64), locations: [],
      jobs: [{ source_id: "repair", notes: ["Original notes"], address: { source_id: "site" },
        attachments: [{ source_id: "plan", file_name: "original.pdf", body_available: false, status: "UNRESOLVED" }] }],
    };
    const get = vi.spyOn(apiClient, "get").mockResolvedValueOnce({ data } as never)
      .mockRejectedValueOnce(new Error("Job link changed"));
    try {
      renderRoute();
      expect(get).not.toHaveBeenCalled();
      fireEvent.click(screen.getByText("View imported history for JOB-000001"));
      expect(await screen.findByText("Job note · Original notes")).toBeVisible();
      fireEvent.click(screen.getByText("Job photos and documents (1)"));
      expect(screen.getByText(/original.pdf/)).toBeVisible();
      expect(get).toHaveBeenCalledWith("/api/v1/migration/source-history/service/jobs/job-1",
        expect.objectContaining({ params: { customer_id: job.customer_id, location_id: job.service_location_id,
          job_number: job.job_number } }));
      fireEvent.click(screen.getByText("Hide imported history for JOB-000001"));
      fireEvent.click(screen.getByText("View imported history for JOB-000001"));
      expect(await screen.findByText("Retry service history")).toBeVisible();
      expect(screen.queryByText(/Original notes|original.pdf/)).toBeNull();
      expect(screen.getByText("Lifecycle controls")).toBeVisible();
      expect(screen.getByText("Customer photos and documents")).toBeVisible();
      expect(get).toHaveBeenCalledTimes(2);
    } finally { get.mockRestore(); }
  });

  it("loads only the job customer's branch files on demand and allows customer managers to upload", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_CUSTOMER_MANAGE");
    vi.mocked(useJob).mockReturnValue({ data: job } as never);
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { items: [], has_more: false } });
    const file = new File(["abc"], "inspection.pdf", { type: "application/pdf" });
    Object.defineProperty(file, "arrayBuffer", { value: async () => new TextEncoder().encode("abc").buffer });
    vi.stubGlobal("crypto", webcrypto);
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ status: 201, data: {
      id: "doc", customer_id: job.customer_id, branch_id: job.branch_id, location_ids: ["location-1"],
      filename: file.name, media_type: file.type, size_bytes: file.size, created_at: "2026-12-16T08:00:00Z",
      sha256: createHash("sha256").update("abc").digest("hex"),
    } });
    try {
      renderRoute();
      expect(get).not.toHaveBeenCalled();
      fireEvent.click(screen.getByText("Customer photos and documents"));
      expect(await screen.findByText("No files match these filters.")).toBeVisible();
      expect(get).toHaveBeenCalledWith("/api/v1/customers/customer-1/files",
        expect.objectContaining({ params: expect.objectContaining({ branch_id: "branch-1", page: 1, location_id: "location-1" }) }));
      expect(screen.getByRole("button", { name: "Add photo or document" })).toBeEnabled();
      expect(screen.getByLabelText("File location")).toHaveValue("location-1");
      expect(screen.getByText("New uploads will be linked to this location.")).toBeVisible();
      fireEvent.change(screen.getByLabelText("Choose customer file"), { target: { files: [file] } });
      expect(await screen.findByText(/Saved inspection.pdf. Linked to Home, 10 Main/)).toBeVisible();
      expect(post).toHaveBeenCalledWith("/api/v1/customers/customer-1/files", file,
        expect.objectContaining({ params: { branch_id: "branch-1", location_id: "location-1" } }));
      fireEvent.change(screen.getByLabelText("File location"), { target: { value: "" } });
      expect(await screen.findByText("No files saved here yet.")).toBeVisible();
      expect(get.mock.calls.at(-1)?.[1]?.params).toMatchObject({ location_id: undefined });
      expect(screen.getByRole("option", { name: /Home, 10 Main/ })).toHaveValue("location-1");
    } finally {
      get.mockRestore();
      post.mockRestore();
      vi.unstubAllGlobals();
    }
  });
  it("links an existing customer file to the job, filters, then removes only that link", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_CUSTOMER_MANAGE");
    vi.mocked(useJob).mockReturnValue({ data: job } as never);
    const file = { id: "doc", customer_id: job.customer_id, branch_id: job.branch_id, location_ids: ["location-1"],
      filename: "plan.pdf", media_type: "application/pdf", size_bytes: 3, sha256: "c".repeat(64) };
    let linked = false;
    const get = vi.spyOn(apiClient, "get").mockImplementation(async (_, config) => {
      const { job_id, job_only } = config?.params as { job_id?: string; job_only?: boolean };
      const items = job_only && !linked ? [] : [{ ...file, ...(job_id && linked && { linked_job_id: job_id }) }];
      return { data: { items, has_more: false, job_id, job_only } } as never;
    });
    const put = vi.spyOn(apiClient, "put").mockImplementation(async () => {
      linked = true;
      return { data: { ...file, linked_job_id: job.id } } as never;
    });
    const remove = vi.spyOn(apiClient, "delete").mockImplementation(async () => {
      linked = false;
      return { data: file } as never;
    });
    try {
      renderRoute();
      fireEvent.click(screen.getByText("Customer photos and documents"));
      const view = await screen.findByLabelText("Job file view");
      fireEvent.change(view, { target: { value: "manage" } });
      fireEvent.click(await screen.findByText("Link to this job"));
      expect(await screen.findByText("Linked to this job")).toBeVisible();
      const path = "/api/v1/customers/customer-1/files/doc/jobs/job-1";
      expect(put).toHaveBeenCalledWith(path, undefined, expect.objectContaining({ params: { branch_id: job.branch_id } }));
      fireEvent.change(view, { target: { value: "linked" } });
      fireEvent.click(await screen.findByText("Remove job link"));
      expect(await screen.findByText("No matching files linked to this job.")).toBeVisible();
      expect(remove).toHaveBeenCalledWith(path, expect.objectContaining({ params: { branch_id: job.branch_id } }));
      expect(get.mock.calls.at(-1)?.[1]?.params).toMatchObject({ job_only: true, job_id: job.id, location_id: undefined });
      fireEvent.change(view, { target: { value: "customer" } });
      expect(await screen.findByText("plan.pdf")).toBeVisible();
      expect(screen.getByLabelText("File location")).toHaveValue("location-1");
    } finally { get.mockRestore(); put.mockRestore(); remove.mockRestore(); }
  });

  it.each([{ service_location_id: "other" }, { company_id: "other" }, { branch_id: "other" }, { customer_id: "other" }, { id: "other" }])(
    "withholds files when the job context differs %j", override => {
      permissions.add("COMPANY_CUSTOMER_READ");
      vi.mocked(useJob).mockReturnValue({ data: { ...job, ...override } } as never);
      renderRoute();
      expect(screen.getByText("Job details unavailable")).toBeVisible();
      expect(screen.queryByText("Taylor Home")).toBeNull();
      expect(screen.queryByText("Customer photos and documents")).toBeNull();
    },
  );
  it("renders loading and complete operational detail states", () => {
    vi.mocked(useJob).mockReturnValueOnce({ isLoading: true } as never); const view = renderRoute(); expect(screen.getByRole("status", { name: "Loading Jobs" })).toBeInTheDocument();
    vi.mocked(useJob).mockReturnValue({ isLoading: false, isError: false, data: job } as never); view.unmount(); renderRoute();
    expect(screen.queryByText("Customer photos and documents")).toBeNull();
    expect(screen.getByRole("heading", { name: "JOB-000001" })).toBeInTheDocument(); expect(screen.getByText("Taylor Home")).toBeInTheDocument(); expect(screen.getByText("Main Branch (MAIN)")).toBeInTheDocument();
  });
  it("renders a concealed not-found response without retry", () => {
    vi.mocked(useJob).mockReturnValue({ isLoading: false, isError: true, error: { isAxiosError: true, response: { status: 404 } }, refetch: vi.fn() } as never); renderRoute();
    expect(screen.getByText("Job not found")).toBeInTheDocument(); expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });
  it("does not request a Job object without read authority", () => {
    permissions = new Set();
    vi.mocked(useJob).mockReturnValue({ isLoading: false } as never);
    renderRoute();
    expect(screen.getByText(/not authorized to view this Job/i)).toBeVisible();
    expect(useJob).toHaveBeenCalledWith("job-1", false);
  });
  it("keeps lifecycle controls separate from read authority", () => {
    permissions = new Set(["COMPANY_JOB_READ"]);
    vi.mocked(useJob).mockReturnValue({ isLoading: false, isError: false, data: job } as never);
    renderRoute();
    expect(screen.getByRole("heading", { name: "JOB-000001" })).toBeVisible();
    expect(screen.queryByText("Lifecycle controls")).not.toBeInTheDocument();
    expect(screen.queryByText(/View imported history/)).toBeNull();
    expect(screen.queryByRole("button", { name: /Ask LIA/ })).not.toBeInTheDocument();
  });
  it("shows contextual LIA only with Customer and Job read authority", () => {
    permissions = new Set(["COMPANY_JOB_READ", "COMPANY_CUSTOMER_READ"]);
    vi.mocked(useJob).mockReturnValue({ isLoading: false, isError: false, data: job } as never);
    renderRoute();
    expect(screen.getByRole("button", { name: "Ask LIA about this Job" })).toBeVisible();
  });
  it("uses plain language for related invoice navigation", () => {
    permissions = new Set(["COMPANY_JOB_READ", "COMPANY_INVOICE_READ"]);
    vi.mocked(useJob).mockReturnValue({ isLoading: false, isError: false, data: job } as never);
    renderRoute();
    expect(screen.getByText("Find invoices connected to this job. Invoice details open in the Invoices workspace.")).toBeVisible();
    expect(screen.getByRole("link", { name: "View related invoices" })).toHaveAttribute("href", "/invoices?query=JOB-000001");
  });
  it("shows existing-Job scheduling only with both manage authorities", () => {
    permissions = new Set(["COMPANY_JOB_READ", "COMPANY_JOB_MANAGE", "COMPANY_SCHEDULING_MANAGE"]);
    vi.mocked(useJob).mockReturnValue({ isLoading: false, isError: false, data: job } as never);
    renderRoute();
    expect(screen.getByText("Schedule Job panel")).toBeVisible();
  });
  it("returns a calendar-opened Job to its validated Scheduling scope", () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    vi.mocked(useJob).mockReturnValue({ isLoading: false, isError: false, data: { ...job, appointments: [{ appointment_id: "appointment-1", appointment_number: "APT-000001", visit_sequence: 1, status: "scheduled", arrival_window_start_at: "2026-08-13T13:00:00Z" }] } } as never);
    renderRoute("/jobs/job-1?returnTo=%2Fscheduling%3Fdate%3D2026-08-13%26view%3Dweek");
    expect(screen.getByRole("link", { name: "Back to Schedule" })).toHaveAttribute("href", "/scheduling?date=2026-08-13&view=week");
    expect(screen.getByRole("link", { name: "Open Customer" })).toHaveAttribute("href", "/customers/customer-1?returnTo=%2Fscheduling%3Fdate%3D2026-08-13%26view%3Dweek");
    expect(screen.getByRole("link", { name: "Open Location" })).toHaveAttribute("href", "/customers/customer-1?returnTo=%2Fscheduling%3Fdate%3D2026-08-13%26view%3Dweek#service-location-location-1");
    expect(screen.getByRole("link", { name: "APT-000001" })).toHaveAttribute("href", "/appointments/appointment-1?returnTo=%2Fscheduling%3Fdate%3D2026-08-13%26view%3Dweek");
  });
  it("returns a Customer-opened historical Job to the same Customer", () => {
    vi.mocked(useJob).mockReturnValue({ isLoading: false, isError: false, data: job } as never);
    permissions.add("COMPANY_CUSTOMER_READ");
    renderRoute("/jobs/job-1?returnTo=%2Fcustomers%2Fcustomer-1");
    expect(screen.getByRole("link", { name: "Back to Customer" })).toHaveAttribute("href", "/customers/customer-1");
  });
  it.each([
    ["customer-1#service-location-location-1", "/customers/customer-1#service-location-location-1"],
    ["customer-1#location-files-location-1/file-doc", "/customers/customer-1#location-files-location-1/file-doc"],
    ["customer-1#archived-location-files-location-1/file-doc", "/customers/customer-1#archived-location-files-location-1/file-doc"],
    ["customer-2#location-files-location-1/file-doc", "/jobs"],
    ["customer-1#location-files-location-1/file-doc/extra", "/jobs"],
    ["customer-1#location-files-without-location/file-doc", "/jobs"],
    ["customer-1#file-doc", "/customers/customer-1#file-doc"],
    ["customer-2#file-doc", "/jobs"],
    ["customer-1#archived-file-doc", "/customers/customer-1#archived-file-doc"],
    ["customer-2#archived-file-doc", "/jobs"],
    ["customer-1#archived-file-../untrusted", "/jobs"],
    ["customer-1#file-../untrusted", "/jobs"],
    ["customer-1#service-location-elsewhere", "/customers/customer-1"],
    ["customer-2#service-location-location-1", "/jobs"],
  ])("checks the requested customer and site against the job %s", (target, expected) => {
    vi.mocked(useJob).mockReturnValue({ isLoading: false, isError: false, data: job } as never);
    permissions.add("COMPANY_CUSTOMER_READ");
    renderRoute(`/jobs/job-1?returnTo=${encodeURIComponent("/customers/" + target)}`);
    expect(screen.getByRole("link", { name: /^Back to/ })).toHaveAttribute("href", expected);
  });

  it("rejects a foreign return target", () => {
    vi.mocked(useJob).mockReturnValue({ isLoading: false, isError: false, data: job } as never);
    renderRoute("/jobs/job-1?returnTo=https%3A%2F%2Fevil.example%2Fcustomers%2Fcustomer-1");
    expect(screen.getByRole("link", { name: "Back to Jobs" })).toHaveAttribute("href", "/jobs");
  });
});
