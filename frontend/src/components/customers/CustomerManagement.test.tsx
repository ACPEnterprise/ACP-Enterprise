import { createHash, webcrypto } from "node:crypto";
import { render as rtlRender, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiClient } from "../../api/client";
import * as customerHooks from "../../hooks/useCustomers";
import * as administrationHooks from "../../features/administration/hooks";
import { CustomerMigrationControls } from "../../features/administration/CustomerMigrationControls";
import { CustomerDetailRoute } from "../../routes/CustomerDetailRoute";
import { CustomerManagement } from "./CustomerManagement";

function render(ui: ReactElement) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });

  return rtlRender(
    <QueryClientProvider client={queryClient}>
      {ui}
    </QueryClientProvider>,
  );
}

vi.mock("./CustomerDetailView", () => ({
  CustomerDetailView: ({ onBack, locationId, contactId, fileId, filesLocationId, archivedFile, noteId }: {filesLocationId?: string; archivedFile?: boolean; noteId?: string; fileId?: string; onBack: () => void; locationId?: string; contactId?: string}) => <button data-file-site={filesLocationId} data-note={noteId} data-archived={archivedFile} data-file={fileId} data-contact={contactId} data-site={locationId} onClick={onBack}>Return to results</button>,
}));
vi.mock("../../hooks/useCustomers");
vi.mock("../../features/administration/hooks");
vi.mock("./CustomerImportPanel", () => ({
  CustomerImportPanel: () => null,
}));
const historySearch = vi.hoisted(() => vi.fn());
vi.mock("../../hooks/useHcpSourceHistory", () => ({
  useHcpHistoricalCustomerSearch: historySearch,
  useHcpCustomerSourceHistoryBySource: () => ({}),
}));
const permissions = new Set<string>();
vi.mock("../../auth", () => ({
  useAuth: () => ({ activeCompany: { default_branch_id: "branch" }, sessionId: "session", permissionCodes: [...permissions] }),
  useHasPermission: (code: string) => permissions.has(code),
}));

const mutation = {
  mutate: vi.fn(),
  isPending: false,
  error: null,
};
const populationRefresh = {
  mutate: vi.fn(),
  isPending: false,
  isError: false,
  error: null,
  data: undefined,
};
const cleanMajorityAdmission = {
  mutate: vi.fn(),
  isPending: false,
  isError: false,
  error: null,
  data: undefined,
};

