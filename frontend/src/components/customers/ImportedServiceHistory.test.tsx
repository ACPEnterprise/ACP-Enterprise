import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { apiClient } from "../../api/client";
import { ImportedServiceHistory } from "./ImportedServiceHistory";

const permissions = new Set<string>();
vi.mock("../../api/client", () => ({ apiClient: { get: vi.fn() } }));
vi.mock("../../auth", () => ({
  useAuth: () => ({ activeCompany: { id: "company", default_branch_id: "branch" },
    sessionId: "session", permissionCodes: [...permissions] }),
  useHasPermission: (permission: string) => permissions.has(permission),
}));

const pin = "a".repeat(64);
const response = {
  branch_id: "branch", source_customer_id: "source", source_manifest_sha256: pin,
  contract: "hcp-service-history/v1", mutation_authority: "none", locations: [],
  jobs: Array.from({ length: 11 }, (_, i) => ({
    source_id: "job-" + i, number: "J" + i, status: "completed",
    address: { street: "Maple", unit: "Suite " + i }, description: "Visit " + i,
    notes: i === 0 ? ["Repair valve"] : [], attachments: [],
    created_at: new Date(Date.UTC(2026, 1, i + 1)).toISOString(),
    appointments: [{ source_id: "visit-" + i, start: "2026-02-14T10:00:00Z" }],
  })),
};
const get = vi.mocked(apiClient.get);
beforeEach(() => {
  get.mockReset();
  permissions.clear();
  permissions.add("COMPANY_CUSTOMER_READ");
  permissions.add("COMPANY_JOB_READ");
});

it("loads native service records on demand and searches notes beyond the first page", async () => {
  get.mockResolvedValueOnce({ data: { ...response, native_customer_id: "native", attachment_index_unavailable: true } })
    .mockResolvedValueOnce({ data: { ...response, native_customer_id: "native" } });
  render(<QueryClientProvider client={new QueryClient()}><ImportedServiceHistory customerId="native" /></QueryClientProvider>);
  expect(get).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("View imported service history"));
  expect(await screen.findByText("Visit 10")).toBeVisible();
  expect(get).toHaveBeenCalledWith("/api/v1/migration/source-history/service",
    expect.objectContaining({ params: { defer_files: true, customer_id: "native" } }));
  expect(screen.queryByText("Visit 0")).toBeNull();
  expect(screen.queryByText(/Appointment visit-/)).toBeNull();
  fireEvent.click(screen.getByText("More imported jobs"));
  expect(screen.getByText("Visit 0")).toBeVisible();
  fireEvent.click(screen.getByText("Previous imported jobs"));
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "maple valve" } });
  expect(screen.getByText("Job note · Repair valve")).toBeVisible();
  expect(screen.queryByText("Visit 10")).toBeNull();
  fireEvent.click(screen.getByText("Retry imported files"));
  await waitFor(() => expect(screen.queryByText("Imported file list unavailable")).toBeNull());
  expect(await screen.findByText("Visit 0")).toBeVisible();
  expect(screen.getByRole("searchbox")).toHaveValue("maple valve");
  expect(screen.queryByText("Imported file list unavailable")).toBeNull();
});

it("matches the directory manifest and removes service evidence when job permission is revoked", async () => {
  permissions.add("COMPANY_SCHEDULING_READ");
  get.mockResolvedValueOnce({ data: { ...response, source_manifest_sha256: "b".repeat(64) } })
    .mockResolvedValueOnce({ data: response });
  const client = new QueryClient();
  const view = () => <QueryClientProvider client={client}><ImportedServiceHistory sourceId="source" manifest={pin} /></QueryClientProvider>;
  const mounted = render(view());
  fireEvent.click(await screen.findByText("Retry service history"));
  expect(await screen.findByText(/Appointment visit-10/)).toBeVisible();
  expect(get).toHaveBeenLastCalledWith(expect.any(String),
    expect.objectContaining({ params: { defer_files: true, source_customer_id: "source" } }));
  permissions.delete("COMPANY_JOB_READ");
  mounted.rerender(view());
  expect(screen.queryByText("Visit 10")).toBeNull();
  expect(get).toHaveBeenCalledTimes(2);
});