describe("CustomerManagement", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    historySearch.mockReturnValue({});
    permissions.clear();
    permissions.add("COMPANY_CUSTOMER_MANAGE");
    permissions.add("COMPANY_ADMINISTER");
    vi.mocked(administrationHooks.useMigrationReadiness).mockReturnValue({ isLoading: false, isError: false, data: undefined } as never);
    vi.mocked(customerHooks.useCustomerMutations).mockReturnValue({
      create: mutation,
      duplicateCheck: mutation,
    } as never);
    vi.mocked(customerHooks.useCustomerPopulationRefresh).mockReturnValue(
      populationRefresh as never,
    );
    vi.mocked(customerHooks.useCustomerCleanMajorityAdmission).mockReturnValue(
      cleanMajorityAdmission as never,
    );
  });

  it("finds appointments without job access and restores the directory from the property", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_SCHEDULING_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: {
      page: 1, has_more: false, items: [{
        id: "v2", appointment_number: "APT-000002", customer_id: "customer", customer_number: "CUS-2",
        display_name: "Ada", branch_id: "branch", service_location_id: "s2", address: "12 Oak",
        status: "draft", arrival_window_start_at: null, arrival_window_end_at: null,
      }],
    } } as never);
    try {
      render(<MemoryRouter initialEntries={["/customers"]}><Routes>
        <Route path="/customers" element={<CustomerManagement />} />
        <Route path="/customers/:customerId" element={<CustomerDetailRoute />} />
      </Routes></MemoryRouter>);
      await user.click(screen.getByText("Find a customer by appointment or note"));
      expect(screen.queryByText("Saved jobs")).toBeNull();
      await user.type(screen.getByLabelText("Service customer"), "Ada");
      await user.type(screen.getByLabelText("Service record location"), "Oak");
      await user.type(screen.getByLabelText("Appointment search"), "APT-000002");
      await user.click(screen.getByText("Find records"));
      expect(await screen.findByText("APT-000002")).toHaveAttribute("href", "/appointments/v2?returnTo=%2Fcustomers%2Fcustomer%23service-location-s2");
      expect(post).toHaveBeenCalledWith("/api/v1/customers/appointments/search",
        { branch_id: "branch", customer_query: "Ada", location_query: "Oak", term: "APT-000002", page: 1 }, expect.anything());
      await user.click(screen.getByText(/Ada.*CUS-2.*12 Oak/));
      const back = screen.getByText("Return to results");
      expect(back).toHaveAttribute("data-site", "s2");
      await user.click(back);
      expect(screen.getByLabelText("Appointment search")).toHaveValue("APT-000002");
      expect(screen.getByLabelText("Service record location")).toHaveValue("Oak");
      expect(await screen.findByText("Unscheduled · draft")).toBeVisible();
    } finally { post.mockRestore(); }
  });

  it("searches property notes by address alone and keeps customer-wide history separate", async () => {
    for (const domain of ["CUSTOMER", "ESTIMATE", "INVOICE", "PAYMENT"]) permissions.add("COMPANY_" + domain + "_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: {
      items: [{ kind: "location", id: "shop", customer_id: "customer", customer_number: "CUS-2",
        display_name: "Ada", address: "12 Oak St, Suite 2", created_at: "2026-05-01" }], has_more: false,
    } } as never);
    try {
      render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
      await user.click(screen.getByText("Find a customer by estimate or note"));
      await user.type(screen.getByLabelText("Service record location"), "Oak");
      await user.click(screen.getByText("Find records"));
      expect(await screen.findByRole("link", { name: /Property notes · 12 Oak St, Suite 2/ }))
        .toHaveAttribute("href", "/customers/customer#service-location-shop");
      expect(post).toHaveBeenCalledWith("/api/v1/customers/notes/search",
        { term: "", page: 1, location_query: "Oak" }, expect.anything());
      await user.selectOptions(screen.getByLabelText("Search records"), "archiveNotes");
      expect(screen.queryByLabelText("Service record location")).toBeNull();
      expect(screen.getByRole("button", { name: "Find records" })).toBeDisabled();
      expect(screen.getByText(/apply to the whole customer/)).toBeVisible();
    } finally { post.mockRestore(); }
  });

  it("finds the exact note and restores results without job access", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: {
      items: ["note", "contact", "context", "location"].map(kind => ({
        kind, id: "n2", customer_id: "customer", customer_number: "CUS-2", display_name: "Ada", created_at: "2026-05-01",
      })),
      has_more: false,
    } } as never);
    try {
      render(<MemoryRouter initialEntries={["/customers"]}><Routes>
        <Route path="/customers" element={<CustomerManagement />} />
        <Route path="/customers/:customerId" element={<CustomerDetailRoute />} />
      </Routes></MemoryRouter>);
      await user.click(screen.getByText("Find a customer by note"));
      expect(screen.queryByText("Imported jobs")).toBeNull();
      expect(screen.queryByText("Imported customer notes")).toBeNull();
      await user.type(screen.getByLabelText("Service customer"), "7275550101");
      await user.type(screen.getByLabelText("Job or note text"), "valve");
      await user.click(screen.getByText("Find records"));
      const link = await screen.findByRole("link", { name: /Ada.*CUS-2.*Note ·/ });
      expect(post).toHaveBeenCalledWith("/api/v1/customers/notes/search", { customer_query: "7275550101", term: "valve", page: 1 }, expect.anything());
      expect(link).toHaveAttribute("href", "/customers/customer#note-n2");
      for (const [label, hash] of [["Contact notes", "contact-n2"], ["Property notes", "service-location-n2"], ["Internal context", "internal-context"]]) {
        expect(screen.getByRole("link", { name: new RegExp(label) })).toHaveAttribute("href", "/customers/customer#" + hash);
      }
      await user.click(link);
      const back = screen.getByText("Return to results");
      expect(back).toHaveAttribute("data-note", "n2");
      await user.click(back);
      expect(screen.getByLabelText("Service customer")).toHaveValue("7275550101");
      expect(screen.getByLabelText("Job or note text")).toHaveValue("valve");
      expect(await screen.findByRole("link", { name: /Ada.*CUS-2.*Note ·/ })).toBeVisible();
    } finally { post.mockRestore(); }
  });

  it("opens only the exact imported service record from a saved job number", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_JOB_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const row = { customer_id: "native", display_name: "Ada", site: "site", address: "81 Bay",
      id: "job", job_number: "JOB-001234" };
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: {
      items: [row], branch_id: "branch", has_more: false,
    } } as never);
    const data = {
      contract: "hcp-service-history/v1", mutation_authority: "none", branch_id: "branch",
      native_customer_id: "native", native_location_id: "site", native_job_id: "job", native_job_number: row.job_number,
      source_customer_id: "source", source_job_id: "old", source_location_id: "Bay",
      source_manifest_sha256: "d".repeat(64), locations: [],
      jobs: [{ source_id: "old", address: { source_id: "Bay", street: "81 Bay" },
        notes: ["Original repair"], attachments: [
          { source_id: "photo", file_name: "repair.jpg", status: "UNRESOLVED", body_available: false },
        ] }],
    };
    const get = vi.spyOn(apiClient, "get")
      .mockResolvedValueOnce({ data: { ...data, native_job_number: "JOB-001235" } } as never)
      .mockResolvedValueOnce({ data: { ...data, source_location_id: "Other" } } as never)
      .mockResolvedValueOnce({ data } as never);
    try {
      render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
      await user.click(screen.getByText("Find a customer by job or note"));
      await user.type(screen.getByLabelText("Job or note text"), row.job_number);
      await user.click(screen.getByText("Find records"));
      expect(await screen.findByRole("link", { name: row.job_number })).toBeVisible();
      expect(get).not.toHaveBeenCalled();
      await user.click(screen.getByText("View imported history for JOB-001234"));
      for (let i = 0; i < 2; i++) {
        const retry = await screen.findByText("Retry service history");
        expect(screen.queryByText(/Original repair|repair.jpg/)).toBeNull();
        expect(screen.getByRole("link", { name: row.job_number })).toBeVisible();
        await user.click(retry);
      }
      expect(await screen.findByText("Job note · Original repair")).toBeVisible();
      expect(get).toHaveBeenLastCalledWith("/api/v1/migration/source-history/service/jobs/job", expect.objectContaining({
        params: { customer_id: "native", location_id: "site", job_number: row.job_number },
      }));
      await user.click(screen.getByText("Job photos and documents (1)"));
      expect(screen.getByText(/repair.jpg/)).toBeVisible();
      await user.click(screen.getByText("Hide imported history for JOB-001234"));
      expect(screen.queryByText(/Original repair/)).toBeNull();
    } finally { get.mockRestore(); post.mockRestore(); }
  });

  it("separates imported jobs by exact or absent HCP site even at the same street address", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_JOB_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const row = { customer_id: "hcp", display_name: "Ada", service_address: "10 Oak" };
    const page = { source_manifest_sha256: "a".repeat(64), branch_id: "branch", has_more: false, items: [
      { ...row, id: "right", source_location_id: "Site" },
      { ...row, id: "wrong", source_location_id: "site" },
      { ...row, id: "missing", source_location_id: null },
    ] };
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: page } as never);
    try {
      render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
      await user.click(screen.getByText("Find a customer by job or note"));
      await user.selectOptions(screen.getByLabelText("Search records"), "imported");
      await user.type(screen.getByLabelText("Exact HCP location ID"), "Site");
      await user.click(screen.getByText("Find records"));
      expect(await screen.findByText("Ada · Imported job right")).toBeVisible();
      expect(screen.queryByText(/Imported job wrong|Imported job missing/)).toBeNull();
      expect(post).toHaveBeenLastCalledWith("/api/v1/migration/source-history/service/search",
        { term: "", page: 1, location_id: "Site" }, expect.anything());
      await user.click(screen.getByLabelText("No HCP location ID"));
      await user.click(screen.getByText("Find records"));
      expect(await screen.findByText("Ada · Imported job missing")).toBeVisible();
      expect(screen.queryByText(/Imported job right|Imported job wrong/)).toBeNull();
      expect(post).toHaveBeenLastCalledWith("/api/v1/migration/source-history/service/search",
        { term: "", page: 1, missing_location_id: true }, expect.anything());
    } finally { post.mockRestore(); }
  });

  it("finds imported estimates with customer and estimate access and rechecks the exact selection", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_ESTIMATE_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const row = { id: "est", estimate_number: "221", customer_id: "hcp", display_name: "Ada",
      service_address: "10 Oak", source_location_id: "site", native_customer_id: "cust" };
    const page = { source_manifest_sha256: "a".repeat(64), branch_id: "branch", has_more: false };
    const post = vi.spyOn(apiClient, "post")
      .mockResolvedValueOnce({ data: { ...page, items: [row] } } as never)
      .mockResolvedValueOnce({ data: { ...page, items: [{ ...row, customer_id: "other", options: [{ notes: ["Private"] }] }] } } as never)
      .mockResolvedValueOnce({ data: { ...page, items: [{ ...row, options: [{ name: "Valve", notes: ["Café gate"] }] }] } } as never);
    try {
      render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
      await user.click(screen.getByText("Find a customer by estimate or note"));
      await user.selectOptions(screen.getByLabelText("Search records"), "estimates");
      await user.type(screen.getByLabelText("Exact HCP location ID"), "site");
      await user.type(screen.getByLabelText("Estimate search"), "#221");
      await user.type(screen.getByLabelText("Service record location"), "Oak");
      await user.click(screen.getByText("Find records"));
      await user.click(await screen.findByText("Ada · Imported estimate 221"));
      expect(await screen.findByText("Imported estimate unavailable")).toBeVisible();
      expect(screen.queryByText(/Private/)).toBeNull();
      await user.click(screen.getByText("Retry imported estimate"));
      expect(await screen.findByText("Option note · Café gate")).toBeVisible();
      expect(screen.getByText("Source location · site")).toBeVisible();
      expect(screen.getByText("Open linked customer")).toHaveAttribute("href", "/customers/cust");
      expect(post).toHaveBeenLastCalledWith("/api/v1/migration/source-history/estimates/search",
        { term: "#221", location_id: "site", location_query: "Oak", page: 1, selected: "est", selected_customer: "hcp",
          expected_pin: page.source_manifest_sha256 }, expect.anything());
    } finally { post.mockRestore(); }
  });

  it("pins earlier estimate details and rejects a current response for a historical match", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_ESTIMATE_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const row = { id: "estimate", customer_id: "source", estimate_number: "93", display_name: "Lee" };
    const earlier = { ...row, earlier_cutoff: "2025-12-01" };
    const page = { branch_id: "branch", source_manifest_sha256: "a".repeat(64), has_more: false };
    const post = vi.spyOn(apiClient, "post")
      .mockResolvedValueOnce({ data: { ...page, items: [earlier] } } as never)
      .mockResolvedValueOnce({ data: { ...page, items: [{ ...row, options: [{ notes: ["Wrong version"] }] }] } } as never)
      .mockResolvedValueOnce({ data: { ...page, items: [{ ...earlier, options: [{ notes: ["Prior work"] }] }] } } as never)
      .mockResolvedValueOnce({ data: { ...page, items: [row] } } as never);
    try {
      render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
      await user.click(screen.getByText("Find a customer by estimate or note"));
      await user.selectOptions(screen.getByLabelText("Search records"), "estimates");
      await user.type(screen.getByLabelText("Estimate search"), "Prior work");
      await user.click(screen.getByText("Find records"));
      expect(await screen.findByText("Earlier estimate version · Source cutoff 2025-12-01")).toBeVisible();
      await user.click(screen.getByText("Lee · Imported estimate 93"));
      expect(await screen.findByText("Imported estimate unavailable")).toBeVisible();
      expect(screen.queryByText(/Wrong version/)).toBeNull();
      await user.click(screen.getByText("Retry imported estimate"));
      expect(await screen.findByText("Option note · Prior work")).toBeVisible();
      expect(post).toHaveBeenLastCalledWith("/api/v1/migration/source-history/estimates/search", {
        term: "Prior work", page: 1, selected: "estimate", selected_customer: "source",
        expected_pin: page.source_manifest_sha256, expected_cutoff: earlier.earlier_cutoff,
      }, expect.anything());
      await user.selectOptions(screen.getByLabelText("Search records"), "earlierEstimates");
      await user.click(screen.getByText("Find records"));
      expect(post).toHaveBeenLastCalledWith("/api/v1/migration/source-history/estimates/search",
        { term: "Prior work", page: 1, earlier_only: true }, expect.anything());
      expect(await screen.findByText("Service search unavailable")).toBeVisible();
      expect(screen.queryByText(/Imported estimate 93/)).toBeNull();
    } finally { post.mockRestore(); }
  });

  it("opens an imported note only for the exact source customer and manifest", async () => {
    for (const domain of ["CUSTOMER", "ESTIMATE", "INVOICE", "PAYMENT"]) permissions.add("COMPANY_" + domain + "_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const row = { id: "hcp1", customer_id: "hcp1", native_customer_id: "cust", display_name: "Ada" };
    const pin = "a".repeat(64);
    const page = { source_manifest_sha256: pin, branch_id: "branch", has_more: false };
    const post = vi.spyOn(apiClient, "post")
      .mockResolvedValueOnce({ data: { ...page, items: [row] } } as never)
      .mockResolvedValueOnce({ data: { ...page, source_manifest_sha256: "b".repeat(64),
        items: [{ ...row, content: "Superseded" }] } } as never)
      .mockResolvedValueOnce({ data: { ...page, items: [{ ...row, customer_id: "other", content: "Private" }] } } as never)
      .mockResolvedValueOnce({ data: { ...page, items: [{ ...row, content: "Garden entry" }] } } as never);
    try {
      render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
      await user.click(screen.getByText("Find a customer by estimate or note"));
      await user.selectOptions(screen.getByLabelText("Search records"), "archiveNotes");
      await user.type(screen.getByLabelText("Service customer"), "Ada");
      await user.click(screen.getByText("Find records"));
      expect(await screen.findByText("Open linked customer")).toHaveAttribute("href", "/customers/cust");
      await user.click(screen.getByText(/Ada · Imported note/));
      expect(await screen.findByText("Imported note unavailable")).toBeVisible();
      expect(screen.queryByText("Superseded")).toBeNull();
      await user.click(screen.getByText("Retry imported note"));
      expect(await screen.findByText("Imported note unavailable")).toBeVisible();
      expect(screen.queryByText("Private")).toBeNull();
      await user.click(screen.getByText("Retry imported note"));
      expect(await screen.findByText("Garden entry")).toBeVisible();
      expect(post).toHaveBeenLastCalledWith("/api/v1/migration/source-history/notes/search",
        { selected: "hcp1", customer_query: "Ada", term: "", page: 1, expected_pin: pin }, expect.anything());
    } finally { post.mockRestore(); }
  });

  it("isolates changed imported evidence and targets the selected job and native site", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_JOB_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const pin = "a".repeat(64);
    const job = { id: "j2", earlier_cutoff: "2026-01-02T00:00:00Z", job_number: "J-2", customer_id: "cust", display_name: "Ada",
      customer_evidence_disposition: "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE",
      matching_tags: ["Boiler"], matching_technicians: ["José Tran"],
      service_address: "Main St", completed_date: "2026-07-04", scheduled_date: "2026-01-05" };
    const post = vi.spyOn(apiClient, "post").mockImplementation(async url => ({ data: {
      items: url === "/api/v1/customers/jobs/search" ? [{ ...job, site: "site", address: "12 Main" }] : [job],
      branch_id: "branch", source_manifest_sha256: pin, has_more: false,
    } }) as never);
    let manifest = "b".repeat(64);
    const get = vi.spyOn(apiClient, "get").mockImplementation(async () => ({ data: {
      contract: "hcp-service-history/v1", mutation_authority: "none", branch_id: "branch",
      source_customer_id: "cust", source_manifest_sha256: manifest, locations: [],
      customer_evidence_disposition: "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE",
      jobs: ["j1", "j2"].map(id => ({ source_id: id, description: "Details " + id, notes: [], attachments: [],
        earlier: { cutoff: job.earlier_cutoff, notes: ["Older " + id], service_times: { scheduled_start: "2026-01-03" } } })),
    } }) as never);
    try {
      render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
      await user.click(screen.getByText("Find a customer by job or note"));
      await user.type(screen.getByLabelText("Service customer"), "Ada");
      await user.type(screen.getByLabelText("Service record location"), "Main");
      await user.type(screen.getByLabelText("Job or note text"), "J-2");
      await user.selectOptions(screen.getByLabelText("Search records"), "imported");
      await user.click(screen.getByText("Find records"));
      expect(post).toHaveBeenCalledWith("/api/v1/migration/source-history/service/search",
        { term: "J-2", customer_query: "Ada", location_query: "Main", page: 1 }, expect.anything());
      expect(await screen.findByText("Main St · Completed 2026-07-04")).toBeVisible();
      expect(screen.getByText("Job tags · Boiler")).toBeVisible();
      expect(screen.getByText("Current Housecall Pro customer profile unavailable.")).toBeVisible();
      expect(screen.queryByText(/José Tran/)).toBeNull();
      expect(screen.queryByText(/Scheduled 2026-01-05/)).toBeNull();
      await user.click(await screen.findByText(/Imported job J-2/));
      expect(await screen.findByText("Imported service history unavailable")).toBeVisible();
      manifest = pin;
      await user.click(screen.getByText("Retry service history"));
      expect(await screen.findByText("Details j2")).toBeVisible();
      expect(screen.getByText("Current customer profile missing from the import")).toBeVisible();
      expect(screen.queryByText("Details j1")).toBeNull();
      expect(screen.getByText(/Matched earlier job version/)).toBeVisible();
      expect(screen.getByText("Earlier job note · Older j2")).toBeVisible();
      expect(screen.queryByText(/Scheduled start/)).toBeNull();
      const filter = screen.getByLabelText("Find an imported service job");
      await user.type(filter, "Older");
      expect(screen.getByText("Details j2")).toBeVisible();
      await user.type(filter, " Details");
      expect(screen.getByText("No imported jobs match.")).toBeVisible();
      await user.selectOptions(screen.getByLabelText("Search records"), "jobs");
      await user.click(screen.getByText("Find records"));
      expect(post).toHaveBeenCalledWith("/api/v1/customers/jobs/search",
        { branch_id: "branch", term: "J-2", customer_query: "Ada", location_query: "Main", page: 1 }, expect.anything());
      expect(await screen.findByText("Ada · 12 Main")).toHaveAttribute("href", "/customers/cust#service-location-site");
      expect(screen.getByRole("link", { name: "J-2" })).toHaveAttribute("href", "/jobs/j2?returnTo=%2Fcustomers%2Fcust%23service-location-site");
    } finally { post.mockRestore(); get.mockRestore(); }
  });

  it("returns from linked imported jobs and keeps ambiguous results independent", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_JOB_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: {
      items: ["linked", "ambiguous", "unavailable", "unlinked"].map((status, i) => ({
        native_link_status: status, native_customer_id: i === 0 ? "active" : "wrong",
        id: "job" + i, customer_id: "source" + i, display_name: "Sample",
      })),
      branch_id: "branch", source_manifest_sha256: "a".repeat(64), has_more: false,
    } } as never);
    try {
      render(<MemoryRouter initialEntries={["/customers"]}><Routes>
        <Route path="/customers" element={<CustomerManagement />} />
        <Route path="/customers/:customerId" element={<CustomerDetailRoute />} />
      </Routes></MemoryRouter>);
      await user.click(screen.getByText("Find a customer by job or note"));
      await user.selectOptions(screen.getByLabelText("Search records"), "imported");
      await user.type(screen.getByLabelText("Job or note text"), "pump");
      await user.click(screen.getByText("Find records"));
      const link = await screen.findByText("Open linked customer");
      expect(link).toHaveAttribute("href", "/customers/active");
      expect(screen.getByText(/Customer link withheld/)).toBeVisible();
      expect(screen.getByText(/Customer link unavailable/)).toBeVisible();
      expect(screen.getByText(/No linked customer/)).toBeVisible();
      expect(screen.getAllByRole("button", { name: /Sample · Imported job/ })).toHaveLength(4);
      await user.click(link);
      await user.click(screen.getByText("Return to results"));
      expect(screen.getByLabelText("Job or note text")).toHaveValue("pump");
      expect(screen.getByLabelText("Search records")).toHaveValue("imported");
      expect(await screen.findByText("Open linked customer")).toHaveAttribute("href", "/customers/active");
    } finally { post.mockRestore(); }
  });

  it("isolates conflicting imported jobs, pages past withheld results and rejects a different branch", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_JOB_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const job = { id: "good", customer_id: "cust", display_name: "Ada" };
    const base = { branch_id: "branch", source_manifest_sha256: "a".repeat(64), has_more: true };
    const post = vi.spyOn(apiClient, "post")
      .mockResolvedValueOnce({ data: { ...base, items: [null, job, ...["cust", "other"].map(customer_id => ({
        ...job, id: "duplicate", customer_id, display_name: "Conflicting job",
      }))] } })
      .mockResolvedValueOnce({ data: { ...base, items: [null] } })
      .mockResolvedValueOnce({ data: { ...base, branch_id: "other", items: [job] } })
      .mockResolvedValueOnce({ data: { ...base, has_more: false, items: [{ ...job, id: "later" }] } });
    try {
      render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
      await user.click(screen.getByText("Find a customer by job or note"));
      await user.selectOptions(screen.getByLabelText("Search records"), "imported");
      await user.type(screen.getByLabelText("Job or note text"), "valve");
      await user.click(screen.getByText("Find records"));
      expect(await screen.findByText("Ada · Imported job good")).toBeVisible();
      expect(screen.getByText(/3 results were withheld/)).toBeVisible();
      expect(screen.queryByText(/Conflicting job/)).toBeNull();
      await user.click(screen.getByText("More records"));
      expect(await screen.findByText(/1 result was withheld/)).toBeVisible();
      expect(screen.queryByText("No matching records on this page.")).toBeNull();
      await user.click(screen.getByText("More records"));
      await user.click(await screen.findByText("Retry service search"));
      expect(await screen.findByText("Ada · Imported job later")).toBeVisible();
      expect(post).toHaveBeenLastCalledWith(expect.anything(), { page: 3, term: "valve" }, expect.anything());
    } finally { post.mockRestore(); }
  });

  it("keeps valid file matches separate from broken evidence and wrong-branch rows", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_JOB_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const row = { id: "plan", branch_id: "branch", customer_id: "cust", customer_number: "CUS-2",
      display_name: "Ada", filename: "plan.pdf", size_bytes: 123, created_at: "2026-01-01", job_id: "job" };
    const get = vi.spyOn(apiClient, "get").mockImplementation(async url => ({ data: {
      branch_id: "branch", has_more: false, source_manifest_sha256: "a".repeat(64),
      withheld: url.startsWith("/api/v1/migration/") ? 0 : 2,
      items: url.startsWith("/api/v1/migration/")
        ? [{ ...row, filename: "old-plan.pdf" }, { ...row, id: "bad", filename: "lost.pdf", job_id: null }]
        : [row, { ...row, id: "foreign", filename: "wrong.pdf", branch_id: "other" }],
    } }) as never);
    try {
      render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
      await user.click(screen.getByText("Find a customer file"));
      await user.type(screen.getByLabelText("Branch file name"), "plan");
      await user.click(screen.getByText("Find files"));
      expect(await screen.findByText("old-plan.pdf")).toBeVisible();
      expect(screen.getByRole("link", { name: /plan.pdf.*Ada/ })).toHaveAttribute("href", "/customers/cust#file-plan");
      expect(screen.queryByText(/lost.pdf|wrong.pdf/)).toBeNull();
      expect(screen.getByText(/1 result was withheld/)).toBeVisible();
      expect(screen.getByText(/3 results were withheld/)).toBeVisible();
      expect(screen.getAllByText("View parent job")).toHaveLength(1);
    } finally { get.mockRestore(); }
  });

  it("filters by linked site and original job address, preserves the filter and rejects changed evidence", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_JOB_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const row = { id: "plan", branch_id: "branch", customer_id: "cust", customer_number: "CUS-2",
      display_name: "Ada", filename: "plan.pdf", size_bytes: 123, created_at: "2026-01-01",
      media_type: "application/pdf", has_location: true, verification_key: "c".repeat(64), sha256: "a".repeat(64), job_id: "job" };
    const get = vi.spyOn(apiClient, "get").mockImplementation(async (url, config) => {
      const { verify_id } = config?.params as { verify_id?: string };
      const imported = url.startsWith("/api/v1/migration/");
      const labels = imported ? [verify_id ? "19 Elm Road" : "22 Oak Road"] : ["Pump, 14 Oak Road", "Depot, 19 Oak Road"];
      return { data: { customer_query: "Ada", branch_id: "branch", has_more: false, source_manifest_sha256: "b".repeat(64),
        items: [{ ...row, matching_locations: labels, ...(!imported && { matching_location_ids: ["pump", "depot"] }), ...(verify_id && { attachment: {
          source_id: row.id, file_name: row.filename, status: "RECOVERED", file_type: "application/pdf",
          size_bytes: 123, body_available: true, verification_key: row.verification_key, content_sha256: row.sha256,
          view_url: "/api/v1/migration/source-history/attachments/plan",
        } }) }],
      } } as never;
    });
    try {
      render(<MemoryRouter initialEntries={["/customers"]}><Routes>
        <Route path="/customers" element={<CustomerManagement />} />
        <Route path="/customers/:customerId" element={<CustomerDetailRoute />} />
      </Routes></MemoryRouter>);
      await user.click(screen.getByText("Find a customer file"));
      await user.type(screen.getByLabelText("File customer"), "Ada");
      await user.type(screen.getByLabelText("File service location"), "Oak");
      expect(screen.getByLabelText("No linked location")).toBeDisabled();
      await user.click(screen.getByText("Find files"));
      expect(await screen.findByText("Linked location · Pump, 14 Oak Road")).toBeVisible();
      expect(screen.getByText("Linked location · Depot, 19 Oak Road")).toBeVisible();
      expect(screen.getByRole("link", { name: "View files at Pump, 14 Oak Road" }))
        .toHaveAttribute("href", "/customers/cust#location-files-pump");
      expect(screen.getByRole("link", { name: "View files at Depot, 19 Oak Road" }))
        .toHaveAttribute("href", "/customers/cust#location-files-depot");
      const depotFile = screen.getByRole("link", { name: "Open plan.pdf at Depot, 19 Oak Road" });
      expect(depotFile).toHaveAttribute("href", "/customers/cust#location-files-depot/file-plan");
      expect(screen.getByRole("link", { name: "Open plan.pdf at Pump, 14 Oak Road" }))
        .toHaveAttribute("href", "/customers/cust#location-files-pump/file-plan");
      expect(await screen.findByText("Job address · 22 Oak Road")).toBeVisible();
      await user.click(screen.getByText("Verify imported file"));
      expect(await screen.findByText("Imported file could not be verified")).toBeVisible();
      expect(get.mock.calls.at(-1)?.[1]?.params).toMatchObject({ verify_id: "plan", location: "Oak" });
      expect(get.mock.calls.every(([url, config]) => url.endsWith("/files/search")
        && (config?.params as { customer_query: string }).customer_query === "Ada"
        && (config?.params as { location: string }).location === "Oak")).toBe(true);
      await user.click(depotFile);
      expect(screen.getByText("Return to results")).toHaveAttribute("data-file-site", "depot");
      expect(screen.getByText("Return to results")).toHaveAttribute("data-file", "plan");
      await user.click(screen.getByText("Return to results"));
      expect(screen.getByLabelText("File customer")).toHaveValue("Ada");
      expect(screen.getByLabelText("File service location")).toHaveValue("Oak");
      expect(await screen.findByText("Job address · 22 Oak Road")).toBeVisible();
      await user.click(screen.getByText("Close file search"));
      await user.click(screen.getByText("Find a customer file"));
      expect(screen.getByLabelText("File customer")).toHaveValue("");
      expect(screen.getByLabelText("File service location")).toHaveValue("");
    } finally { get.mockRestore(); }
  });

  it("discovers unavailable documents with the same filters while keeping saved results open", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_JOB_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const row = { id: "file", customer_id: "customer", branch_id: "branch", display_name: "Ada", customer_number: "123",
      filename: "permit.pdf", media_type: "application/pdf", created_at: "2026-01-01", size_bytes: 123 };
    let changed = true;
    const get = vi.spyOn(apiClient, "get").mockImplementation(async (url, config) => {
      const { unavailable_only, page } = config?.params as { unavailable_only?: boolean; page: number };
      const data = { customer_query: "Ada", has_more: false, branch_id: "branch", source_manifest_sha256: "a".repeat(64) };
      if (url === "/api/v1/customers/files/search") return { data: { ...data, items: [row] } } as never;
      if (!unavailable_only) return { data: { ...data, items: [], unavailable_count: 21 } } as never;
      return { data: { ...data, unavailable_only: true, has_more: page === 1,
        source_manifest_sha256: changed ? "b".repeat(64) : data.source_manifest_sha256,
        items: [{ ...row, filename: "permit-old-" + page + ".pdf", job_id: "job", category: "documents", unavailable: true }],
      } } as never;
    });
    try {
      render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
      await user.click(screen.getByText("Find a customer file"));
      await user.type(screen.getByLabelText("File customer"), "Ada");
      await user.type(screen.getByLabelText("Branch file name"), "permit");
      await user.selectOptions(screen.getByLabelText("Branch file type"), "documents");
      await user.click(screen.getByText("Find files"));
      const open = await screen.findByText("Show unavailable imported files (21)");
      expect(screen.queryByText("No matching imported declarations on this page.")).toBeNull();
      expect(get).toHaveBeenCalledTimes(2);
      await user.click(open);
      expect(await screen.findByText("Unavailable file list could not be loaded")).toBeVisible();
      expect(screen.queryByText("permit-old-1.pdf")).toBeNull();
      changed = false;
      await user.click(screen.getByText("Retry imported file search"));
      expect(await screen.findByText("permit-old-1.pdf")).toBeVisible();
      await user.click(screen.getByText("More unavailable files"));
      expect(await screen.findByText("permit-old-2.pdf")).toBeVisible();
      expect(screen.getByText("View parent job")).toBeVisible();
      expect(screen.queryByText("Verify imported file")).toBeNull();
      expect(screen.getByRole("link", { name: /permit.pdf.*Ada/ })).toBeVisible();
      expect(get.mock.calls.at(-1)?.[1]?.params).toMatchObject({
        customer_query: "Ada", filename: "permit", category: "documents", unavailable_only: true, page: 2,
      });
      await user.click(screen.getByText("Hide unavailable imported files (21)"));
      expect(screen.queryByText("permit-old-2.pdf")).toBeNull();
      expect(screen.getByLabelText("Unavailable imported files only")).not.toBeChecked();
    } finally { get.mockRestore(); }
  });

  it.each(["exact", "missing", "both missing"])("opens the earlier job at the submitted site when file search fails (%s)", async scenario => {
    const mode = scenario === "exact" ? "exact" : "missing";
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_JOB_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const pin = "b".repeat(64);
    const cutoff = "2026-03-01T00:00:00Z";
    const site = mode === "exact" ? "Bay-A" : null;
    const row = { customer_id: "hcp", display_name: "Ada", service_address: "81 Bay",
      id: "moved", source_location_id: site, earlier_cutoff: cutoff, job_number: "OLD" };
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: {
      items: [row], branch_id: "branch", source_manifest_sha256: pin, has_more: false,
    } } as never);
    const get = vi.spyOn(apiClient, "get").mockImplementation(async url => {
      if (url !== "/api/v1/migration/source-history/service") throw new Error("Missing custody");
      return { data: {
        contract: "hcp-service-history/v1", mutation_authority: "none", branch_id: "branch",
        source_customer_id: "hcp", source_manifest_sha256: pin, attachment_index_unavailable: true,
        locations: [{ source_id: "Bay-B", street: "Unrelated address" }],
        jobs: [{ source_id: "moved", number: "NEW", address: { source_id: scenario === "both missing" ? null : "Bay-B", street: "Current site" },
          notes: ["Current repair"], attachments: [{ source_id: "doc", file_name: "new.pdf" }],
          earlier: { cutoff, notes: ["Earlier repair"], number: "OLD", number_changed: true, service_times: {},
            address_changed: true, address: { source_id: site, street: "81 Bay" } } }],
      } } as never;
    });
    try {
      render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
      await user.click(screen.getByText("Find a customer file"));
      await user.type(screen.getByLabelText("File customer"), "Ada");
      await user.type(screen.getByLabelText("File service location"), "81 Bay");
      await user.type(screen.getByLabelText("Branch file name"), "private.pdf");
      await user.selectOptions(screen.getByLabelText("Imported file location"), mode);
      if (site) await user.type(screen.getByLabelText("Exact HCP location ID"), site);
      await user.click(screen.getByText("Find files"));
      await screen.findByText("Imported file search unavailable");
      await user.type(screen.getByLabelText("File customer"), " draft");
      expect(post).not.toHaveBeenCalled();
      await user.click(screen.getByText("Find imported jobs"));
      expect(screen.getByLabelText("Search records")).toHaveFocus();
      expect(screen.getByLabelText("Service customer")).toHaveValue("Ada");
      expect(screen.getByLabelText("Job or note text")).toHaveValue("");
      await user.click(await screen.findByText("Ada · Imported job OLD"));
      expect(post).toHaveBeenCalledWith("/api/v1/migration/source-history/service/search", {
        customer_query: "Ada", location_query: "81 Bay", term: "", page: 1,
        ...(site ? { location_id: site } : { missing_location_id: true }),
      }, expect.anything());
      expect(await screen.findByText("Earlier job note · Earlier repair")).toBeVisible();
      expect(screen.queryByText(/Current repair|new.pdf|Current site|Unrelated address/)).toBeNull();
      expect(screen.getByLabelText("File customer")).toHaveValue("Ada draft");
      expect(screen.getByLabelText("Branch file name")).toHaveValue("private.pdf");
      expect(screen.getByText("Retry imported file search")).toBeVisible();
    } finally { get.mockRestore(); post.mockRestore(); }
  });

  it("keeps saved files usable when imported results ignore the customer filter", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_JOB_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const row = { id: "file", customer_id: "customer", branch_id: "branch", display_name: "Ada", customer_number: "123",
      filename: "permit.pdf", created_at: "2026-01-01", size_bytes: 123 };
    const get = vi.spyOn(apiClient, "get").mockImplementation(async url => ({
      data: url.startsWith("/api/v1/migration/")
        ? { branch_id: "branch", source_manifest_sha256: "a".repeat(64), has_more: false,
          items: [{ ...row, job_id: "job", sha256: "b".repeat(64), filename: "unfiltered.pdf" }] }
        : { customer_query: "Ada", items: [row], has_more: false },
    }) as never);
    try {
      render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
      await user.click(screen.getByText("Find a customer file"));
      await user.type(screen.getByLabelText("File customer"), "Ada");
      await user.click(screen.getByText("Find files"));
      expect(await screen.findByText("Imported file search unavailable")).toBeVisible();
      expect(screen.queryByText("unfiltered.pdf")).toBeNull();
      expect(screen.getByRole("link", { name: /permit.pdf.*Ada/ })).toHaveAttribute("href", "/customers/customer#file-file");
    } finally { get.mockRestore(); }
  });

  it("finds unlinked PDFs without a filename and refreshes the same filter on return", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_JOB_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const row = { id: "plan", branch_id: "branch", customer_id: "cust", customer_number: "CUS-2",
      display_name: "Ada", filename: "plan.pdf", size_bytes: 123, created_at: "2026-01-01",
      media_type: "application/pdf", has_location: false };
    const get = vi.spyOn(apiClient, "get")
      .mockResolvedValueOnce({ data: { items: [row], has_more: false } } as never)
      .mockResolvedValueOnce({ data: { items: [], has_more: false } } as never);
    try {
      render(<MemoryRouter initialEntries={["/customers"]}><Routes>
        <Route path="/customers" element={<CustomerManagement />} />
        <Route path="/customers/:customerId" element={<CustomerDetailRoute />} />
      </Routes></MemoryRouter>);
      await user.click(screen.getByText("Find a customer file"));
      expect(screen.getByRole("button", { name: "Find files" })).toBeDisabled();
      await user.selectOptions(screen.getByLabelText("Branch file type"), "documents");
      await user.click(screen.getByLabelText("No linked location"));
      await user.click(screen.getByText("Find files"));
      const link = await screen.findByRole("link", { name: /plan.pdf.*Ada/ });
      expect(link).toHaveAttribute("href", "/customers/cust#file-plan");
      await user.click(link);
      await user.click(screen.getByText("Return to results"));
      expect(screen.getByLabelText("Branch file type")).toHaveValue("documents");
      expect(screen.getByLabelText("No linked location")).toBeChecked();
      expect(await screen.findByText("No matching saved files on this page.")).toBeVisible();
      expect(get).toHaveBeenCalledTimes(2);
      for (const [url, config] of get.mock.calls) {
        expect(url).toBe("/api/v1/customers/files/search");
        expect(config?.params).toMatchObject({ category: "documents", without_location: true, branch_id: "branch", page: 1 });
      }
      await user.click(screen.getByText("Close file search"));
      await user.click(screen.getByText("Find a customer file"));
      expect(screen.getByRole("button", { name: "Find files" })).toBeDisabled();
    } finally { get.mockRestore(); }
  });

  it.each([
    ["job-000123", "job-1"],
    ["abcdef01222243338444555555555555", "abcdef01-2222-4333-8444-555555555555"],
    ["ABCDEF01-2222-4333-8444-555555555555", "abcdef01-2222-4333-8444-555555555555"],
  ])("opens the saved file job for %s and rechecks its link before downloading", async (term, jobId) => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_JOB_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const row = { branch_id: "branch", customer_id: "customer", customer_number: "CUS-123456", display_name: "Sample",
      id: "doc", matching_job_id: jobId, filename: "permit.pdf", caption: "", media_type: "application/pdf",
      has_location: false, size_bytes: 3, created_at: "2026-01-01T12:00:00Z" };
    let linked = false;
    const get = vi.spyOn(apiClient, "get").mockImplementation(async url => {
      if (url === "/api/v1/customers/files/search") return { data: { items: [
        row, ...(!term.startsWith("job-") ? [{ ...row, id: "different", filename: "wrong.pdf", matching_job_id: "job-2" }] : []),
      ], has_more: false } } as never;
      if (url === "/api/v1/customers/customer/files") return { data: {
        job_id: jobId, job_only: true, items: [{ ...row, archived: false, location_ids: [], sha256: "b".repeat(64),
          archive_version: 4, linked_job_id: linked ? jobId : "another" }], has_more: false,
      } } as never;
      throw Object.assign(new Error(), { response: { status: 404 } });
    });
    try {
      render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
      await user.click(screen.getByText("Find a customer file"));
      await user.type(screen.getByLabelText("Branch file name"), term);
      await user.click(screen.getByText("Find files"));
      expect(await screen.findByText(`Open linked job ${term.toUpperCase()}`))
        .toHaveAttribute("href", `/jobs/${jobId}?returnTo=%2Fcustomers%2Fcustomer%23file-doc`);
      expect(screen.queryByText(/wrong.pdf/)).toBeNull();
      await user.click(screen.getByRole("button", { name: /Open saved file permit/ }));
      expect(await screen.findByText(/saved file changed/)).toBeVisible();
      expect(get).toHaveBeenCalledWith("/api/v1/customers/customer/files", expect.objectContaining({
        params: { branch_id: "branch", file_id: "doc", page: 1, job_id: jobId, job_only: true },
      }));
      expect(get.mock.calls.some(([url]) => url.endsWith("/files/doc"))).toBe(false);
      linked = true;
      await user.click(screen.getByText("Retry saved file"));
      expect(await screen.findByText(/saved file changed/)).toBeVisible();
      expect(get).toHaveBeenLastCalledWith("/api/v1/customers/customer/files/doc", expect.objectContaining({
        params: { branch_id: "branch", expected_version: 4, job_id: jobId, without_location: true }, responseType: "blob",
      }));
      expect(screen.queryByRole("link", { name: "Download" })).toBeNull();
    } finally { get.mockRestore(); }
  });

  it("checks the exact saved file and digest in place and releases it on result changes", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const row = { branch_id: "branch", customer_id: "customer", customer_number: "CUS-123456", display_name: "Sample",
      id: "doc", filename: "permit.pdf", caption: "Front yard", media_type: "application/pdf", has_location: false,
      size_bytes: 3, created_at: "2026-01-01T12:00:00Z" };
    const detail = { ...row, archive_version: 0, archived: false, location_ids: [], sha256: createHash("sha256").update("abc").digest("hex") };
    const create = vi.fn(() => "blob:verified");
    const revoke = vi.fn();
    vi.stubGlobal("crypto", webcrypto);
    vi.stubGlobal("URL", class extends URL {
      static createObjectURL = create;
      static revokeObjectURL = revoke;
    });
    let corrupted = true;
    let pending: AbortSignal | undefined;
    const get = vi.spyOn(apiClient, "get").mockImplementation(async (url, config) => {
      if (url === "/api/v1/customers/files/search") return { data: {
        items: [row, { ...row, id: "doc2", filename: "other.pdf" }], has_more: false,
      } } as never;
      if (url === "/api/v1/customers/customer/files") {
        if ((config?.params as {file_id: string}).file_id === "doc2") {
          pending = config?.signal as AbortSignal;
          return new Promise<never>((_, reject) => pending?.addEventListener("abort", () => reject(new Error())));
        }
        return { data: { items: [detail], has_more: false } } as never;
      }
      const text = corrupted ? "bad" : "abc";
      const body = new Blob([text]);
      Object.defineProperty(body, "arrayBuffer", { value: async () => new TextEncoder().encode(text).buffer });
      return { data: body } as never;
    });
    try {
      render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
      await user.click(screen.getByText("Find a customer file"));
      await user.selectOptions(screen.getByLabelText("Branch file type"), "documents");
      await user.click(screen.getByText("Find files"));
      const open = await screen.findByRole("button", { name: /Open saved file permit/ });
      expect(get).toHaveBeenCalledTimes(1);
      await user.click(open);
      expect(await screen.findByText(/File integrity check failed/)).toBeVisible();
      expect(create).not.toHaveBeenCalled();
      expect(get).toHaveBeenCalledWith("/api/v1/customers/customer/files", expect.objectContaining({
        params: { branch_id: "branch", file_id: "doc", page: 1 },
      }));
      expect(get).toHaveBeenLastCalledWith("/api/v1/customers/customer/files/doc", expect.objectContaining({
        params: { branch_id: "branch", expected_version: 0, without_location: true }, responseType: "blob",
      }));
      corrupted = false;
      await user.click(screen.getByText("Retry saved file"));
      expect(await screen.findByRole("link", { name: "Download" })).toHaveAttribute("download", "permit.pdf");
      expect(screen.getByText("Open PDF in new tab")).toHaveAttribute("href", "blob:verified");
      await user.click(screen.getByRole("button", { name: /Open saved file other/ }));
      expect(revoke).toHaveBeenCalledWith("blob:verified");
      expect(screen.queryByText("Download")).toBeNull();
      await user.click(screen.getByText("Close file search"));
      expect(pending?.aborted).toBe(true);
    } finally { get.mockRestore(); vi.unstubAllGlobals(); }
  });

  it.each(["without-location/file-plan", "pump/file-plan/extra"])("rejects malformed file scopes (%s)", async target => {
    permissions.add("COMPANY_CUSTOMER_READ");
    render(<MemoryRouter initialEntries={["/customers/customer#location-files-" + target]}><Routes>
      <Route path="/customers/:customerId" element={<CustomerDetailRoute />} />
    </Routes></MemoryRouter>);
    expect(screen.getByText("Invalid location file link")).toBeVisible();
    expect(screen.queryByText("Return to results")).toBeNull();
    await userEvent.setup().click(screen.getByText("Open customer"));
    expect(screen.getByText("Return to results")).not.toHaveAttribute("data-file");
  });

  it.each([false, true])("opens archived files and returns to the archive search (site filter %s)", async scoped => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_JOB_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const row = { ...(scoped && { matching_location_ids: ["pump"], matching_locations: ["14 Oak"], has_location: true }),
      id: "record", matching_job_id: "job-2", branch_id: "branch", customer_id: "customer", customer_number: "CUS-123456",
      display_name: "Sample", filename: "permit.pdf", caption: "Front yard", size_bytes: 200, created_at: "2026-01-01" };
    const get = vi.spyOn(apiClient, "get").mockResolvedValueOnce({ data: { items: [row], has_more: false } } as never)
      .mockResolvedValue({ data: { items: scoped ? [row, { ...row, id: "bad", filename: "wrong.pdf", matching_location_ids: [] }] : [row], archived_only: true, has_more: false } } as never);
    try {
      render(<MemoryRouter initialEntries={["/customers"]}><Routes>
        <Route path="/customers" element={<CustomerManagement />} />
        <Route path="/customers/:customerId" element={<CustomerDetailRoute />} />
      </Routes></MemoryRouter>);
      await user.click(screen.getByText("Find a customer file"));
      await user.click(screen.getByLabelText("Unavailable imported files only"));
      await user.click(screen.getByLabelText("Archived saved files only"));
      if (scoped) await user.type(screen.getByLabelText("File service location"), "Oak");
      await user.type(screen.getByLabelText("Branch file name"), "JOB-000321");
      await user.click(screen.getByText("Find files"));
      await user.click(await screen.findByText("Retry saved file search"));
      const link = await screen.findByRole("link", { name: /permit.pdf.*Sample/ });
      const filePath = "/customers/customer#archived-" + (scoped ? "location-files-pump/" : "") + "file-record";
      expect(link).toHaveAttribute("href", filePath);
      if (scoped) {
        expect(screen.getByText("Saved file search incomplete")).toBeVisible();
        expect(screen.queryByText(/wrong.pdf/)).toBeNull();
      }
      expect(screen.queryByText("Open saved file")).toBeNull();
      expect(screen.getByText("Open linked job JOB-000321"))
        .toHaveAttribute("href", "/jobs/job-2?returnTo=" + encodeURIComponent(filePath));
      await user.click(link);
      const back = screen.getByText("Return to results");
      expect(back).toHaveAttribute("data-file", "record");
      if (scoped) expect(back).toHaveAttribute("data-file-site", "pump");
      expect(back).toHaveAttribute("data-archived", "true");
      await user.click(back);
      expect(screen.getByLabelText("Archived saved files only")).toBeChecked();
      expect(await screen.findByText("Front yard")).toBeVisible();
      for (const [url, config] of get.mock.calls) {
        expect(url).toBe("/api/v1/customers/files/search");
        expect(config?.params).toMatchObject({ archived_only: true, branch_id: "branch" });
      }
    } finally { get.mockRestore(); }
  });

  it("opens the exact saved file and restores its directory page without exposing filename in the route", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const row = { branch_id: "branch", customer_id: "customer", customer_number: "CUS-123456", display_name: "Sample",
      filename: "permit.pdf", caption: "Front yard plan", size_bytes: 200, created_at: "2026-01-01T12:00:00Z" };
    const get = vi.spyOn(apiClient, "get").mockImplementation(async (_url, config) => ({
      data: { items: [{ ...row, id: (config?.params as { page: number }).page === 2 ? "older" : "recent" }], has_more: (config?.params as { page: number }).page === 1 },
    }) as never);
    try {
      render(<MemoryRouter initialEntries={["/customers"]}><Routes>
        <Route path="/customers" element={<CustomerManagement />} />
        <Route path="/customers/:customerId" element={<CustomerDetailRoute />} />
      </Routes></MemoryRouter>);
      await user.click(screen.getByText("Find a customer file"));
      await user.type(screen.getByLabelText("Branch file name"), "permit");
      await user.click(screen.getByText("Find files"));
      await user.click(await screen.findByText("More saved files"));
      const link = await screen.findByRole("link", { name: /permit.pdf.*Sample/ });
      expect(screen.getByText("Front yard plan")).toBeVisible();
      expect(link).toHaveAttribute("href", "/customers/customer#file-older");
      await user.click(link);
      const back = screen.getByText("Return to results");
      expect(back).toHaveAttribute("data-file", "older");
      await user.click(back);
      expect(screen.getByLabelText("Branch file name")).toHaveValue("permit");
      expect(await screen.findByRole("link", { name: /permit.pdf.*Sample/ })).toHaveAttribute("href", "/customers/customer#file-older");
      expect(get.mock.calls.every(([url]) => url === "/api/v1/customers/files/search")).toBe(true);
    } finally { get.mockRestore(); }
  });

  it("pages unavailable imported files without attempting downloads or hiding subsequent saved searches", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_JOB_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const get = vi.spyOn(apiClient, "get").mockImplementation(async (url, config) => {
      if (url === "/api/v1/customers/files/search") return { data: { items: [], has_more: false } } as never;
      if (url === "/api/v1/migration/source-history/service") return { data: {
        contract: "hcp-service-history/v1", mutation_authority: "none", branch_id: "branch",
        source_customer_id: "source", source_manifest_sha256: "f".repeat(64), locations: [],
        jobs: [{ source_id: "job", notes: [], attachments: [
          ...Array.from({ length: 9 }, (_, i) => ({ source_id: "other-" + i, file_name: "other.pdf" })),
          { source_id: "id-2", file_name: "old/permit-2.pdf", status: "UNRESOLVED", body_available: false },
        ] }],
      } } as never;
      const { page, unavailable_only } = config?.params as { page: number; unavailable_only?: boolean };
      return { data: { branch_id: "branch", source_manifest_sha256: "f".repeat(64),
        has_more: page === 1, unavailable_only,
        items: [{ id: "id-" + page, filename: "permit-" + page + ".pdf", unavailable: true,
          customer_evidence_disposition: "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE",
          customer_id: "source", display_name: "Sample", job_id: "job" }],
      } } as never;
    });
    try {
      render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
      await user.click(screen.getByText("Find a customer file"));
      await user.click(screen.getByLabelText("Unavailable imported files only"));
      expect(screen.getByLabelText("No linked location")).toBeDisabled();
      await user.click(screen.getByText("Find files"));
      await user.click(await screen.findByText("More imported files"));
      expect(await screen.findByText("permit-2.pdf")).toBeVisible();
      expect(screen.getByText("Current Housecall Pro customer profile unavailable.")).toBeVisible();
      expect(screen.getByText("View parent job")).toBeVisible();
      expect(screen.queryByText("Verify imported file")).toBeNull();
      expect(get).toHaveBeenCalledTimes(2);
      for (const [url, config] of get.mock.calls) {
        expect(url).toBe("/api/v1/migration/source-history/files/search");
        expect(config?.params).toMatchObject({ unavailable_only: true });
        expect(config?.params).not.toHaveProperty("verify_id");
      }
      await user.click(screen.getByText("View parent job"));
      expect(await screen.findByText("Selected file · id-2")).toBeVisible();
      expect(screen.getByText("permit-2.pdf · UNRESOLVED")).toBeVisible();
      expect(screen.queryByText(/Verify and open/)).toBeNull();
      expect(get).toHaveBeenCalledTimes(3);
      await user.click(screen.getByText("Close parent job"));
      await user.click(screen.getByLabelText("Unavailable imported files only"));
      await user.type(screen.getByLabelText("Branch file name"), "permit");
      await user.click(screen.getByText("Find files"));
      expect(await screen.findByText("No matching saved files on this page.")).toBeVisible();
      expect(await screen.findByText("Imported file search unavailable")).toBeVisible();
      expect(screen.queryByText("permit-2.pdf")).toBeNull();
    } finally {
      get.mockRestore();
    }
  });

  it("browses imported files by type without a name and rechecks the selected category", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_JOB_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const row = { customer_id: "source", display_name: "Sample", job_id: "j", job_number: "J-91",
      filename: "unnamed", id: "unnamed", sha256: "a".repeat(64), verification_key: "c".repeat(64) };
    const get = vi.spyOn(apiClient, "get").mockImplementation(async (url, config) => {
      if (url === "/api/v1/customers/files/search") return { data: { items: [], has_more: false } } as never;
      const { page, category, verify_id } = config?.params as { page?: number; category: string; verify_id?: string };
      return { data: {
        branch_id: "branch", source_manifest_sha256: "b".repeat(64), has_more: page === 1,
        items: [{ ...row, category: verify_id ? "documents" : category, ...(page === 1 ? { filename: "first" } : {}),
          ...(verify_id ? { attachment: { source_id: row.id, file_name: row.filename, status: "RECOVERED",
            file_type: "application/pdf", size_bytes: 10, body_available: true, verification_key: row.verification_key, content_sha256: row.sha256,
            view_url: "/api/v1/migration/source-history/attachments/unnamed" } } : {}) }],
      } } as never;
    });
    try {
      render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
      await user.click(screen.getByText("Find a customer file"));
      await user.selectOptions(screen.getByLabelText("Branch file type"), "photos");
      await user.click(screen.getByText("Find files"));
      await user.click(await screen.findByText("More imported files"));
      expect(await screen.findByText("unnamed")).toBeVisible();
      expect(screen.getByText(/Job J-91 · File unnamed/)).toBeVisible();
      await user.click(screen.getByText("Verify imported file"));
      expect(await screen.findByText("Imported file could not be verified")).toBeVisible();
      expect(get.mock.calls.at(-1)?.[1]?.params).toMatchObject({ verify_id: "unnamed", category: "photos" });
      expect(get.mock.calls.some(([url]) => url.includes("/attachments/"))).toBe(false);
      await user.selectOptions(screen.getByLabelText("Branch file type"), "other");
      expect(screen.getByLabelText("No linked location")).toBeDisabled();
      await user.click(screen.getByText("Find files"));
      expect(await screen.findByText("first")).toBeVisible();
      expect(screen.queryByText("No matching saved files on this page.")).toBeNull();
      expect(get.mock.calls.filter(([url]) => url === "/api/v1/customers/files/search")).toHaveLength(1);
      expect(get.mock.calls.at(-1)?.[1]?.params).toMatchObject({ page: 1, category: "other" });
    } finally { get.mockRestore(); }
  });

  it.each(["exact", "missing"])("keeps imported location scope through verification (%s)", async mode => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_JOB_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const id = mode === "exact" ? "Site-42" : null;
    const scope = id ? { location_id: id } : { missing_location_id: true };
    const row = { customer_id: "source", display_name: "Sample", job_id: "job", category: "documents",
      job_address: "18 Elm", source_location_id: id, matching_locations: ["18 Elm"],
      filename: "permit.pdf", id: "doc", sha256: "a".repeat(64), verification_key: "c".repeat(64) };
    const get = vi.spyOn(apiClient, "get").mockImplementation(async (_url, config) => {
      const { page, verify_id } = config?.params as { page?: number; verify_id?: string };
      return { data: {
        branch_id: "branch", source_manifest_sha256: "b".repeat(64), has_more: page === 1,
        items: [{ ...row, ...(page === 1 ? { filename: "first.pdf" } : {}),
          ...(verify_id ? { ...(id ? { job_address: "19 Elm" } : { source_location_id: "unexpected" }),
            attachment: { source_id: row.id, file_name: row.filename, status: "RECOVERED",
              file_type: "application/pdf", size_bytes: 10, body_available: true, verification_key: row.verification_key, content_sha256: row.sha256,
              view_url: "/api/v1/migration/source-history/attachments/doc" } } : {}) }],
      } } as never;
    });
    try {
      render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
      await user.click(screen.getByText("Find a customer file"));
      await user.selectOptions(screen.getByLabelText("Imported file location"), mode);
      expect(screen.getByLabelText("No linked location")).toBeDisabled();
      if (id) {
        expect(screen.getByRole("button", { name: "Find files" })).toBeDisabled();
        await user.type(screen.getByLabelText("Exact HCP location ID"), id);
      }
      expect(screen.getByRole("button", { name: "Find files" })).toBeEnabled();
      await user.type(screen.getByLabelText("File service location"), "Elm");
      await user.selectOptions(screen.getByLabelText("Branch file type"), "documents");
      await user.click(screen.getByText("Find files"));
      await user.click(await screen.findByText("More imported files"));
      expect(await screen.findByText("permit.pdf")).toBeVisible();
      expect(screen.getByText("Job address · 18 Elm")).toBeVisible();
      expect(screen.getByText(id ? "HCP location ID · Site-42" : "No location ID in source")).toBeVisible();
      await user.click(screen.getByText("Verify imported file"));
      expect(await screen.findByText("Imported file could not be verified")).toBeVisible();
      expect(get).toHaveBeenCalledTimes(3);
      for (const [url, config] of get.mock.calls) {
        expect(url).toBe("/api/v1/migration/source-history/files/search");
        expect(config?.params).toMatchObject({ ...scope, location: "Elm", category: "documents" });
      }
      expect(get.mock.calls.at(-1)?.[1]?.params).toMatchObject({ verify_id: "doc" });
    } finally { get.mockRestore(); }
  });

  it("isolates missing verification details and refreshes the original imported results", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_JOB_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const row = { customer_id: "source", display_name: "Sample", job_id: "job", category: "other",
      filename: "plan.txt", id: "doc", sha256: "a".repeat(64), verification_key: "c".repeat(64) };
    let refreshed = false;
    const get = vi.spyOn(apiClient, "get").mockImplementation(async () => ({ data: {
      branch_id: "branch", source_manifest_sha256: "b".repeat(64), has_more: false,
      items: [row, { ...row, id: "second", filename: "second.txt", verification_key: refreshed ? "d".repeat(64) : undefined }],
    } }) as never);
    try {
      render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
      await user.click(screen.getByText("Find a customer file"));
      await user.selectOptions(screen.getByLabelText("Branch file type"), "other");
      await user.click(screen.getByText("Find files"));
      expect(await screen.findByText("File verification details unavailable")).toBeVisible();
      expect(screen.getAllByText("Verify imported file")).toHaveLength(1);
      expect(screen.getAllByText("View parent job")).toHaveLength(2);
      refreshed = true;
      await user.click(screen.getByText("Refresh imported results"));
      await screen.findByText("second.txt");
      expect(screen.getAllByText("Verify imported file")).toHaveLength(2);
      expect(get).toHaveBeenCalledTimes(2);
      for (const [url, config] of get.mock.calls) {
        expect(url).toBe("/api/v1/migration/source-history/files/search");
        expect(config?.params).toMatchObject({ category: "other", page: 1 });
        expect(config?.params).not.toHaveProperty("verify_id");
      }
    } finally { get.mockRestore(); }
  });

  it("keeps saved results available during archive recovery and rejects changed historical parent evidence", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    permissions.add("COMPANY_JOB_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    const user = userEvent.setup();
    const row = { id: "doc", native_customer_id: "mapped", native_link_status: "linked", customer_id: "customer", filename: "permit.pdf", display_name: "Sample", job_id: "job",
      branch_id: "branch", customer_number: "CUS-000001", size_bytes: 3, created_at: "2026-01-01T12:00:00Z", verification_key: "c".repeat(64), sha256: createHash("sha256").update("abc").digest("hex") };
    const page = { items: [row], branch_id: "branch", has_more: false, source_manifest_sha256: "a".repeat(64), verification_key: "c".repeat(64) };
    const attachment = { source_id: "doc", file_name: row.filename, file_type: "application/pdf", status: "RECOVERED",
      body_available: true, verification_key: row.verification_key, content_sha256: row.sha256, size_bytes: 3, view_url: "/api/v1/migration/source-history/attachments/doc" };
    let offline = true;
    let changed = true;
    let stale = true;
    const body = new Blob(["abc"], { type: "application/pdf" });
    Object.defineProperty(body, "arrayBuffer", { value: async () => new TextEncoder().encode("abc").buffer });
    vi.stubGlobal("crypto", webcrypto);
    vi.stubGlobal("IntersectionObserver", undefined);
    const create = vi.fn(() => "blob:verified");
    const revoke = vi.fn();
    const OriginalURL = URL;
    vi.stubGlobal("URL", class extends OriginalURL {
      static createObjectURL = create;
      static revokeObjectURL = revoke;
    });
    const get = vi.spyOn(apiClient, "get").mockImplementation(async (url, config) => {
      if (url === "/api/v1/migration/source-history/service") return { data: {
        contract: "hcp-service-history/v1", mutation_authority: "none", branch_id: "branch",
        source_customer_id: "customer", source_manifest_sha256: page.source_manifest_sha256, locations: [],
        jobs: ["job", "sibling"].map(id => ({ source_id: id, description: "Details " + id, notes: [], attachments: [] })),
      } } as never;
      if (url === attachment.view_url) return { data: body } as never;
      if (url.startsWith("/api/v1/migration/") && offline) throw new Error("private path");
      if ((config?.params as { verify_id?: string })?.verify_id) return { data: { ...page, items: [{ ...row, job_id: changed ? "changed" : row.job_id, attachment: stale && !changed ? { ...attachment, verification_key: "f".repeat(64) } : attachment }] } } as never;
      return { data: page } as never;
    });
    try {
      render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
      await user.click(screen.getByText("Find a customer file"));
      await user.type(screen.getByLabelText("Branch file name"), "permit");
      await user.click(screen.getByText("Find files"));
      expect(await screen.findByRole("link", { name: /permit.pdf.*Sample/ })).toBeVisible();
      expect(screen.queryByText(/private path/)).toBeNull();
      offline = false;
      await user.click(await screen.findByText("Retry imported file search"));
      expect(await screen.findByText("Open linked customer")).toHaveAttribute("href", "/customers/mapped");
      await user.click(screen.getByText("View parent job"));
      expect(await screen.findByText("Details job")).toBeVisible();
      expect(screen.getByText(/The selected file changed/)).toBeVisible();
      expect(screen.queryByText("Details sibling")).toBeNull();
      await user.click(screen.getByText("Close parent job"));
      await user.click(await screen.findByText("Verify imported file"));
      expect(await screen.findByText("Imported file could not be verified")).toBeVisible();
      expect(get.mock.calls.some(([url]) => url === attachment.view_url)).toBe(false);
      changed = false;
      await user.click(screen.getByText("Retry verification"));
      expect(await screen.findByText("Imported file could not be verified")).toBeVisible();
      expect(get.mock.calls.some(([url]) => url === attachment.view_url)).toBe(false);
      stale = false;
      await user.click(screen.getByText("Retry verification"));
      expect(await screen.findByText("Open permit.pdf")).toBeVisible();
      expect(get).toHaveBeenCalledWith(attachment.view_url, expect.objectContaining({
        params: { verification_key: row.verification_key },
      }));
      expect(get).toHaveBeenCalledWith("/api/v1/migration/source-history/files/search", expect.objectContaining({
        params: expect.objectContaining({ verification_key: row.verification_key, verify_id: row.id }),
      }));
      expect(create).toHaveBeenCalledTimes(1);
      expect(screen.getByRole("link", { name: /permit.pdf.*Sample/ })).toBeVisible();
      await user.click(screen.getByText("Close file search"));
      expect(revoke).toHaveBeenCalledWith("blob:verified");
    } finally { get.mockRestore(); vi.unstubAllGlobals(); }
  });

  it("requires fresh duplicate review before creating a separate customer", async () => {
    const user = userEvent.setup();
    const create = vi.fn();
    const check = vi.fn((_input, callbacks) => callbacks.onSuccess([
      { id: "match", display_name: "Existing match", reasons: ["phone"] },
    ]));
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    vi.mocked(customerHooks.useCustomerMutations).mockReturnValue({
      create: { ...mutation, mutate: create }, duplicateCheck: { ...mutation, mutate: check },
    } as never);
    render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
    await user.click(screen.getByRole("button", { name: "New Customer" }));
    await user.type(screen.getByLabelText("First name"), "Test");
    await user.type(screen.getByLabelText("Last name"), "Name");
    await user.type(screen.getByLabelText("Primary phone"), "7275551234");
    await user.click(screen.getByRole("button", { name: "Create customer" }));
    expect(create).not.toHaveBeenCalled();
    expect(screen.getByRole("link", { name: "Existing match" })).toHaveAttribute("href", "/customers/match");
    await user.type(screen.getByLabelText("Last name"), "s");
    expect(screen.queryByRole("link", { name: "Existing match" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Create customer" }));
    expect(create).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Create separate customer" }));
    expect(create).toHaveBeenCalledWith(expect.objectContaining({ last_name: "Names", reviewed_duplicate_ids: ["match"] }), expect.anything());
  });

  it("rechecks the same candidate after restoration and after a change in matching evidence", async () => {
    const user = userEvent.setup();
    const id = "5e758d1c-0ab7-466a-b611-9f81c97a8c13";
    const create = vi.fn();
    const candidate = { id, display_name: "Old record", customer_number: "CUS-000001", reasons: ["phone"] };
    const check = vi.fn((_input, callbacks) => callbacks.onSuccess([candidate]));
    check.mockImplementationOnce((_input, callbacks) => callbacks.onSuccess([{ ...candidate, archived_at: "2026-01-01" }]));
    check.mockImplementationOnce((_input, callbacks) => callbacks.onSuccess([{ ...candidate, reasons: ["phone", "address"] }]));
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    vi.mocked(customerHooks.useCustomerMutations).mockReturnValue({
      create: { ...mutation, mutate: create }, duplicateCheck: { ...mutation, mutate: check },
    } as never);
    render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
    await user.click(screen.getByRole("button", { name: "New Customer" }));
    await user.type(screen.getByLabelText("First name"), "New");
    await user.type(screen.getByLabelText("Last name"), "Name");
    await user.type(screen.getByLabelText("Primary phone"), "7275551234");
    await user.click(screen.getByRole("button", { name: "Create customer" }));
    expect(check).toHaveBeenCalledWith(expect.objectContaining({ include_archived: true }), expect.anything());
    const archived = screen.getByRole("link", { name: "Old record" });
    expect(archived).toHaveAttribute("href", "/customers?reviewCustomer=" + id);
    expect(archived).not.toHaveAttribute("target");
    vi.mocked(customerHooks.useCustomerTimeline).mockReturnValue({ data: {
      items: [{ id: "evt", timestamp: "2026-01-01", summary: "Record archived" }], total_count: 1, total_pages: 1,
    } } as never);
    await user.click(screen.getByRole("button", { name: "Review archived activity" }));
    expect(screen.getByText(/Record archived/)).toBeVisible();
    expect(customerHooks.useCustomerTimeline).toHaveBeenCalledWith(id, 1, 25, "");
    expect(screen.getByLabelText("First name")).toHaveValue("New");
    expect(create).not.toHaveBeenCalled();
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({ data: {
      id, display_name: "Current customer", customer_number: "CUS-000001", status: "active",
      properties: [{ id: "site", customer_id: id, address_line_1: "22 River Road", city: "Albany" },
        { id: "foreign", customer_id: "foreign", address_line_1: "Other property" }],
      contacts: [{ id: "contact", customer_id: id, first_name: "Primary", last_name: "Contact", phone: "7275551234" }],
    } } as never);
    const separate = () => user.click(screen.getByRole("button", { name: "Create separate customer" }));
    await separate();
    expect(screen.getByRole("link", { name: "Old record" })).toHaveAttribute("href", "/customers/" + id);
    expect(screen.queryByText(/Record archived/)).toBeNull();
    expect(screen.getByText(/22 River Road/)).toBeVisible();
    expect(screen.getByText(/Primary Contact/)).toBeVisible();
    expect(screen.queryByText(/Other property/)).toBeNull();
    expect(screen.getByLabelText("Last name")).toHaveValue("Name");
    await separate();
    expect(create).not.toHaveBeenCalled();
    await separate();
    expect(create).toHaveBeenCalledOnce();
    expect(create).toHaveBeenCalledWith(expect.objectContaining({ reviewed_duplicate_ids: [id] }), expect.anything());
  });

  it("opens the exact archived review in the directory and requires explicit restoration", async () => {
    const id = "5e758d1c-0ab7-466a-b611-9f81c97a8c13";
    const restore = vi.fn();
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ data: {
      items: [{ id, display_name: "Prior", customer_number: "CUS-000001", updated_at: "2026-01-02T12:00:00.123456Z", archived_at: "2026-01-01" }],
      total_count: 1, total_pages: 1, page: 1, page_size: 20,
    } } as never);
    vi.mocked(customerHooks.useCustomerMutations).mockReturnValue({ create: mutation, duplicateCheck: mutation,
      restore: { ...mutation, mutate: restore },
    } as never);
    render(<MemoryRouter initialEntries={["/customers?reviewCustomer=" + id]}><CustomerManagement /></MemoryRouter>);
    expect(customerHooks.useCustomerSearch).toHaveBeenCalledWith(expect.objectContaining({ record_state: "all", query: id }));
    expect(screen.queryByText("Customers and service history")).toBeNull();
    expect(screen.getByRole("button", { name: "View activity" })).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Restore customer" }));
    expect(restore).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Confirm restore" }));
    expect(restore).toHaveBeenCalledWith("2026-01-02T12:00:00.123456Z", expect.anything());
  });

  it("checks the initial site and replays the same unconfirmed customer and location", async () => {
    const user = userEvent.setup();
    const create = vi.fn();
    const check = vi.fn((_input, callbacks) => callbacks.onSuccess([]));
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    vi.mocked(customerHooks.useCustomerMutations).mockReturnValue({
      create: { ...mutation, mutate: create }, duplicateCheck: { ...mutation, mutate: check },
    } as never);
    render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
    await user.click(screen.getByRole("button", { name: "New Customer" }));
    await user.type(screen.getByLabelText("First name"), "Sam");
    await user.type(screen.getByLabelText("Last name"), "Hill");
    await user.type(screen.getByLabelText("Primary phone"), "8135551234");
    await user.click(screen.getByLabelText("Add a primary service location"));
    await user.click(screen.getByRole("button", { name: "Create customer" }));
    expect(create).not.toHaveBeenCalled();
    await user.type(screen.getByLabelText("Service address"), "123 Main");
    await user.type(screen.getByLabelText("Unit or suite"), "Unit 2");
    await user.type(screen.getByLabelText("Location nickname"), "Rear door");
    await user.type(screen.getByLabelText("City"), "Tampa");
    await user.type(screen.getByLabelText("State or province"), "FL");
    await user.type(screen.getByLabelText("Postal code"), "33602");
    await user.click(screen.getByRole("button", { name: "Create customer" }));
    expect(check).toHaveBeenCalledWith(expect.objectContaining({
      address_line_1: "123 Main", address_line_2: "Unit 2", city: "Tampa", state: "FL", postal_code: "33602",
    }), expect.anything());
    const command = create.mock.calls[0][0];
    expect(command.initial_location).toEqual({
      address: "123 Main", address_line_2: "Unit 2", nickname: "Rear door",
      city: "Tampa", state: "FL", postal_code: "33602", country: "US",
    });
    expect(command.request_id).toBeTruthy();
    create.mock.calls[0][1].onError(new Error("lost response"));
    await user.click(screen.getByRole("button", { name: "Create customer" }));
    expect(create.mock.calls[1][0]).toEqual(command);
    expect(check).toHaveBeenCalledTimes(1);
    create.mock.calls[1][1].onError({ response: { status: 409 } });
    await user.click(screen.getByRole("button", { name: "Create customer" }));
    expect(check).toHaveBeenCalledTimes(2);
    expect(create.mock.calls[2][0].request_id).not.toBe(command.request_id);
  });

  it("pages past an entirely withheld roster without treating the page as empty", async () => {
    const user = userEvent.setup();
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({
      data: { items: [], withheld: 20, page: 1, total_count: 21, total_pages: 2, page_size: 20 },
    } as never);
    render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
    expect(screen.getByText(/20 results were withheld/)).toBeVisible();
    expect(screen.queryByText("This roster page is no longer available.")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(customerHooks.useCustomerSearch).toHaveBeenLastCalledWith(expect.objectContaining({ page: 2 }));
  });

  it("keeps archived activity accessible and gates restoration without opening hidden detail", async () => {
    const user = userEvent.setup();
    const restore = vi.fn();
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({
      data: { items: [{ id: "prior", customer_number: "CUS-1", display_name: "Archived Name", updated_at: "2026-01-02T12:00:00Z", archived_at: "2026-01-01",
        matching_channels: ["secondary_phone"], matching_contacts: [
          { id: "old", customer_id: "prior", first_name: "Alex", matching_channels: ["office_phone"] },
          { id: "name", customer_id: "prior", first_name: "Taylor", title: "Caretaker", active: false },
          { id: "wrong", customer_id: "other", first_name: "Foreign contact" },
        ],
        primary_location: { id: "home", customer_id: "prior", address_line_1: "10 Main" },
        matching_locations: [
          { id: "former", customer_id: "prior", active: false, address_line_1: "22 Hill", address_line_2: "Unit 2" },
          { id: "wrong", customer_id: "other", address_line_1: "Foreign address" },
        ],
      }], page: 1, total_count: 1, total_pages: 1, page_size: 20 },
    } as never);
    vi.mocked(customerHooks.useCustomerTimeline).mockReturnValue({
      data: { items: [{ id: "one", timestamp: "2026-01-01", summary: "Archive recorded", actor: { display_name: "Jordan" } }], total_count: 26, total_pages: 2 },
    } as never);
    vi.mocked(customerHooks.useCustomerMutations).mockReturnValue({
      create: mutation, duplicateCheck: mutation, restore: { ...mutation, mutate: restore },
    } as never);
    const view = render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
    expect(screen.queryByRole("link", { name: /Archived Name/ })).toBeNull();
    expect(screen.getByText("Matched · Secondary phone")).toBeVisible();
    expect(screen.getByText(/Archived customer contact.*Alex.*Office phone/)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "View activity" }));
    expect(screen.getByText(/Archive recorded/)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Next activity" }));
    expect(customerHooks.useCustomerTimeline).toHaveBeenLastCalledWith("prior", 2, 25, "");
    expect(screen.getByText(/Archive recorded.*Jordan/)).toBeVisible();
    await user.selectOptions(screen.getByLabelText("Archived activity type"), "customer");
    expect(customerHooks.useCustomerTimeline).toHaveBeenLastCalledWith("prior", 1, 25, "customer");
    expect(screen.getByText(/Taylor.*Caretaker.*Inactive/)).toBeVisible();
    expect(screen.getByText("Inactive location · 22 Hill, Unit 2")).toBeVisible();
    expect(screen.getByText("Directory location · 10 Main")).toBeVisible();
    expect(screen.queryByText(/Foreign/)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Restore customer" }));
    expect(restore).not.toHaveBeenCalled();
    expect(within(screen.getByRole("dialog")).getByText("Inactive location · 22 Hill, Unit 2")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Confirm restore" }));
    expect(restore).toHaveBeenCalledOnce();
    view.unmount();
    permissions.clear();
    render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
    expect(screen.queryByRole("button", { name: "Restore customer" })).toBeNull();
    expect(screen.getByRole("button", { name: "View activity" })).toBeVisible();
  });

  it("renders phone-safe customer links to durable detail routes", () => {
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({
      isLoading: false,
      isError: false,
      data: {
        items: [
          {
            id: "customer-1",
            customer_type: "individual",
            first_name: "Alex",
            last_name: "Rivera",
            business_name: null,
            primary_phone: "555-0100",
            secondary_phone: null,
            email: "alex@example.com",
            preferred_contact_method: "phone",
            status: "active",
            source: "referral",
            is_vip: false,
            internal_notes: null,
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
            archived_at: null,
            primary_location: {
              id: "location-1",
              address_line_1: "10 Main Street",
              city: "Raleigh",
              state: "NC",
              postal_code: "27601",
            },
          },
        ],
        total_count: 1,
        page: 1,
        page_size: 20,
        total_pages: 1,
      },
    } as never);

    render(
      <MemoryRouter>
        <CustomerManagement />
      </MemoryRouter>,
    );

    expect(screen.getByRole("link", { name: /Alex Rivera/ })).toHaveAttribute(
      "href",
      "/customers/customer-1",
    );
    expect(screen.getByText("10 Main Street, Raleigh, NC 27601")).toBeInTheDocument();
    expect(customerHooks.useCustomerSearch).toHaveBeenCalledWith(
      expect.objectContaining({ sort_by: "display_name", sort_direction: "asc" }),
    );
  });

  it("renders migrated and TwelveHats matches in one normal customer search", async () => {
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({
      isLoading: false,
      isError: false,
      data: {
        items: [
          { id: "customer-migrated", display_name: "Richard Ratliff", customer_type: "residential", first_name: "Richard", last_name: "Ratliff", business_name: null, primary_phone: "555-0102", email: "richard@example.com", status: "active", source: "unknown", is_vip: false },
          { id: "customer-native", display_name: "Richard Ratliff HVAC", customer_type: "commercial", first_name: "Richard", last_name: "Ratliff", business_name: "Richard Ratliff HVAC", primary_phone: "555-0103", email: "office@example.com", status: "active", source: "referral", is_vip: false },
        ],
        total_count: 2, page: 1, page_size: 20, total_pages: 1,
      },
    } as never);

    render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
    await userEvent.type(screen.getByRole("textbox", { name: "Search customers" }), "Richard Ratliff");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));

    expect(screen.getByText("Richard Ratliff", { exact: true }).closest("a")).toHaveAttribute("href", "/customers/customer-migrated");
    expect(screen.getByRole("link", { name: /Richard Ratliff HVAC/ })).toHaveAttribute("href", "/customers/customer-native");
    expect(screen.queryByText(/Legacy|Historical HCP|Imported Customers/)).not.toBeInTheDocument();
  });

  it("explains alternate phone matches and preserves the submitted phone after visiting the contact", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    const user = userEvent.setup();
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ data: {
      items: [{ id: "cust", display_name: "West", status: "active",
        matching_channels: ["secondary_phone", "untrusted"], matching_contacts: [
          { id: "lead", active: true, first_name: "Jess", last_name: "Smith", matching_channels: ["office_phone", "untrusted"] },
        ] }], total_count: 1, page: 1, page_size: 20, total_pages: 1,
    } } as never);
    render(<MemoryRouter initialEntries={["/customers"]}>
      <Routes>
        <Route path="/customers" element={<CustomerManagement />} />
        <Route path="/customers/:customerId" element={<CustomerDetailRoute />} />
      </Routes>
    </MemoryRouter>);
    await user.type(screen.getByLabelText("Search customers"), "555-0199");
    await user.click(screen.getByRole("button", { name: "Search" }));
    expect(screen.getByText("Matched · Secondary phone")).toBeVisible();
    expect(screen.queryByText(/untrusted/)).toBeNull();
    const link = screen.getByRole("link", { name: /Matching contact.*Jess Smith.*Office phone/ });
    expect(link).toHaveAttribute("href", "/customers/cust#contact-lead");
    await user.click(link);
    await user.click(screen.getByText("Return to results"));
    expect(screen.getByLabelText("Search customers")).toHaveValue("555-0199");
  });

  it("links a matching inactive contact and restores the contact search", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    const user = userEvent.setup();
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ data: {
      items: [{ id: "cust", display_name: "West", status: "active", matching_contacts: [
        { id: "lead", active: false, first_name: "Jess", last_name: "Smith", title: "Site lead" },
      ] }], total_count: 1, page: 1, page_size: 20, total_pages: 1,
    } } as never);
    render(<MemoryRouter initialEntries={["/customers"]}>
      <Routes>
        <Route path="/customers" element={<CustomerManagement />} />
        <Route path="/customers/:customerId" element={<CustomerDetailRoute />} />
      </Routes>
    </MemoryRouter>);
    await user.type(screen.getByLabelText("Search customers"), "Jess");
    await user.click(screen.getByRole("button", { name: "Search" }));
    const link = screen.getByRole("link", { name: /Inactive contact.*Jess Smith.*Site lead/ });
    expect(link).toHaveAttribute("href", "/customers/cust#contact-lead");
    await user.click(link);
    expect(screen.getByText("Return to results")).toHaveAttribute("data-contact", "lead");
    await user.click(screen.getByText("Return to results"));
    expect(screen.getByLabelText("Search customers")).toHaveValue("Jess");
  });

  it("links each matching site to its own card and returns to the submitted address", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    const user = userEvent.setup();
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({
      data: {
        items: [{ id: "cust", display_name: "West", status: "active", matching_locations: [
          { id: "new", address_line_1: "2 Lake", address_line_2: "Unit 2", nickname: "Shop" },
          { id: "old", active: false, address_line_1: "1 Lake" },
        ] }],
        total_count: 1, page: 1, page_size: 20, total_pages: 1,
      },
    } as never);
    render(<MemoryRouter initialEntries={["/customers"]}>
      <Routes>
        <Route path="/customers" element={<CustomerManagement />} />
        <Route path="/customers/:customerId" element={<CustomerDetailRoute />} />
      </Routes>
    </MemoryRouter>);
    await user.type(screen.getByLabelText("Search customers"), "Lake");
    await user.click(screen.getByRole("button", { name: "Search" }));
    expect(screen.getByRole("link", { name: /Inactive location.*1 Lake/ }))
      .toHaveAttribute("href", "/customers/cust#service-location-old");
    await user.click(screen.getByRole("link", { name: /Shop, 2 Lake, Unit 2/ }));
    expect(screen.getByText("Return to results")).toHaveAttribute("data-site", "new");
    await user.click(screen.getByText("Return to results"));
    expect(screen.getByLabelText("Search customers")).toHaveValue("Lake");
  });

  it("restores submitted search, filters and page without putting a contact into route state", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    const user = userEvent.setup();
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({
      isLoading: false,
      data: {
        items: [{ id: "customer-global", display_name: "Taylor Home", customer_type: "residential", status: "active", source: "unknown" }],
        total_count: 60, page: 1, page_size: 20, total_pages: 3,
      },
    } as never);
    function Location() {
      const location = useLocation();
      return <output data-testid="navigation">{JSON.stringify([location.pathname,location.search,location.state])}</output>;
    }
    render(<MemoryRouter initialEntries={["/customers"]}>
      <Location />
      <Routes>
        <Route path="/customers" element={<CustomerManagement />} />
        <Route path="/customers/:customerId" element={<CustomerDetailRoute />} />
      </Routes>
    </MemoryRouter>);
    await user.type(screen.getByLabelText("Search customers"), "7275551212");
    await user.type(screen.getByLabelText("Narrow customers by service location"), "Main unit 5");
    await user.click(screen.getByRole("button", { name: "Search" }));
    await user.click(screen.getByText("More filters"));
    await user.selectOptions(screen.getByLabelText("Customer status"), "active");
    await user.selectOptions(screen.getByLabelText("Preferred contact assignment"), "no");
    await user.selectOptions(screen.getByLabelText("Active service locations"), "yes");
    await user.selectOptions(screen.getByLabelText("VIP status"), "no");
    await user.selectOptions(screen.getByLabelText("Sort customers by"), "updated_at");
    await user.selectOptions(screen.getByLabelText("Customer sort direction"), "desc");
    await user.click(screen.getByRole("button", { name: "Next" }));
    await user.click(screen.getByRole("link", { name: /Taylor Home/ }));
    expect(screen.getByTestId("navigation")).not.toHaveTextContent("7275551212");
    expect(screen.getByTestId("navigation")).not.toHaveTextContent("Main unit 5");
    await user.click(screen.getByText("Return to results"));
    expect(screen.getByLabelText("Search customers")).toHaveValue("7275551212");
    expect(screen.getByTestId("navigation")).not.toHaveTextContent("7275551212");
    expect(historySearch).toHaveBeenLastCalledWith("7275551212", 0, "Main unit 5");
    expect(screen.getByText(/Saved customers · active/)).toHaveTextContent(
      "no preferred contact assigned · with active service location · non-VIP · sorted by last updated descending",
    );
    expect(screen.getByLabelText("Narrow customers by service location")).toHaveValue("Main unit 5");
    expect(customerHooks.useCustomerSearch).toHaveBeenLastCalledWith(expect.objectContaining({
      query: "7275551212", status: "active", page: 2, location_query: "Main unit 5", is_vip: false,
      has_preferred_contact: false, has_active_service_locations: true, sort_by: "updated_at", sort_direction: "desc",
    }));
    await user.click(screen.getByText("Clear filters"));
    expect(screen.getByLabelText("Narrow customers by service location")).toHaveValue("");
    expect(customerHooks.useCustomerSearch).toHaveBeenLastCalledWith(expect.objectContaining({
      query: undefined, page: 1, location_query: undefined, is_vip: undefined,
      has_preferred_contact: undefined, has_active_service_locations: undefined, sort_by: "display_name", sort_direction: "asc",
    }));
  });

  it("returns to the linked history page and discards the search after a grant change", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    const user = userEvent.setup();
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    historySearch.mockImplementation((_query, offset) => ({
      data: {
        items: offset ? [{ source_customer_id: "source", native_customer_id: "native", display_name: "Linked customer" }] : [],
        match_count: 21, limited: !offset,
      },
    }));
    render(<MemoryRouter initialEntries={["/customers"]}>
      <Routes>
        <Route path="/customers" element={<CustomerManagement />} />
        <Route path="/customers/:customerId" element={<CustomerDetailRoute />} />
      </Routes>
    </MemoryRouter>);
    await user.type(screen.getByLabelText("Search customers"), "Main Street{Enter}");
    await user.click(screen.getByRole("button", { name: "More customers" }));
    await user.click(screen.getByRole("link", { name: /Linked customer/ }));
    await user.click(screen.getByText("Return to results"));
    expect(historySearch).toHaveBeenLastCalledWith("Main Street", 20, "");
    await user.click(screen.getByRole("link", { name: /Linked customer/ }));
    permissions.delete("COMPANY_CUSTOMER_MANAGE");
    await user.click(screen.getByText("Return to results"));
    expect(historySearch).toHaveBeenLastCalledWith("", 0, "");
    expect(screen.getByLabelText("Search customers")).toHaveValue("");
  });

  it("isolates malformed historical rows and retries without resetting the native search", async () => {
    const user = userEvent.setup();
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false } as never);
    let malformed = true;
    historySearch.mockImplementation((query) => query && malformed
      ? { data: { items: [null] } }
      : { data: { items: [], match_count: 0, limited: false } });
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
      await user.type(screen.getByLabelText("Search customers"), "Pine{Enter}");
      expect(screen.getByText("Imported history could not be displayed")).toBeVisible();
      expect(screen.getByRole("button", { name: "New Customer" })).toBeEnabled();
      malformed = false;
      await user.click(screen.getByRole("button", { name: "Retry imported history" }));
      expect(screen.getByText("No additional customers match.")).toBeVisible();
      expect(screen.getByLabelText("Search customers")).toHaveValue("Pine");
    } finally {
      errors.mockRestore();
    }
  });

  it("accepts global-search results without requiring a legacy mode", () => {
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({
      isLoading: false,
      isError: false,
      data: {
        items: [{ id: "customer-global", display_name: "Taylor Home", customer_type: "residential", first_name: "Taylor", last_name: "Home", business_name: null, primary_phone: "555-0100", email: null, status: "active", source: "unknown", is_vip: false }],
        total_count: 1, page: 1, page_size: 20, total_pages: 1,
      },
    } as never);

    render(<MemoryRouter initialEntries={["/customers?query=Taylor"]}><CustomerManagement /></MemoryRouter>);

    expect(customerHooks.useCustomerSearch).toHaveBeenCalledWith(expect.objectContaining({ query: "Taylor" }));
    expect(screen.getByRole("link", { name: /Taylor Home/ })).toHaveAttribute("href", "/customers/customer-global");
    expect(screen.queryByText(/legacy mode|imported customers/i)).not.toBeInTheDocument();
  });

  it("keeps source reconciliation out of the daily Customer workspace", () => {
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({
      isLoading: false,
      isError: false,
      data: { items: [], total_count: 0, page: 1, page_size: 20, total_pages: 0 },
    } as never);

    render(<MemoryRouter><CustomerManagement /></MemoryRouter>);

    expect(administrationHooks.useMigrationReadiness).not.toHaveBeenCalled();
    expect(screen.queryByText("Source accounting and reconciliation")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Refresh source classification" })).not.toBeInTheDocument();
  });

  it("distinguishes authentication failure from an empty customer list", () => {
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({
      isLoading: false,
      isError: true,
      error: { isAxiosError: true, response: { status: 401 } },
    } as never);

    render(
      <MemoryRouter>
        <CustomerManagement />
      </MemoryRouter>,
    );

    expect(screen.getByText("Authentication required")).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "No customers yet." }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });

  it("keeps customer search labels source-neutral when a migrated response contains null", () => {
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({
      isLoading: false,
      isError: false,
      data: {
        items: [
          {
            id: "customer-null-source",
            customer_type: "business",
            first_name: null,
            last_name: null,
            business_name: "Legacy Customer",
            primary_phone: "555-0101",
            email: null,
            status: "active",
            source: null,
            is_vip: false,
          },
        ],
        total_count: 1, page: 1, page_size: 20, total_pages: 1,
      },
    } as never);

    render(
      <MemoryRouter>
        <CustomerManagement />
      </MemoryRouter>,
    );

    expect(screen.getByText("Number unavailable · business")).toBeInTheDocument();
  });

  it("keeps authorized customer evidence visible without exposing manage controls", () => {
    permissions.clear();
    permissions.add("COMPANY_CUSTOMER_READ");
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({
      isLoading: false,
      isError: false,
      data: {
        items: [{
          id: "customer-1", customer_type: "individual", first_name: "Alex",
          last_name: "Rivera", business_name: null, primary_phone: "555-0100",
          email: null, status: "active", source: "referral", is_vip: false,
        }],
        total_count: 1, page: 1, page_size: 20, total_pages: 1,
      },
    } as never);

    render(<MemoryRouter><CustomerManagement /></MemoryRouter>);

    expect(screen.getByRole("link", { name: /Alex Rivera/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New customer" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Refresh source classification" })).not.toBeInTheDocument();
  });

  it("offers a non-admitting source-population refresh to Customer managers", async () => {
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({
      isLoading: false,
      isError: false,
      data: { items: [], total_count: 0, page: 1, page_size: 20, total_pages: 0 },
    } as never);

    render(<MemoryRouter><CustomerMigrationControls /></MemoryRouter>);
    await userEvent.click(screen.getByRole("button", { name: "Refresh source classification" }));

    expect(populationRefresh.mutate).toHaveBeenCalledWith();
    expect(screen.getByText(/exact provider identity and validated source evidence/i)).toBeInTheDocument();
  });

  it("offers deterministic admission without fuzzy merging", async () => {
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({
      isLoading: false,
      isError: false,
      data: { items: [], total_count: 0, page: 1, page_size: 20, total_pages: 0 },
    } as never);

    render(<MemoryRouter><CustomerMigrationControls /></MemoryRouter>);
    await userEvent.click(
      screen.getByRole("button", { name: "Admit deterministic Customers" }),
    );

    expect(cleanMajorityAdmission.mutate).toHaveBeenCalledWith();
    expect(screen.getByText(/never performs a fuzzy merge/i)).toBeInTheDocument();
  });

  it("reports admitted and quarantined records independently", () => {
    vi.mocked(customerHooks.useCustomerCleanMajorityAdmission).mockReturnValue({
      ...cleanMajorityAdmission,
      data: {
        selected: 20,
        processed: 20,
        admitted: 18,
        replayed: 0,
        quarantined: 2,
        rejected: 0,
        provider_unavailable: 0,
        quarantine_records: [{ source_customer_id: "provider-2", reason_code: "deterministic_admission_review_required", reason: "The exact provider evidence requires Migration review." }],
        remaining_unexplained: 0,
      },
    } as never);
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({
      isLoading: false,
      isError: false,
      data: { items: [], total_count: 0, page: 1, page_size: 20, total_pages: 0 },
    } as never);

    render(<MemoryRouter><CustomerMigrationControls /></MemoryRouter>);

    expect(screen.getByText(/20 processed/)).toBeInTheDocument();
    expect(screen.getByText(/18 created/)).toBeInTheDocument();
    expect(screen.getByText(/2 held or quarantined/)).toBeInTheDocument();
    expect(screen.getByText(/0 unexplained/)).toBeInTheDocument();
    expect(screen.getByText("Provider Customer provider-2")).toBeInTheDocument();
    expect(screen.getByText(/requires Migration review/)).toBeInTheDocument();
  });

  it("renders bounded refresh counts without claiming Customer admission", () => {
    vi.mocked(customerHooks.useCustomerPopulationRefresh).mockReturnValue({
      ...populationRefresh,
      data: {
        counts: { total: 1540, bound: 2, held: 3, ambiguous: 4, unexplained: 1531 },
      },
    } as never);
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({
      isLoading: false,
      isError: false,
      data: { items: [], total_count: 0, page: 1, page_size: 20, total_pages: 0 },
    } as never);

    render(<MemoryRouter><CustomerMigrationControls /></MemoryRouter>);

    expect(screen.getByText(/1,540 accepted source Customers/)).toBeInTheDocument();
    expect(screen.getByText(/No Customer admission was performed/)).toBeInTheDocument();
  });

  it("does not claim an empty upstream source when no native records are admitted", () => {
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({
      isLoading: false, isError: false,
      data: { items: [], total_count: 0, page: 1, page_size: 20, total_pages: 0 },
    } as never);

    render(<MemoryRouter><CustomerManagement /></MemoryRouter>);

    expect(screen.getByText("No Customer records are available.")).toBeInTheDocument();
    expect(screen.getByText(/Customer history may still be importing or reconciling/i)).toBeInTheDocument();
  });

  it("recovers safely when a changed result set leaves the current page empty", () => {
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({
      isLoading: false, isError: false,
      data: { items: [], total_count: 21, page: 2, page_size: 20, total_pages: 2 },
    } as never);

    render(<MemoryRouter><CustomerManagement /></MemoryRouter>);

    expect(screen.getByText("This roster page is no longer available.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Return to first page" })).toBeInTheDocument();
  });

  it("keeps held source records distinct from admitted Customers and shows the source date", () => {
    permissions.add("COMPANY_ADMINISTER");
    vi.mocked(administrationHooks.useMigrationReadiness).mockReturnValue({
      isLoading: false, isError: false,
      data: { overall_status: "PARTIAL", stale: false, historical_window: { ends_on: "2026-09-10" }, counts: [{ domain: "Customers", source: 100, migrated: 90, held: 5, exception: 3, non_applicable: 0, deferred: 1, unresolved: 1, delta: 0 }] },
    } as never);
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false, isError: false, data: { items: [], total_count: 0, page: 1, page_size: 20, total_pages: 0 } } as never);

    render(<MemoryRouter><CustomerMigrationControls /></MemoryRouter>);

    expect(screen.getByLabelText("Customer data import administration")).toHaveTextContent("Sealed source projection through 2026-09-10");
    expect(screen.getByText("90 projected / 100 acquired source")).toBeInTheDocument();
    expect(screen.getByText(/5 held · 3 exception · 1 deferred · 1 unresolved · delta 0/)).toBeInTheDocument();
    expect(screen.getByText("Source population is partial")).toBeInTheDocument();
    expect(screen.getByText(/remain outside Customer authority/i)).toBeInTheDocument();
  });

  it("makes stale source evidence explicit without disabling the native roster", () => {
    permissions.add("COMPANY_ADMINISTER");
    vi.mocked(administrationHooks.useMigrationReadiness).mockReturnValue({
      isLoading: false,
      isError: false,
      data: {
        overall_status: "PARTIAL",
        stale: true,
        historical_window: { ends_on: "2026-08-27" },
        counts: [{ domain: "Customers", source: 100, migrated: 100, held: 0, exception: 0, non_applicable: 0, deferred: 0, unresolved: 0, delta: 0 }],
      },
    } as never);
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({
      isLoading: false,
      isError: false,
      data: { items: [], total_count: 0, page: 1, page_size: 20, total_pages: 0 },
    } as never);

    render(<MemoryRouter><CustomerMigrationControls /></MemoryRouter>);

    expect(screen.getByText("Stale source projection")).toBeInTheDocument();
    expect(screen.getByText("Source projection is stale")).toBeInTheDocument();
    expect(screen.getByText(/do not treat this source population or as-of date as current/i)).toBeInTheDocument();
  });

  it("offers a safe retry when source readiness is unavailable", async () => {
    const refetch = vi.fn();
    permissions.add("COMPANY_ADMINISTER");
    vi.mocked(administrationHooks.useMigrationReadiness).mockReturnValue({
      isLoading: false,
      isError: true,
      error: { isAxiosError: true, response: { status: 503 } },
      refetch,
    } as never);
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({
      isLoading: false,
      isError: false,
      data: { items: [], total_count: 0, page: 1, page_size: 20, total_pages: 0 },
    } as never);

    render(<MemoryRouter><CustomerMigrationControls /></MemoryRouter>);
    await userEvent.click(screen.getByRole("button", { name: "Retry source accounting" }));

    expect(refetch).toHaveBeenCalledOnce();
    expect(screen.getByText(/Customer work remains usable, but source completeness and freshness are unverified/i)).toBeInTheDocument();
  });

  it("requests every roster page instead of treating the first page as complete", async () => {
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({
      isLoading: false, isError: false,
      data: { items: [{ id: "customer-1", display_name: "First Page", customer_type: "residential", first_name: null, last_name: null, business_name: "First Page", primary_phone: "", email: null, status: "active", source: "unknown", is_vip: false }], total_count: 41, page: 1, page_size: 20, total_pages: 3 },
    } as never);

    render(<MemoryRouter><CustomerManagement /></MemoryRouter>);
    expect(screen.getByText(/Showing 1–20 of 41 Customers/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Next" }));

    expect(customerHooks.useCustomerSearch).toHaveBeenLastCalledWith(expect.objectContaining({ page: 2, page_size: 20 }));
  });

  it.each(["Alex Rivera", "727-555-0198", "880 Enterprise Boulevard"])(
    "sends supported %s search to authoritative server search",
    async (searchValue) => {
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false, isError: false, data: { items: [], total_count: 0, page: 1, page_size: 20, total_pages: 0 } } as never);
    render(<MemoryRouter><CustomerManagement /></MemoryRouter>);

    await userEvent.type(screen.getByRole("textbox", { name: "Search customers" }), searchValue);
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Customer status" }), "active");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));

    expect(customerHooks.useCustomerSearch).toHaveBeenLastCalledWith(expect.objectContaining({ query: searchValue, status: "active", page: 1 }));
  });

  it("keeps archived Customers outside the default roster and exposes an explicit filter", async () => {
    vi.mocked(customerHooks.useCustomerSearch).mockReturnValue({ isLoading: false, isError: false, data: { items: [], total_count: 0, page: 1, page_size: 20, total_pages: 0 } } as never);
    render(<MemoryRouter><CustomerManagement /></MemoryRouter>);

    expect(customerHooks.useCustomerSearch).toHaveBeenLastCalledWith(expect.objectContaining({ record_state: "current" }));
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Customer record state" }), "archived");
    expect(customerHooks.useCustomerSearch).toHaveBeenLastCalledWith(expect.objectContaining({ record_state: "archived", page: 1 }));
    expect(screen.getByText("No Customers match these filters.")).toBeVisible();
  });
});