it("distinguishes a missing binding from a response for another customer", async () => {
  get.mockResolvedValueOnce({ data: { ...response, native_customer_id: "wrong" } })
    .mockResolvedValueOnce({ data: { native_customer_id: "native", contract: "hcp-customer-history-unlinked/v1", mutation_authority: "none" } });
  render(<QueryClientProvider client={new QueryClient()}><ImportedServiceHistory customerId="native" /></QueryClientProvider>);
  fireEvent.click(screen.getByText("View imported service history"));
  fireEvent.click(await screen.findByText("Retry service history"));
  expect(await screen.findByText(/No Housecall Pro history is linked/)).toBeVisible();
  expect(screen.queryByText("Visit 10")).toBeNull();
});

it("flags disputed jobs without claiming that the customer had no work", async () => {
  get.mockResolvedValueOnce({ data: { ...response, held_job_count: 2, jobs: [] } });
  render(<QueryClientProvider client={new QueryClient()}><ImportedServiceHistory sourceId="source" manifest={pin} /></QueryClientProvider>);
  expect(await screen.findByText(/2 jobs are withheld/)).toBeVisible();
  expect(screen.getByText("No verified jobs to display.")).toBeVisible();
  expect(screen.queryByText("No jobs in this source record.")).toBeNull();
});

it.each([true, false])("filters tags and respects technician visibility (scheduling=%s)", async allowed => {
  if (allowed) permissions.add("COMPANY_SCHEDULING_READ");
  const job = { ...response.jobs[0], tags: ["Boiler"], assigned_employee_names: ["José Tran"] };
  get.mockResolvedValue({ data: { ...response, customer_tags: ["Priority"], jobs: [job] } });
  render(<QueryClientProvider client={new QueryClient()}><ImportedServiceHistory sourceId="source" manifest={pin} /></QueryClientProvider>);
  const filter = await screen.findByRole("searchbox");
  expect(screen.getByText("Customer tags · Priority")).toBeVisible();
  fireEvent.change(filter, { target: { value: "boiler" } });
  expect(screen.getByText("Job tags · Boiler")).toBeVisible();
  expect(!!screen.queryByText(/José Tran/)).toBe(allowed);
  fireEvent.change(filter, { target: { value: "jose, boiler" } });
  expect(!!screen.queryByText("Job tags · Boiler")).toBe(allowed);
});

it.each([true, false])("uses the service day for work and permission-scoped visits (scheduling=%s)", async allowed => {
  if (allowed) permissions.add("COMPANY_SCHEDULING_READ");
  const job = {
    ...response.jobs[0], scheduled_start: "2026-01-06T03:30:00Z",
    service_times: { scheduled_start: "2026-01-05T22:30:00-05:00", completed_at: "2026-07-04T22:00:00-04:00" },
    appointments: [{ source_id: "appt", start: "2026-01-06T03:30:00Z", service_start: "2026-01-05T22:30:00-05:00" }],
  };
  get.mockResolvedValue({ data: { ...response, jobs: [job] } });
  render(<QueryClientProvider client={new QueryClient()}><ImportedServiceHistory sourceId="source" manifest={pin} /></QueryClientProvider>);
  const filter = await screen.findByRole("searchbox");
  fireEvent.change(filter, { target: { value: "Maple 2026-07-04" } });
  expect(screen.getByText("Work completed · 2026-07-04 22:00:00 UTC-04:00")).toBeVisible();
  fireEvent.change(filter, { target: { value: "2026-01-05 appt" } });
  if (allowed) {
    expect(screen.getByText("Scheduled 2026-01-05 22:30:00 UTC-05:00")).toBeVisible();
    expect(screen.getByText("Appointment appt · 2026-01-05 22:30:00 UTC-05:00")).toBeVisible();
  } else {
    expect(screen.getByText("No imported jobs match.")).toBeVisible();
  }
});

it("filters imported service records by the exact location across pages, text search and retries", async () => {
  const jobs = response.jobs.map((job, index) => ({ ...job,
    address: { street: "Maple", source_id: index === 0 ? null : "a" },
  }));
  jobs.push({ ...jobs[1], source_id: "job-b", number: "B", description: "Other unit",
    address: { street: "Maple", source_id: "b" } });
  jobs.push({ ...jobs[2], source_id: "job-old", number: "OLD", description: "Prior address",
    address: { street: "Old street", source_id: "a" } });
  const data = { ...response, native_customer_id: "native", jobs, held_location_count: 1, attachment_index_unavailable: true };
  get.mockResolvedValueOnce({ data }).mockResolvedValueOnce({ data: { ...data, attachment_index_unavailable: false } });
  render(<QueryClientProvider client={new QueryClient()}><ImportedServiceHistory customerId="native" /></QueryClientProvider>);
  fireEvent.click(screen.getByText("View imported service history"));
  const filter = await screen.findByLabelText("Historical service location");
  expect(screen.getByText(/One imported location is withheld/)).toBeVisible();
  expect(screen.getByRole("option", { name: "Multiple recorded addresses · a" })).toBeVisible();
  fireEvent.change(filter, { target: { value: "id:a" } });
  expect(screen.queryByText("Other unit")).toBeNull();
  expect(screen.getByText("1–10 of 11 imported jobs")).toBeVisible();
  fireEvent.click(screen.getByText("More imported jobs"));
  expect(screen.getByText("11–11 of 11 imported jobs")).toBeVisible();
  fireEvent.change(filter, { target: { value: "id:b" } });
  expect(screen.getByText("Other unit")).toBeVisible();
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "valve" } });
  expect(screen.getByText("No imported jobs match.")).toBeVisible();
  fireEvent.change(filter, { target: { value: "missing" } });
  expect(screen.getByText("Visit 0")).toBeVisible();
  fireEvent.click(screen.getByText("Retry imported files"));
  await waitFor(() => expect(screen.queryByText("Imported file list unavailable")).toBeNull());
  expect(await screen.findByLabelText("Historical service location")).toHaveValue("missing");
  expect(screen.getByRole("searchbox")).toHaveValue("valve");
  fireEvent.click(screen.getByText("Clear imported job filters"));
  expect(screen.getByText("1–10 of 13 imported jobs")).toBeVisible();
});

it("finds a named file by ID, type and accent-folded name beyond both first pages", async () => {
  const attachments = Array.from({ length: 10 }, (_, i) => ({
    source_id: "record-" + i, file_name: i === 9 ? "Café, plan.pdf" : "other.jpg",
    file_type: i === 9 ? "application/pdf" : "image/jpeg", status: "UNRESOLVED",
    body_available: false, view_url: null,
  }));
  get.mockResolvedValueOnce({ data: { ...response, native_customer_id: "native",
    jobs: response.jobs.map((job, i) => i ? job : { ...job, attachments }) } });
  render(<QueryClientProvider client={new QueryClient()}><ImportedServiceHistory customerId="native" /></QueryClientProvider>);
  fireEvent.click(screen.getByText("View imported service history"));
  expect(await screen.findByText("Visit 10")).toBeVisible();
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "Maple record-9 application/pdf cafe" } });
  expect(screen.getByText("Visit 0")).toBeVisible();
  fireEvent.click(screen.getByText("Job photos and documents (10)"));
  expect(screen.getByText(/Café, plan.pdf/)).toBeVisible();
  fireEvent.change(screen.getByRole("searchbox", { name: "Filter files for job J0" }), { target: { value: "CAFE, plan" } });
  expect(screen.getByText("1–1 of 1 files")).toBeVisible();
  expect(screen.getByText(/Café, plan.pdf/)).toBeVisible();
  expect(get).toHaveBeenCalledTimes(1);
});

it("keeps a selected file bound to its declaration and leaves sibling files accessible after a change", async () => {
  const target = { id: "doc", filename: "permit.pdf", sha256: "b".repeat(64), verificationKey: "c".repeat(64), locationId: "site" };
  const service = (key: string) => ({ ...response, jobs: [{ ...response.jobs[0], address: { source_id: "site" },
    attachments: [
      { source_id: "other", file_name: "sibling.jpg", status: "UNRESOLVED", body_available: false },
      { source_id: "doc", file_name: "permit.pdf", status: "VERIFICATION_PENDING", verification_key: key,
        content_sha256: target.sha256, size_bytes: 10, body_available: false, view_url: null },
    ],
  }] });
  get.mockResolvedValueOnce({ data: service(target.verificationKey) }).mockResolvedValueOnce({ data: service("d".repeat(64)) });
  render(<QueryClientProvider client={new QueryClient()}>
    <ImportedServiceHistory sourceId="source" manifest={pin} jobId="job-0" fileTarget={target} />
  </QueryClientProvider>);
  expect(await screen.findByText("Selected file · doc")).toBeVisible();
  expect(screen.getByText("Verify and open permit.pdf")).toBeVisible();
  expect(get).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText("Refresh imported file list"));
  expect(await screen.findByText(/The selected file changed/)).toBeVisible();
  expect(screen.getByText("Visit 0")).toBeVisible();
  fireEvent.click(screen.getByText("Job photos and documents (1)"));
  expect(screen.getByText(/sibling.jpg/)).toBeVisible();
  expect(screen.queryByText(/permit.pdf/)).toBeNull();
  expect(get).toHaveBeenCalledTimes(2);
});

it("withholds ambiguous location history and never broadens an empty match on retry", async () => {
  const site = { source_id: "site", street: "Maple" };
  get.mockResolvedValueOnce({ data: { ...response, locations: [site, site] } })
    .mockResolvedValueOnce({ data: { ...response, locations: [site] } });
  render(<QueryClientProvider client={new QueryClient()}>
    <ImportedServiceHistory sourceId="source" manifest={pin} locationId="site" />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByText("Retry service history"));
  expect(await screen.findByText("No verified imported jobs reference this location ID.")).toBeVisible();
  expect(screen.getByText("Matched location · site · Maple")).toBeVisible();
  expect(screen.queryByText(/Visit 0|No jobs in this source record/)).toBeNull();
});

it("separates work without location IDs from the matched site across search, paging and file retries", async () => {
  const site = { source_id: "site", street: "Maple" };
  const selected = { ...response.jobs[0], source_id: "selected", address: site, description: "Selected property" };
  const other = { ...selected, source_id: "other", address: { ...site, source_id: "other" }, description: "Other property" };
  const jobs = response.jobs.map((job, i) => i ? job : { ...job, address: null,
    attachments: [{ source_id: "file", file_name: "unlinked.pdf", status: "UNRESOLVED", body_available: false }] });
  const data = { ...response, locations: [site], jobs: [selected, ...jobs, other] };
  get.mockResolvedValueOnce({ data: { ...data, attachment_index_unavailable: true } }).mockResolvedValueOnce({ data });
  render(<QueryClientProvider client={new QueryClient()}>
    <ImportedServiceHistory sourceId="source" manifest={pin} locationId="site" />
  </QueryClientProvider>);
  expect(await screen.findByText("Selected property")).toBeVisible();
  expect(screen.queryByText(/Visit |Other property/)).toBeNull();
  fireEvent.click(screen.getByText("View customer jobs without location IDs (11)"));
  expect(screen.getByText(/does not establish which property/)).toBeVisible();
  expect(screen.queryByText(/Matched location|Selected property|Other property/)).toBeNull();
  fireEvent.click(screen.getByText("More imported jobs"));
  expect(screen.getByText("Visit 0")).toBeVisible();
  fireEvent.click(screen.getByText("Retry imported files"));
  expect(await screen.findByText("Visit 0")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Find an imported service job"), { target: { value: "unlinked.pdf" } });
  expect(screen.getByText("No location ID in source")).toBeVisible();
  expect(screen.getByText("1–1 of 1 imported jobs")).toBeVisible();
  fireEvent.click(screen.getByText("Clear imported job filters"));
  expect(screen.getByText("1–10 of 11 imported jobs")).toBeVisible();
  expect(screen.queryByText(/Selected property|Other property/)).toBeNull();
  fireEvent.click(screen.getByText("Return to matched location · site"));
  expect(screen.getByText("Selected property")).toBeVisible();
  expect(screen.queryByText(/Visit |Other property/)).toBeNull();
  expect(get).toHaveBeenCalledTimes(2);
});


it("browses customer files by site with job access and opens the exact file across both page boundaries", async () => {
  const attachments = Array.from({ length: 10 }, (_, index) => ({
    source_id: "ref-" + index, file_name: index === 9 ? "Café permit.pdf" : "work.jpg",
    file_type: index === 9 ? "application/pdf" : "image/jpeg", status: "UNRESOLVED", body_available: false,
  }));
  const jobs = response.jobs.map((job, index) => ({
    ...job, address: { ...job.address, source_id: "site" }, attachments: index ? [] : attachments,
    scheduled_start: "2040-10-10T04:00:00Z",
  }));
  const other = { ...jobs[0], source_id: "other", address: { source_id: "other-site" },
    attachments: [{ ...attachments[0], file_name: "other-site.jpg" }] };
  get.mockResolvedValueOnce({ data: { ...response, native_customer_id: "native", jobs: [...jobs, other] } });
  render(<QueryClientProvider client={new QueryClient()}><ImportedServiceHistory customerId="native" /></QueryClientProvider>);
  fireEvent.click(screen.getByText("View imported service history"));
  fireEvent.change(await screen.findByLabelText("Historical service location"), { target: { value: "id:site" } });
  const search = screen.getByLabelText("Find an imported service job");
  fireEvent.change(search, { target: { value: "visit 10" } });
  fireEvent.click(screen.getByText("Browse files across jobs"));
  const files = within(screen.getByLabelText("Files across historical jobs"));
  expect(files.getByText("1–8 of 10 historical files")).toBeVisible();
  fireEvent.click(files.getByText("More historical files"));
  expect(files.getByText(/Café permit/)).toBeVisible();
  const query = files.getByLabelText("Search historical files");
  fireEvent.change(query, { target: { value: "2040-10-10" } });
  expect(files.getByText("No matching historical files")).toBeVisible();
  fireEvent.change(query, { target: { value: "cafe suite 0" } });
  fireEvent.change(files.getByLabelText("Historical file filter"), { target: { value: "documents" } });
  expect(files.getByText("1–1 of 1 historical files")).toBeVisible();
  fireEvent.click(files.getByText("View job J0"));
  expect(screen.getByText("11–11 of 11 imported jobs")).toBeVisible();
  expect(screen.getByText("Visit 0").closest("article")).toHaveFocus();
  expect(screen.getByText("Selected file · ref-9")).toBeVisible();
  expect(screen.getByText(/Café permit/)).toBeVisible();
  expect(screen.queryByText(/other-site.jpg/)).toBeNull();
  expect(search).toHaveValue("");
  expect(get).toHaveBeenCalledOnce();
});

it.each([true, false])("retains service notes and declared files with incomplete lists (missing archive=%s)", async missing => {
  const jobs = [
    { ...response.jobs[0], attachments: missing ? [] : null },
    { ...response.jobs[1], attachments: [{ source_id: "photo", file_name: "valve.jpg", status: "UNRESOLVED" }] },
  ];
  get.mockResolvedValueOnce({ data: { ...response, jobs, attachment_index_unavailable: missing } })
    .mockResolvedValueOnce({ data: { ...response, jobs: [{ ...jobs[0], attachments: [] }, jobs[1]] } });
  render(<QueryClientProvider client={new QueryClient()}><ImportedServiceHistory sourceId="source" manifest={pin} /></QueryClientProvider>);
  expect(await screen.findByText("Some imported file lists are unavailable")).toBeVisible();
  expect(screen.getByText("Job note · Repair valve")).toBeVisible();
  fireEvent.click(screen.getByText("Browse files across jobs"));
  fireEvent.change(screen.getByLabelText("Historical file filter"), { target: { value: "missing" } });
  expect(screen.getByText(/valve.jpg · UNRESOLVED/)).toBeVisible();
  expect(screen.queryByText(/Verify and open|Download valve/)).toBeNull();
  fireEvent.click(screen.getByText("View job J1"));
  expect(screen.getByText("Selected file · photo")).toBeVisible();
  fireEvent.click(screen.getByText("Retry imported files"));
  expect(await screen.findByText("Refresh imported file list")).toBeVisible();
  expect(screen.queryByText("Some imported file lists are unavailable")).toBeNull();
});

const earlierVisit = { source_id: "historic-1", cutoff: "2026-04-01T00:00:00Z", prior_only: true,
  start: "2026-03-01T21:00:00-05:00", end: null };

it("checks the exact earlier visit on open and searches one appointment at a time", async () => {
  permissions.add("COMPANY_SCHEDULING_READ");
  const job = { ...response.jobs[0], appointments: [
    { source_id: "first", start: "2026-06-01" }, { source_id: "second", start: "2026-06-02" },
  ], incomplete_earlier_visits: true, earlier_appointments: [earlierVisit, { ...earlierVisit, source_id: "historic-2", prior_only: false, start: "2026-03-02" }] };
  get.mockResolvedValueOnce({ data: { ...response, jobs: [{ ...job, earlier_appointments: [job.earlier_appointments[1]] }] } })
    .mockResolvedValueOnce({ data: { ...response, jobs: [job] } });
  render(<QueryClientProvider client={new QueryClient()}>
    <ImportedServiceHistory sourceId="source" manifest={pin} jobId="job-0" earlierCutoff={earlierVisit.cutoff} earlierVisitId="historic-1" />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByText("Retry service history"));
  expect(await screen.findByText("Earlier appointment historic-1 · Earlier import only")).toBeVisible();
  expect(screen.getByText("Earlier appointment historic-2 · Earlier version")).toBeVisible();
  expect(screen.getByText(/Some earlier details/)).toBeVisible();
  expect(screen.getByText("2026-03-01 21:00:00 UTC-05:00")).toBeVisible();
  const input = screen.getByLabelText("Find an imported service job");
  for (const value of ["historic-1 2026-03-02", "historic-1 2026-06-02", "first 2026-06-02"]) {
    fireEvent.change(input, { target: { value } });
    expect(screen.getByText("No imported jobs match.")).toBeVisible();
  }
  fireEvent.change(input, { target: { value: "historic-1 2026-03-01" } });
  expect(screen.getByText("Visit 0")).toBeVisible();
});

it("isolates broken revisions and keeps changed properties and scheduling data out of site search", async () => {
  permissions.add("COMPANY_SCHEDULING_READ");
  const site = { source_id: "site", street: "Maple" };
  const job = { ...response.jobs[0], address: site, earlier_appointments: [earlierVisit] };
  get.mockResolvedValueOnce({ data: { ...response, locations: [site], jobs: [
    { ...job, earlier: { notes: null } },
    { ...job, source_id: "second", description: "Intact", earlier: { notes: ["Previous site"], address_changed: true,
      cutoff: earlierVisit.cutoff, service_times: {} } },
  ] } });
  render(<QueryClientProvider client={new QueryClient()}>
    <ImportedServiceHistory sourceId="source" manifest={pin} locationId="site" />
  </QueryClientProvider>);
  expect(await screen.findByText("Intact")).toBeVisible();
  expect(screen.getByText("Visit 0")).toBeVisible();
  expect(screen.getAllByText(/Some earlier details/)).toHaveLength(2);
  expect(screen.queryByText(/Previous site|historic-1/)).toBeNull();
  for (const value of ["Previous site", "historic-1"]) {
    fireEvent.change(screen.getByLabelText("Find an imported service job"), { target: { value } });
    expect(screen.getByText("No imported jobs match.")).toBeVisible();
  }
});

it.each([false, true])("separates changed job identity and files by earlier site (direct link %s)", async direct => {
  permissions.add("COMPANY_SCHEDULING_READ");
  const old = { source_id: "old-site", street: "81 Bay St" };
  const current = { source_id: "current-site", street: "10 Maple" };
  const job = { ...response.jobs[0], address: current, earlier_appointments: [earlierVisit],
    earlier_lookup_failure: { cutoff: earlierVisit.cutoff, retry_failed: false },
    attachments: [{ source_id: "file", file_name: "Maple.pdf", status: "HELD", body_available: false }],
    earlier: { notes: ["Original valve"], number: "OLD-77", number_changed: true, address: old,
      address_changed: true, cutoff: earlierVisit.cutoff, service_times: {} } };
  get.mockResolvedValueOnce({ data: { ...response, locations: [old, current], jobs: [job] } });
  render(<QueryClientProvider client={new QueryClient()}>
    <ImportedServiceHistory sourceId="source" manifest={pin} locationId={direct ? old.source_id : undefined} />
  </QueryClientProvider>);
  const input = await screen.findByLabelText("Find an imported service job");
  if (!direct) {
    fireEvent.change(input, { target: { value: "OLD-77 Maple" } });
    expect(screen.getByText("No imported jobs match.")).toBeVisible();
    fireEvent.change(input, { target: { value: "OLD-77 Bay Original" } });
    expect(screen.getByText("Earlier job number · OLD-77")).toBeVisible();
    fireEvent.change(input, { target: { value: "" } });
    const selector = screen.getByLabelText("Historical service location");
    fireEvent.change(selector, { target: { value: "id:current-site" } });
    expect(screen.queryByText(/Original valve|historic-1|OLD-77|Earlier appointment lookup failed/)).toBeNull();
    expect(screen.getByText("Visit 0")).toBeVisible();
    fireEvent.change(selector, { target: { value: "id:old-site" } });
  }
  expect(screen.getByText(/Earlier appointment lookup failed/)).toBeVisible();
  expect(screen.getByText("Earlier service address · 81 Bay St")).toBeVisible();
  expect(screen.getByText("Earlier job note · Original valve")).toBeVisible();
  expect(screen.getByText(/Earlier appointment historic-1/)).toBeVisible();
  expect(screen.queryByText(/Visit 0|Maple.pdf|Appointment visit-0|Repair valve|Browse files across jobs/)).toBeNull();
  fireEvent.change(input, { target: { value: "Maple" } });
  expect(screen.getByText("No imported jobs match.")).toBeVisible();
});

it("keeps usable jobs searchable when other job identities, locations and child rows are damaged", async () => {
  permissions.add("COMPANY_SCHEDULING_READ");
  const good = { ...response.jobs[0], appointment_evidence: {}, notes: [null, "Repair valve"], attachments: [
    { source_id: "broken", status: { private: "hidden" } },
    { source_id: "photo", file_name: "valve.jpg", status: "UNRESOLVED" },
  ], appointments: [null, ...response.jobs[0].appointments] };
  const duplicate = { ...response.jobs[1], description: "Disputed narrative" };
  get.mockResolvedValueOnce({ data: { ...response, incomplete_job_count: 1, locations: [null, { street: "Lake Drive" }], jobs: [
    null, duplicate, { ...duplicate, number: null }, { ...response.jobs[2], number: {} }, good, response.jobs[3],
  ] } });
  render(<QueryClientProvider client={new QueryClient()}><ImportedServiceHistory sourceId="source" manifest={pin} /></QueryClientProvider>);
  expect(await screen.findByText("1–2 of 2 imported jobs")).toBeVisible();
  expect(screen.getByText(/One imported job has incomplete notes/)).toBeVisible();
  expect(screen.getByText("Some imported service records are unavailable")).toBeVisible();
  expect(screen.queryByText("Disputed narrative")).toBeNull();
  expect(screen.getByText("Visit 3")).toBeVisible();
  fireEvent.click(screen.getByText("Imported locations (1)"));
  expect(screen.getByText("Lake Drive")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Find an imported service job"), { target: { value: "valve.jpg visit-0" } });
  expect(screen.getByText("Job note · Repair valve")).toBeVisible();
  expect(screen.getByText(/Appointment visit-0/)).toBeVisible();
  expect(screen.queryByText("Visit 3")).toBeNull();
  fireEvent.click(screen.getByText("Browse files across jobs"));
  expect(within(screen.getByLabelText("Files across historical jobs")).getByText(/valve.jpg · UNRESOLVED/)).toBeVisible();
});

it("rejects an exact disputed job even if only one claim has readable details", async () => {
  const job = response.jobs[0];
  get.mockResolvedValueOnce({ data: { ...response, jobs: [job, { ...job, status: {} }, response.jobs[1]] } });
  render(<QueryClientProvider client={new QueryClient()}>
    <ImportedServiceHistory sourceId="source" manifest={pin} jobId={job.source_id} />
  </QueryClientProvider>);
  expect(await screen.findByText("Retry service history")).toBeVisible();
  expect(screen.queryByText("Visit 0")).toBeNull();
  expect(screen.queryByText("Visit 1")).toBeNull();
});

it.each([false, true])("distinguishes failed and empty appointment lookups (scheduling=%s)", async allowed => {
  if (allowed) permissions.add("COMPANY_SCHEDULING_READ");
  const jobs = ["RETRY_EXHAUSTED", "RETRIEVAL_FAILED", "EMPTY_SUCCESS", "HELD_INVALID_EVIDENCE", "NOT_REQUESTED"]
    .map((appointment_evidence, i) => ({ ...response.jobs[i], appointment_evidence,
      appointments: i === 3 ? response.jobs[i].appointments : [],
      earlier_lookup_failure: i === 0 ? { cutoff: earlierVisit.cutoff, retry_failed: true } : undefined }));
  get.mockResolvedValueOnce({ data: { ...response, jobs, unlinked_earlier_lookup_count: 2 } });
  render(<QueryClientProvider client={new QueryClient()}>
    <ImportedServiceHistory sourceId="source" manifest={pin} />
  </QueryClientProvider>);
  expect(await screen.findByText("Visit 0")).toBeVisible();
  if (!allowed) {
    expect(screen.queryByText(/lookup|appointment|unconfirmed/i)).toBeNull();
    return;
  }
  expect(screen.getByText(/Failed lookups without a verified current job for this customer · 2/)).toBeVisible();
  expect(screen.getByText(/Earlier appointment lookup failed after a retry/)).toBeVisible();
  expect(screen.getByText(/current appointment lookup failed after a retry/)).toBeVisible();
  expect(screen.getByText(/current appointment lookup failed\. The schedule/)).toBeVisible();
  expect(screen.getByText(/current lookup returned no appointments/)).toBeVisible();
  expect(screen.getByText(/current appointment records could not be verified/)).toBeVisible();
  expect(screen.getByText(/Appointment visit-3/)).toBeVisible();
  expect(screen.getByText(/schedule is unconfirmed/)).toBeVisible();
});

it.each(["Bay-B", null])("rechecks a file's parent job and isolates earlier records at site %s", async id => {
  const old = { source_id: id ? "Bay-A" : null, street: "81 Bay" };
  const current = { source_id: id, street: id ? "81 Bay" : "90 Main" };
  const target = { id: "doc", filename: "permit.pdf", unavailable: true, locationId: id };
  const job = { ...response.jobs[0], address: current,
    attachments: [{ source_id: "doc", file_name: "permit.pdf", status: "UNRESOLVED", body_available: false }],
    earlier: { address_changed: true, address: old, notes: ["Earlier private repair"],
      cutoff: earlierVisit.cutoff, service_times: {} } };
  const data = { ...response, locations: [old, current], jobs: [job] };
  get.mockResolvedValueOnce({ data: { ...data, jobs: [{ ...job, address: { ...old, source_id: "Bay-A" } }] } }).mockResolvedValueOnce({ data });
  render(<QueryClientProvider client={new QueryClient()}>
    <ImportedServiceHistory sourceId="source" manifest={pin} jobId="job-0" fileTarget={target} jobSite={id} />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByText("Retry service history"));
  expect(await screen.findByText("Selected file · doc")).toBeVisible();
  expect(screen.getByText("Visit 0")).toBeVisible();
  expect(screen.queryByText(/Earlier private repair|Bay-A/)).toBeNull();
});

it("keeps unassigned customer files separate from saved property jobs and recovers from stale evidence", async () => {
  const selected = { ...response.jobs[0], address: { source_id: "site", street: "Maple" }, description: "Site repair" };
  const site = { ...response, native_customer_id: "native", native_location_id: "property",
    source_location_id: "site", jobs: [selected], unlinked_job_count: 2, missing_location_id: false };
  const missing = { ...site, missing_location_id: true, jobs: [
    { ...response.jobs[1], attachments: [{ source_id: "doc", file_name: "job-sheet.pdf", status: "UNRESOLVED", body_available: false }] },
    { ...selected, source_id: "sibling", description: "Sibling repair" },
    { ...response.jobs[2], earlier_only: true, address: null, description: "Private current work",
      earlier: { address_changed: true, address: { street: "Old address" }, cutoff: "2026-01-02",
        description: "Old repair", notes: [], service_times: {} } },
  ] };
  get.mockResolvedValueOnce({ data: site })
    .mockResolvedValueOnce({ data: { ...missing, source_manifest_sha256: "b".repeat(64) } })
    .mockResolvedValueOnce({ data: missing }).mockResolvedValueOnce({ data: site });
  render(<QueryClientProvider client={new QueryClient()}>
    <ImportedServiceHistory customerId="native" savedLocationId="property" />
  </QueryClientProvider>);
  fireEvent.click(screen.getByText("View imported history for this location"));
  await screen.findByText("Site repair");
  expect(get).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText("View customer jobs without location IDs (2)"));
  await screen.findByText(/Saved records remain available/);
  expect(get.mock.calls[1]).toMatchObject(["/api/v1/migration/source-history/service/locations/property",
    { params: { customer_id: "native", missing_location_id: true } }]);
  expect(screen.queryByText(/job-sheet|Old repair|Site repair/)).toBeNull();
  fireEvent.click(screen.getByText("Retry service history"));
  await screen.findByText("Visit 1");
  expect(screen.getByText(/Old repair/)).toBeInTheDocument();
  expect(screen.queryByText(/Sibling repair|Private current work|Housecall Pro location · site/)).toBeNull();
  expect(screen.getByText(/does not establish which property/)).toBeVisible();
  fireEvent.change(screen.getByLabelText("Find an imported service job"), { target: { value: "job-sheet.pdf" } });
  expect(screen.getByText("1–1 of 1 imported jobs")).toBeVisible();
  fireEvent.click(screen.getByText("Browse files across jobs"));
  expect(screen.getByText(/job-sheet.pdf/)).toBeVisible();
  fireEvent.click(screen.getByText("Return to saved location history"));
  expect(await screen.findByText("Site repair")).toBeVisible();
  expect(screen.queryByText(/Visit 1|Old repair|job-sheet/)).toBeNull();
  expect(get).toHaveBeenCalledTimes(4);
});
