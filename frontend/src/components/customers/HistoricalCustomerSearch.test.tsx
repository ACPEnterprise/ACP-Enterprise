import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { apiClient } from "../../api/client";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ImportedEstimateHistory } from "./ImportedEstimateHistory";
import { HistoricalCustomerSearch } from "./HistoricalCustomerSearch";

const searchHook = vi.fn();
const historyHook = vi.fn();
const authState = { activeCompany: { id: "company-1", default_branch_id: "branch-1", branches: [] }, sessionId: "session-1" };

const hasPermission = vi.fn();
vi.mock("../../auth", () => ({ useAuth: () => authState, useHasPermission: (code: string) => hasPermission(code) }));

vi.mock("../../hooks/useHcpSourceHistory", () => ({
  useHcpHistoricalCustomerSearch: (query: string, offset: number) => searchHook(query, offset),
  useHcpCustomerSourceHistoryBySource: (sourceId: string | null) => historyHook(sourceId),
}));

describe("HistoricalCustomerSearch", () => {
  beforeEach(() => {
    hasPermission.mockReturnValue(true);
    authState.activeCompany.id = "company-1";
    authState.activeCompany.default_branch_id = "branch-1";
    authState.sessionId = "session-1";
    searchHook.mockReturnValue({ isLoading: false, isError: false, data: undefined });
    historyHook.mockReturnValue({ isLoading: false, isError: false, data: undefined });
  });

  it.each(["native", "source"])("separates estimates without IDs from the %s property and rejects stale links", async mode => {
    const manifest = "b".repeat(64);
    const native = mode === "native";
    const binding = native ? { native_customer_id: "customer", native_location_id: "location" } : {};
    const row = { customer_id: "owner", id: "estimate", location_id: "site", number: "312",
      address: "12 Main St", options: [{ notes: ["Property note"] }] };
    const data = {
      ...binding, contract: "hcp-customer-estimates/v1", mutation_authority: "none", branch_id: "branch-1",
      source_customer_id: "owner", source_manifest_sha256: manifest, location_id: "site", withheld: 0,
      unlinked_estimate_count: 2, missing_location_id: false, items: [row],
    };
    const separate = { ...data, missing_location_id: true, items: [
      { ...row, id: "other", number: "201", location_id: null, options: [{ notes: ["Side gate"] }],
        earlier: { ...row, id: "other", cutoff: "2026-01-01" } },
      { ...row, id: "moved", number: "202", location_id: null, earlier_cutoff: "2026-01-01", options: [] },
      row, { ...row, location_id: undefined, id: "malformed" },
    ] };
    const get = vi.spyOn(apiClient, "get").mockResolvedValueOnce({ data } as never)
      .mockResolvedValueOnce({ data: { ...separate, source_customer_id: "changed" } } as never)
      .mockResolvedValueOnce({ data: separate } as never)
      .mockResolvedValueOnce({ data } as never);
    try {
      render(<QueryClientProvider client={new QueryClient()}>
        {native ? <ImportedEstimateHistory customerId="customer" savedLocationId="location" initiallyOpen />
          : <ImportedEstimateHistory sourceId="owner" locationId="site" manifest={manifest} />}
      </QueryClientProvider>);
      fireEvent.click(await screen.findByText("View customer estimates without location IDs (2)"));
      await screen.findByText("Retry estimate history");
      expect(screen.queryByText(/Property note|Side gate/)).toBeNull();
      expect(get.mock.calls[1][1]?.params).toEqual({
        ...(native ? { customer_id: "customer", native_location_id: "location" }
          : { source_customer_id: "owner", location_id: "site" }),
        expected_pin: manifest, missing_location_id: true,
      });
      fireEvent.click(screen.getByText("Retry estimate history"));
      fireEvent.click(await screen.findByText(/Estimate 201/));
      expect(screen.getByText(/Side gate/)).toBeVisible();
      expect(screen.getByText(/Earlier estimate 202/)).toBeVisible();
      expect(screen.getByText(/does not establish which property/)).toBeVisible();
      expect(screen.queryByText(/Property note|Estimate 312|location · site|at HCP location/)).toBeNull();
      fireEvent.change(screen.getByLabelText("Filter imported estimates"), { target: { value: "gate" } });
      expect(screen.getByText("1–1 of 1 imported estimates")).toBeVisible();
      fireEvent.click(screen.getByText("Return to property estimates"));
      expect(await screen.findByText(/Estimate 312/)).toBeVisible();
      expect(screen.queryByText(/Side gate|Earlier estimate 202/)).toBeNull();
      expect(get).toHaveBeenCalledTimes(4);
    } finally {
      get.mockRestore();
    }
  });

  it("opens only the selected historical customer's estimates without job or full history access", async () => {
    hasPermission.mockImplementation(code => ["COMPANY_CUSTOMER_READ", "COMPANY_ESTIMATE_READ"].includes(code));
    const pin = "a".repeat(64);
    searchHook.mockReturnValue({ data: { source_manifest_sha256: pin, match_count: 1,
      items: [{ source_customer_id: "source", display_name: "West" }] } });
    const data = {
      contract: "hcp-customer-estimates/v1", branch_id: "branch-1", mutation_authority: "none",
      source_manifest_sha256: pin, source_customer_id: "source", withheld: 0,
      items: [{ id: "est", customer_id: "source", number: "221", options: [{ notes: ["Current note"] }],
        earlier: { id: "est", customer_id: "foreign", cutoff: "2025-01-01", options: [{ notes: ["Hidden note"] }] } }],
    };
    const get = vi.spyOn(apiClient, "get").mockResolvedValueOnce({ data: { ...data, source_manifest_sha256: "b".repeat(64) } } as never)
      .mockResolvedValueOnce({ data } as never);
    const client = new QueryClient();
    const view = () => <QueryClientProvider client={client}><HistoricalCustomerSearch query="West" /></QueryClientProvider>;
    try {
      const screenView = render(view());
      fireEvent.click(screen.getByRole("button", { name: /West/ }));
      expect(await screen.findByText("Imported estimate history unavailable")).toBeVisible();
      expect(screen.queryByText(/Current note/)).toBeNull();
      fireEvent.click(screen.getByText("Retry estimate history"));
      fireEvent.click(await screen.findByText(/Estimate 221/));
      expect(screen.getByText("Estimate history is incomplete")).toBeVisible();
      expect(screen.getByText("Option note · Current note")).toBeVisible();
      expect(screen.queryByText(/Hidden note/)).toBeNull();
      expect(get).toHaveBeenLastCalledWith("/api/v1/migration/source-history/estimates",
        expect.objectContaining({ params: { source_customer_id: "source", expected_pin: pin } }));
      expect(historyHook).toHaveBeenLastCalledWith(null);
      hasPermission.mockImplementation(code => code === "COMPANY_CUSTOMER_READ");
      screenView.rerender(view());
      expect(screen.queryByText(/Current note/)).toBeNull();
      expect(screen.getByText(/limited to directory information/)).toBeVisible();
    } finally { get.mockRestore(); }
  });

  it("loads native estimate history on demand, filters earlier notes and separates disputed rows", async () => {
    const row = { id: "last", number: "73", customer_id: "owner", address: "10 Maple", options: [] };
    const data = {
      contract: "hcp-customer-estimates/v1", native_customer_id: "native", mutation_authority: "none",
      branch_id: "branch-1", source_manifest_sha256: "a".repeat(64), source_customer_id: "owner", withheld: 1,
      items: [
        ...Array.from({ length: 10 }, (_, i) => ({ ...row, id: "early" + i, number: String(i) })),
        { ...row, earlier: { ...row, cutoff: "2025-12-01", options: [{ name: "Valve", notes: ["Café entrance"] }] } },
        { ...row, customer_id: "other", id: "foreign", number: "Private" },
      ],
    };
    const get = vi.spyOn(apiClient, "get").mockResolvedValueOnce({ data: { ...data, native_customer_id: "other" } } as never)
      .mockResolvedValueOnce({ data } as never);
    try {
      render(<QueryClientProvider client={new QueryClient()}><ImportedEstimateHistory customerId="native" /></QueryClientProvider>);
      expect(get).not.toHaveBeenCalled();
      fireEvent.click(screen.getByText("View imported estimates"));
      fireEvent.click(await screen.findByText("Retry estimate history"));
      expect(await screen.findByText("1–10 of 11 imported estimates")).toBeVisible();
      expect(get).toHaveBeenLastCalledWith("/api/v1/migration/source-history/estimates",
        expect.objectContaining({ params: { customer_id: "native" } }));
      fireEvent.click(screen.getByText("More imported estimates"));
      expect(screen.getByText("11–11 of 11 imported estimates")).toBeVisible();
      expect(screen.queryByText(/Private/)).toBeNull();
      fireEvent.change(screen.getByLabelText("Filter imported estimates"), { target: { value: "cafe valve" } });
      expect(screen.getByText("1–1 of 1 imported estimates")).toBeVisible();
      fireEvent.click(screen.getByText(/Estimate 73/));
      expect(screen.getByText("Earlier estimate 73 · Source cutoff 2025-12-01")).toBeVisible();
      expect(screen.getByText("Option note · Café entrance")).toBeVisible();
      expect(screen.getByText(/withheld for reconciliation · 2/)).toBeVisible();
      expect(get).toHaveBeenCalledTimes(2);
    } finally { get.mockRestore(); }
  });

  it.each([false, true])("opens estimates at one matched location without job access (exact lookup %s)", async exact => {
    hasPermission.mockImplementation(code => ["COMPANY_CUSTOMER_READ", "COMPANY_ESTIMATE_READ"].includes(code));
    const pin = "b".repeat(64);
    const site = { id: "Bay-A", address: "81 Bay St" };
    const item = { source_customer_id: "owner", display_name: "Customer", ...(exact
      ? { matching_reference: { ...site, kind: "location" } }
      : { matching_sites: [site, { ...site, id: "Bay-B" }] }) };
    searchHook.mockReturnValue({ data: { source_manifest_sha256: pin, match_count: 1, items: [item] } });
    const row = { id: "est", customer_id: "owner", number: "73", location_id: site.id, address: site.address,
      options: [{ notes: ["Original work"] }], earlier_cutoff: "2025-12-01" };
    const data = { contract: "hcp-customer-estimates/v1", mutation_authority: "none", branch_id: "branch-1",
      source_manifest_sha256: pin, source_customer_id: "owner", withheld: 0, location_id: site.id,
      items: [row, { ...row, id: "other", location_id: "Bay-B", options: [{ notes: ["Other site"] }] }] };
    const get = vi.spyOn(apiClient, "get").mockResolvedValueOnce({ data: { ...data, location_id: "Bay-B" } } as never)
      .mockResolvedValueOnce({ data } as never);
    try {
      render(<QueryClientProvider client={new QueryClient()}>
        <HistoricalCustomerSearch query={exact ? "Bay-A" : "81 Bay St"} />
      </QueryClientProvider>);
      expect(screen.queryByText(/View (matched )?location history/)).toBeNull();
      expect(get).not.toHaveBeenCalled();
      fireEvent.click(screen.getByRole("button", { name: "View estimates for Bay-A" }));
      expect(await screen.findByText("Imported estimate history unavailable")).toBeVisible();
      fireEvent.click(screen.getByText("Retry estimate history"));
      fireEvent.click(await screen.findByText(/Earlier estimate 73/));
      expect(screen.getByText("Earlier version · Source cutoff 2025-12-01")).toBeVisible();
      expect(screen.getByText("Option note · Original work")).toBeVisible();
      expect(screen.queryByText(/Other site/)).toBeNull();
      expect(screen.getByText("Estimate history is incomplete")).toBeVisible();
      expect(get).toHaveBeenLastCalledWith("/api/v1/migration/source-history/estimates",
        expect.objectContaining({ params: { source_customer_id: "owner", expected_pin: pin, location_id: "Bay-A" } }));
    } finally { get.mockRestore(); }
  });

  it("separates current, earlier and unassigned estimates before searching customer notes", async () => {
    const row = { id: "est", customer_id: "owner", address: "81 Bay St", location_id: "Bay-B",
      number: "74", options: [{ notes: ["Latest work"] }] };
    const data = { contract: "hcp-customer-estimates/v1", native_customer_id: "native", mutation_authority: "none",
      branch_id: "branch-1", source_manifest_sha256: "a".repeat(64), source_customer_id: "owner", withheld: 0,
      items: [{ ...row, earlier: { ...row, number: "73", location_id: "Bay-A", cutoff: "2025-12-01",
        options: [{ notes: ["Old scope"] }] } }, { ...row, id: "other", number: "75", location_id: null }] };
    const get = vi.spyOn(apiClient, "get").mockResolvedValueOnce({ data } as never);
    try {
      render(<QueryClientProvider client={new QueryClient()}><ImportedEstimateHistory customerId="native" initiallyOpen /></QueryClientProvider>);
      const select = await screen.findByLabelText("Estimate location");
      fireEvent.change(select, { target: { value: "id:Bay-A" } });
      fireEvent.click(screen.getByText(/Earlier estimate 73/));
      expect(screen.getByText("Option note · Old scope")).toBeVisible();
      expect(screen.queryByText(/Latest work|Estimate 74/)).toBeNull();
      fireEvent.change(select, { target: { value: "id:Bay-B" } });
      expect(screen.queryByText(/Old scope|Earlier version available/)).toBeNull();
      fireEvent.change(screen.getByLabelText("Filter imported estimates"), { target: { value: "Old scope" } });
      expect(screen.getByText("No matches in available estimates.")).toBeVisible();
      fireEvent.change(screen.getByLabelText("Filter imported estimates"), { target: { value: "" } });
      fireEvent.change(select, { target: { value: "missing" } });
      expect(screen.getByText(/Estimate 75/)).toBeVisible();
      expect(screen.queryByText(/Estimate 74/)).toBeNull();
    } finally { get.mockRestore(); }
  });

  it("opens the exact job for an unnamed customer and removes the match on loss of job access", async () => {
    const pin = "b".repeat(64);
    const item = { source_customer_id: "owner", display_name: "Name unavailable", primary_location: "9 Bay Lane",
      matching_reference: { kind: "job", id: "job-42", address: "10 Main St" } };
    searchHook.mockReturnValue({ data: { source_manifest_sha256: pin, match_count: 1, items: [item] } });
    const get = vi.spyOn(apiClient, "get").mockResolvedValueOnce({ data: {
      contract: "hcp-service-history/v1", mutation_authority: "none", branch_id: "branch-1",
      source_customer_id: "owner", source_manifest_sha256: pin, locations: [],
      jobs: ["job-1", "job-42"].map(source_id => ({ source_id, description: "Details " + source_id, notes: [], attachments: [] })),
    } } as never);
    const client = new QueryClient();
    const view = () => <QueryClientProvider client={client}><HistoricalCustomerSearch query="job-42" /></QueryClientProvider>;
    try {
      const result = render(view());
      expect(screen.getByText("Matched HCP job ID · job-42 · 10 Main St")).toBeVisible();
      fireEvent.click(screen.getByText("View matched job"));
      expect(await screen.findByText("Details job-42")).toBeVisible();
      expect(screen.queryByText("Details job-1")).toBeNull();
      expect(get).toHaveBeenCalledTimes(1);
      hasPermission.mockReturnValue(false);
      result.rerender(view());
      expect(screen.queryByText(/10 Main St|Details job-42|View matched job/)).toBeNull();
      searchHook.mockReturnValue({ data: { source_manifest_sha256: pin, match_count: 1,
        items: [{ ...item, matching_reference: { kind: "location", id: "site-12", address: null } }] } });
      result.rerender(<HistoricalCustomerSearch query="site-12" />);
      expect(screen.getByText("Matched HCP location ID · site-12")).toBeVisible();
      expect(screen.queryByText("View matched job")).toBeNull();
    } finally {
      get.mockRestore();
      client.clear();
    }
  });

  it("opens each matching HCP property independently when the street address is shared", async () => {
    const pin = "b".repeat(64);
    const sites = ["site-10", "site-11"].map(id => ({ id, address: "81 Bay St" }));
    const item = { source_customer_id: "owner", display_name: "Name unavailable", primary_location: "81 Bay St",
      matching_sites: sites, native_customer_id: "linked", native_link_status: "linked" };
    searchHook.mockReturnValue({ data: { source_manifest_sha256: pin, match_count: 1, items: [item] } });
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: {
      contract: "hcp-service-history/v1", mutation_authority: "none", branch_id: "branch-1",
      source_customer_id: "owner", source_manifest_sha256: pin,
      locations: sites.map(site => ({ source_id: site.id, street: site.address })),
      jobs: sites.map(site => ({ source_id: "job-" + site.id, address: { source_id: site.id, street: site.address },
        description: "Work at " + site.id, notes: [], attachments: [] })),
    } } as never);
    const client = new QueryClient();
    try {
      render(<MemoryRouter><QueryClientProvider client={client}>
        <HistoricalCustomerSearch query="81 Bay St" nativeItems={[{ id: "linked" } as never]} />
      </QueryClientProvider></MemoryRouter>);
      const open = (id: string) => screen.getByRole("button", { name: "View location history for " + id });
      fireEvent.click(open("site-11"));
      expect(await screen.findByText("Work at site-11")).toBeVisible();
      expect(screen.queryByText("Work at site-10")).toBeNull();
      fireEvent.click(open("site-10"));
      expect(await screen.findByText("Work at site-10")).toBeVisible();
      expect(screen.queryByText("Work at site-11")).toBeNull();
    } finally { get.mockRestore(); client.clear(); }
  });

  it("keeps usable sites when other claims conflict and hides job actions without permission", () => {
    const item = { source_customer_id: "owner", display_name: "Customer", matching_sites: [
      { id: "shared", address: "Conflicting address" }, { id: "shared", address: "Other address" },
      { id: "good", address: null }, { id: "invalid", address: { private: "unknown" } },
    ] };
    searchHook.mockReturnValue({ data: { source_manifest_sha256: "b".repeat(64), match_count: 1, items: [item] } });
    const view = () => <HistoricalCustomerSearch query="customer" locationQuery="good" />;
    const result = render(view());
    expect(screen.getByRole("button", { name: "View location history for good" })).toBeVisible();
    expect(screen.queryByText(/Conflicting address|Other address|unknown/)).toBeNull();
    hasPermission.mockImplementation(code => code === "COMPANY_CUSTOMER_READ");
    result.rerender(view());
    expect(screen.getByText("Address unavailable · HCP location ID good")).toBeVisible();
    expect(screen.queryByText("View location history")).toBeNull();
  });

  it("keeps matched property jobs scoped through filtering and permission changes", async () => {
    const pin = "a".repeat(64);
    const item = { source_customer_id: "owner", display_name: "Owner",
      matching_reference: { kind: "location", id: "site-12", address: "10 Main" } };
    searchHook.mockReturnValue({ data: { source_manifest_sha256: pin, match_count: 1, items: [item] } });
    const get = vi.spyOn(apiClient, "get").mockResolvedValueOnce({ data: {
      contract: "hcp-service-history/v1", mutation_authority: "none", branch_id: "branch-1",
      source_customer_id: "owner", source_manifest_sha256: pin,
      locations: [{ source_id: "site-12", street: "10 Main" }, { source_id: "other", street: "Other address" }],
      jobs: ["site-12", "other", null].map((id, i) => ({ source_id: "job-" + i,
        address: { source_id: id, street: i ? "10 Main" : "Old street" },
        description: "Visit " + i, notes: [], attachments: [] })),
    } } as never);
    const client = new QueryClient();
    const view = () => <QueryClientProvider client={client}><HistoricalCustomerSearch query="site-12" /></QueryClientProvider>;
    try {
      const result = render(view());
      fireEvent.click(screen.getByText("View matched location history"));
      expect(await screen.findByText("Visit 0")).toBeVisible();
      expect(screen.getByText("Old street")).toBeVisible();
      fireEvent.change(screen.getByLabelText("Find an imported service job"), { target: { value: "missing" } });
      fireEvent.click(screen.getByText("Clear imported job filters"));
      expect(screen.getByText("Visit 0")).toBeVisible();
      expect(screen.queryByText(/Other address|Visit [12]/)).toBeNull();
      hasPermission.mockImplementation(code => code === "COMPANY_CUSTOMER_READ");
      result.rerender(view());
      expect(screen.queryByText(/matched location history|Visit 0/)).toBeNull();
      expect(screen.getByText(/Matched HCP location ID/)).toBeVisible();
    } finally {
      get.mockRestore();
      client.clear();
    }
  });

  it("drops a selected source customer synchronously when tenant scope changes", () => {
    searchHook.mockReturnValue({
      isLoading: false,
      isError: false,
      data: {
        match_count: 1,
        limited: false,
        items: [{ source_customer_id: "hcp-customer-1", display_name: "First tenant", primary_location: "One Main" }],
      },
    });
    const view = render(<HistoricalCustomerSearch query="First" />);
    fireEvent.click(screen.getByRole("button", { name: /First tenant/ }));
    expect(historyHook).toHaveBeenLastCalledWith("hcp-customer-1");

    authState.activeCompany.id = "company-2";
    authState.activeCompany.default_branch_id = "branch-2";
    view.rerender(<HistoricalCustomerSearch query="First" />);

    expect(historyHook).toHaveBeenLastCalledWith(null);
  });

  it("withholds a stale detail response that belongs to another source ID", () => {
    searchHook.mockReturnValue({
      data: { match_count: 1, limited: false, items: [{ source_customer_id: "target", display_name: "Target" }] },
    });
    historyHook.mockReturnValue({ data: { source_customer_id: "other" } });
    render(<HistoricalCustomerSearch query="Target" />);
    fireEvent.click(screen.getByRole("button", { name: /Target/ }));
    expect(screen.getByText(/does not match the selected customer/)).toBeVisible();
  });

  it("searches independently and explains older history in operator language", () => {
    searchHook.mockImplementation((query: string) => ({
      isLoading: false,
      isError: false,
      data: query ? {
        source_manifest_sha256: "a".repeat(64),
        match_count: 1,
        limited: false,
        items: [{
          source_customer_id: "hcp-customer-1",
          display_name: "Richard Example",
          primary_location: "123 Main St, Clearwater, FL 33755",
        }],
      } : undefined,
    }));
    render(<HistoricalCustomerSearch />);

    fireEvent.change(screen.getByLabelText("Search historical customers"), { target: { value: "Richard" } });
    fireEvent.click(screen.getByRole("button", { name: "Search history" }));

    expect(searchHook).toHaveBeenLastCalledWith("Richard", 0);
    expect(screen.getByText("Richard Example")).toBeVisible();
    expect(screen.getByText("OLDER HISTORY")).toBeVisible();
    expect(screen.getByText(/Older history is view-only/i)).toBeVisible();
  });

  it("opens a source-backed journey without mutation controls", () => {
    searchHook.mockReturnValue({
      isLoading: false,
      isError: false,
      data: {
        source_manifest_sha256: "a".repeat(64),
        match_count: 1,
        limited: false,
        items: [{
          source_customer_id: "hcp-customer-1",
          display_name: "Richard Example",
          primary_location: "123 Main St",
        }],
      },
    });
    historyHook.mockImplementation((sourceId: string | null) => ({
      isLoading: false,
      isError: false,
      data: sourceId ? {
        source_customer_id: sourceId,
        earlier_estimate_versions: [
          { source_id: "estimate-2", source_customer_id: sourceId, source_cutoff: "2025-01-01T00:00:00Z", disposition: "EARLIER_CHANGED_VERSION",
            estimate: { source_id: "estimate-2", source_customer_id: sourceId, number: "PRIOR", options: [{ source_id: "opt", name: "Prior scope", status: "submitted", approval_status: "pending", amount_cents: 300 }] } },
          { source_id: "previous", source_customer_id: sourceId, disposition: "HELD_PARENT_CHANGED" },
        ],
        earlier_invoice_versions: [
          { source_id: "invoice-1", source_job_id: "job-1", source_customer_id: sourceId, source_cutoff: "2025-01-01T00:00:00Z", disposition: "EARLIER_CHANGED_VERSION",
            invoice: { source_id: "invoice-1", source_job_id: "job-1", number: "I-OLD", amount_cents: 7500, balance_cents: 1000, payments: [], refunds: [] } },
          { source_id: "invoice-old", source_job_id: "job-other", source_customer_id: sourceId, disposition: "HELD_PARENT_CHANGED" },
        ],
        held_appointment_attempts: [
          { source_job_id: "job-earlier", source_customer_id: sourceId, source_cutoff: "2026-01-01T00:00:00Z", http_status: 400, retry_response_sha256: "b".repeat(64) },
        ],
        historical_contact: { display_name: "Richard Example", work_number: "727-555-0101", customer_number: "82716" },
        customer_note: { content: "Customer-level access instructions", source_customer_id: sourceId, source_manifest_sha256: "a".repeat(64), source_cutoff: "2026-08-31T23:59:59Z", authority: "HCP_SOURCE_BACKED_CUSTOMER_NOTE" },
        source_manifest_sha256: "a".repeat(64),
        counts: { locations: 1, jobs: 4, appointments: 3, estimates: 2, invoices: 2, payments: 1, refunds: 0 },
        locations: [{ source_id: "location-1", address: "123 Main St", address_line_2: "Suite 100", city: "Clearwater", state: "FL", postal_code: "33755" }],
        jobs: [
          { source_id: "job-1", source_customer_id: "hcp-customer-1", source_location_id: null, source_location: { source_id: null, address: "456 Oak St", address_line_2: "Unit B", city: "Clearwater", state: "FL", postal_code: "33755", authority: "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY" }, number: "J-100", status: "completed", scheduled_start: "2026-01-01T12:00:00Z", deleted_at: "2026-01-03T15:00:00Z", canceled_at: "2026-01-02T14:00:00Z", notes: [{ source_id: "note-1", content: "Payment recorded by office" }], work_timestamps: { on_my_way_at: "2026-01-01T11:30:00Z", started_at: "2026-01-01T12:10:00Z", completed_at: "2026-01-01T13:20:00Z" }, appointment_retrieval: { source_job_id: "job-1", disposition: "RETRIEVAL_FAILED", http_status: 400, request_timestamp: null, response_sha256: "b".repeat(64), authority: "HCP_SOURCE_BACKED_APPOINTMENT_RETRIEVAL_EVIDENCE" }, assigned_employee_source_ids: [], original_estimate_id: "option-1", original_estimate_ids: ["option-1"] },
          { source_id: "foreign", source_customer_id: "other", number: "FOREIGN", description: "Private job" },
          { source_id: "job-2", attachments: [
            ...Array.from({ length: 8 }, (_, index) => ({
              source_id: `photo-${index}`, file_name: `yard-${index}.jpg`, status: "HELD", body_available: false,
            })),
            { source_id: "doc", file_name: "Warranty.pdf", status: "HELD", body_available: false }], source_customer_id: "hcp-customer-1", source_location_id: null, source_location: null, number: "J-200", status: "completed", notes: [{ source_id: "note-2", content: "Inspect each fixture" }], work_timestamps: {}, assigned_employee_source_ids: [], original_estimate_id: null, original_estimate_ids: [] },
          { source_id: "job-3", source_customer_id: "hcp-customer-1", source_location_id: null, source_location: null, number: "J-300", status: "completed", notes: [{ source_id: "note-3", content: "Payment attempt failed" }], work_timestamps: {}, assigned_employee_source_ids: [], original_estimate_id: null, original_estimate_ids: [] },
        ],
        appointments: [
          { source_id: "appointment-1", source_job_id: "job-1", scheduled_start: "2026-01-01T10:00:00Z", scheduled_end: "2026-01-01T11:00:00Z", assigned_employee_source_ids: [] },
          { source_id: "appointment-2", source_job_id: "job-1", scheduled_start: "2026-01-01T16:00:00Z", scheduled_end: "2026-01-01T19:00:00Z", assigned_employee_source_ids: [] },
          { source_id: "appointment-3", source_job_id: "job-1", scheduled_start: "2026-01-02T10:00:00Z", assigned_employee_source_ids: [] },
        ],
        earlier_appointment_versions: [
          { source_id: "appointment-1", source_job_id: "job-1", source_customer_id: "hcp-customer-1", scheduled_start: "2025-12-01T10:00:00Z", scheduled_end: "2025-12-01T11:00:00Z", service_start: "2025-11-30T23:00:00-11:00", service_end: "2025-12-01T00:00:00-11:00", assigned_employee_source_ids: [], version_disposition: "EARLIER_CHANGED_VERSION", source_cutoff: "2026-08-31T23:59:59Z", source_manifest_sha256: "b".repeat(64), original_source_manifest_sha256: "c".repeat(64), source_response_sha256: "d".repeat(64), active_source_manifest_sha256: "a".repeat(64), authority: "HCP_SOURCE_BACKED_EARLIER_APPOINTMENT_VERSION_NOT_CURRENT" },
          { source_id: "appointment-prior", source_job_id: "job-not-current", source_customer_id: "hcp-customer-1", scheduled_start: "2025-11-01T10:00:00Z", scheduled_end: "2025-11-01T11:00:00Z", assigned_employee_source_ids: [], version_disposition: "EARLIER_PRIOR_ONLY", source_cutoff: "2026-08-31T23:59:59Z", source_manifest_sha256: "b".repeat(64), original_source_manifest_sha256: "c".repeat(64), source_response_sha256: "e".repeat(64), active_source_manifest_sha256: "a".repeat(64), authority: "HCP_SOURCE_BACKED_EARLIER_APPOINTMENT_VERSION_NOT_CURRENT" },
          { source_id: "visit-standalone", source_job_id: "job-2", source_customer_id: "hcp-customer-1", scheduled_start: "2025-11-01T10:00:00Z", scheduled_end: "2025-11-01T11:00:00Z", assigned_employee_source_ids: [], version_disposition: "EARLIER_PRIOR_ONLY", source_cutoff: "2026-08-31T23:59:59Z", source_manifest_sha256: "b".repeat(64), original_source_manifest_sha256: "c".repeat(64), source_response_sha256: "f".repeat(64), active_source_manifest_sha256: "a".repeat(64), authority: "HCP_SOURCE_BACKED_EARLIER_APPOINTMENT_VERSION_NOT_CURRENT" },
        ],
        held_earlier_appointment_versions: [
          { source_id: "appointment-held", source_job_id: "job-old", source_customer_id: "hcp-customer-1", current_source_customer_id: "other-customer", current_source_job_id: "job-other", disposition: "HELD_CUSTOMER_PARENT_CHANGED", source_cutoff: "2026-08-31T23:59:59Z", source_manifest_sha256: "b".repeat(64), original_source_manifest_sha256: "c".repeat(64), source_response_sha256: "f".repeat(64), active_source_manifest_sha256: "a".repeat(64), authority: "HCP_SOURCE_BACKED_EARLIER_APPOINTMENT_VERSION_NOT_CURRENT" },
        ],
        earlier_job_versions: [
          { source_id: "job-1", source_customer_id: "hcp-customer-1", number: "OLD-77", source_location: { source_id: "old-site", address: "81 Bay St" }, description: "Earlier leak description", notes: [{ source_id: "earlier-note-1", content: "Earlier source Job note" }], work_timestamps: { on_my_way_at: "2025-12-01T09:30:00Z", started_at: "2025-12-01T10:15:00Z", completed_at: "2025-12-01T11:30:00Z" }, status: "completed", schedule: { scheduled_start: "2025-12-01T10:00:00Z", scheduled_end: "2025-12-01T12:00:00Z" }, assigned_employee_source_ids: ["employee-earlier"], deleted_at: null, canceled_at: "2025-12-02T12:00:00Z", version_disposition: "EARLIER_CHANGED_VERSION", source_cutoff: "2026-08-31T23:59:59Z", source_manifest_sha256: "1".repeat(64), original_source_manifest_sha256: "c".repeat(64), source_body_sha256: "3".repeat(64), active_source_manifest_sha256: "a".repeat(64), authority: "HCP_SOURCE_BACKED_EARLIER_JOB_VERSION_NOT_CURRENT" },
          { source_id: "job-prior-only", source_customer_id: "hcp-customer-1", description: "Prior-only source Job", notes: [], work_timestamps: {}, status: "complete", schedule: {}, assigned_employee_source_ids: [], deleted_at: null, canceled_at: null, version_disposition: "EARLIER_PRIOR_ONLY", source_cutoff: "2026-08-31T23:59:59Z", source_manifest_sha256: "1".repeat(64), original_source_manifest_sha256: "2".repeat(64), source_body_sha256: "4".repeat(64), active_source_manifest_sha256: "a".repeat(64), authority: "HCP_SOURCE_BACKED_EARLIER_JOB_VERSION_NOT_CURRENT" },
        ],
        held_earlier_job_versions: [
          { source_id: "job-held-private", source_customer_id: "hcp-customer-1", current_source_customer_id: "other-customer-private", disposition: "HELD_CUSTOMER_PARENT_CHANGED", source_cutoff: "2026-08-31T23:59:59Z", source_manifest_sha256: "1".repeat(64), original_source_manifest_sha256: "2".repeat(64), source_body_sha256: "5".repeat(64), active_source_manifest_sha256: "a".repeat(64), authority: "HCP_SOURCE_BACKED_EARLIER_JOB_VERSION_NOT_CURRENT" },
        ],
        estimates: [
          { source_id: "estimate-1", source_customer_id: "hcp-customer-1", source_location_id: null, source_location: { source_id: null, address: "456 Oak St", address_line_2: "Unit B", city: "Clearwater", state: "FL", postal_code: "33755", authority: "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY" }, number: "E-100", status: "approved", options: [{ source_id: "option-1", name: "Repair", amount_cents: 12500, notes: [{ source_id: "same-note", content: "Repair option note", authority: "HCP_SOURCE_BACKED_ESTIMATE_OPTION_NOTE" }] }, { source_id: "option-2", name: "Replace", amount_cents: 22500, notes: [{ source_id: "same-note", content: "Replacement option note", authority: "HCP_SOURCE_BACKED_ESTIMATE_OPTION_NOTE" }] }] },
          { source_id: "estimate-2", source_customer_id: "hcp-customer-1", number: "E-200", status: "draft", options: [] },
          { source_id: "estimate-foreign", source_customer_id: "other-customer", number: "PRIVATE", status: "draft", options: [{ source_id: "foreign-option", name: "Do not expose", amount_cents: 99999 }] },
        ],
        invoices: [
          { source_id: "invoice-1", source_job_id: "job-1", number: "I-100", status: "canceled", amount_cents: 0, balance_cents: 0, line_items: [{ source_id: "line-1", source_evidence_identity: "line-evidence-1", source_invoice_id: "invoice-1", source_job_id: "job-1", description: "Leak repair", source_amount_cents: 12500, invoiced_amount_cents: 10000, source_total_cents: 11000 }, { source_id: "line-zero", source_evidence_identity: "line-evidence-zero", source_invoice_id: "invoice-1", source_job_id: "job-1", description: "Zero billed", source_amount_cents: 2500, invoiced_amount_cents: 0, source_total_cents: 0 }, { source_id: null, source_evidence_identity: "line-evidence-null", source_invoice_id: "invoice-1", source_job_id: "job-1", description: "Unavailable values", source_amount_cents: null, invoiced_amount_cents: null, source_total_cents: null }], payments: [{ source_id: "payment-1", status: "succeeded", amount_cents: 12500, payment_method: "imported_from_quickbooks", overlap_disposition: "HOLD_FROM_AGGREGATION_PENDING_QBO_RECONCILIATION", source_note: { content: "Provider deposit note", authority: "HCP_SOURCE_BACKED_PAYMENT_NOTE_NOT_TRANSACTION_AUTHORITY" } }], refunds: [] },
          { source_id: "invoice-2", source_job_id: "job-1", number: "I-101", status: "cancelled", amount_cents: 12500, balance_cents: 10000, payments: [], refunds: [] },
          { source_id: "invoice-3", source_job_id: "job-2", number: "I-200", status: "open", amount_cents: 5000, balance_cents: 5000, payments: [], refunds: [] },
          { source_id: "invoice-4", source_job_id: "job-3", number: "I-300", status: "open", amount_cents: 5000, balance_cents: 5000, payments: [{ source_id: "payment-failed", status: "failed", amount_cents: 5000, payment_method: "card", overlap_disposition: "HCP_ONLY_SOURCE_EVIDENCE" }], refunds: [] },
          { source_id: "invoice-5", source_job_id: "job-3", number: "I-301", status: "paid", amount_cents: 5000, balance_cents: 0, payments: [{ source_id: "payment-failed-only", status: "failed", amount_cents: 5000, payment_method: "card", overlap_disposition: "HCP_ONLY_SOURCE_EVIDENCE" }], refunds: [] },
          { source_id: "invoice-6", source_job_id: "job-3", number: "I-302", status: "paid", amount_cents: 5000, balance_cents: 0, payments: [{ source_id: "payment-refunded", status: "succeeded", amount_cents: 5000, payment_method: "card", overlap_disposition: "HCP_ONLY_SOURCE_EVIDENCE" }], refunds: [{ source_id: "refund-1", source_payment_id: "payment-refunded", tip_cents: 0, surcharge_cents: 12, source_evidence_identity: "refund-1", status: "succeeded", amount_cents: 5000, payment_method: "card", identity_disposition: "EXACT_PROVIDER_REFUND_ID", aggregation_safe: false, authority: "HCP_SOURCE_BACKED_REFUND_EVIDENCE_NOT_ACCOUNTING_POSTING" }] },
          { source_id: "invoice-7", source_job_id: "job-3", number: "I-307", status: "paid", amount_cents: 5000, balance_cents: 0, payments: [{ source_id: "payment-7", status: "succeeded", amount_cents: 5000, payment_method: "card", overlap_disposition: "HCP_ONLY_SOURCE_EVIDENCE" }], refunds: [{ source_id: null, source_evidence_identity: "refund-7", status: "succeeded", amount_cents: 5000, payment_method: "card", identity_disposition: "SOURCE_BACKED_UNLINKED_REFUND", aggregation_safe: false, authority: "HCP_SOURCE_BACKED_REFUND_EVIDENCE_NOT_ACCOUNTING_POSTING" }] },
          { source_id: "invoice-8", source_job_id: "job-3", number: "I-308", status: "paid", amount_cents: 5000, balance_cents: 0, payments: [{ source_id: "payment-8", status: "succeeded", amount_cents: 5000, payment_method: "card", overlap_disposition: "HOLD_FROM_AGGREGATION_PENDING_QBO_RECONCILIATION" }], refunds: [{ source_id: "refund-8", source_evidence_identity: "refund-8", status: "succeeded", amount_cents: 5000, payment_method: "card", identity_disposition: "EXACT_PROVIDER_REFUND_ID", aggregation_safe: false, authority: "HCP_SOURCE_BACKED_REFUND_EVIDENCE_NOT_ACCOUNTING_POSTING" }] },
          { source_id: "invoice-9", source_job_id: "job-3", number: "I-309", status: "paid", amount_cents: 5000, balance_cents: 0, payments: [{ source_id: "payment-9", status: "succeeded", amount_cents: 5000, payment_method: "card", overlap_disposition: "HCP_ONLY_SOURCE_EVIDENCE" }], refunds: [{ source_id: "refund-9", source_evidence_identity: "refund-9", status: "succeeded", amount_cents: 5001, payment_method: "card", identity_disposition: "EXACT_PROVIDER_REFUND_ID", aggregation_safe: false, authority: "HCP_SOURCE_BACKED_REFUND_EVIDENCE_NOT_ACCOUNTING_POSTING" }] },
        ],
      } : undefined,
    }));
    render(<HistoricalCustomerSearch />);
    fireEvent.click(screen.getByRole("button", { name: /Richard Example/ }));

    const journey = screen.getByRole("region", { name: "Historical customer journey" });
    expect(within(journey).getByText("SOURCE BACKED")).toBeVisible();
    expect(within(journey).getByRole("heading", { name: "Customer note" })).toBeVisible();
    const gaps = within(journey).getByRole("region", { name: "Earlier appointment lookup gaps" });
    expect(gaps).toHaveTextContent("Job job-earlier");
    expect(gaps).toHaveTextContent("Retry returned HTTP 400");
    expect(gaps).toHaveTextContent("An appointment may still have existed");
    expect(within(journey).getByText("727-555-0101")).toBeVisible();
    expect(within(journey).getByText("82716")).toBeVisible();
    expect(within(journey).getByText("Customer-level access instructions")).toBeVisible();
    expect(within(journey).getByText(/Source-backed Customer note/)).toBeVisible();
    expect(within(journey).getByText(/Original source Customer ID:/)).toBeVisible();
    expect(within(journey).getByText(/Source manifest:/)).toBeVisible();
    expect(within(journey).getByText(/Source cutoff: 2026-08-31T23:59:59Z/)).toBeVisible();
    expect(within(journey).getByText(/Available source-backed history/)).toBeVisible();
    expect(within(journey).queryByText(/Complete source-backed history/)).not.toBeInTheDocument();
    expect(within(journey).getByText("123 Main St")).toBeVisible();
    expect(within(journey).getByText("Suite 100")).toBeVisible();
    expect(within(journey).getAllByText(/456 Oak St, Unit B/).length).toBeGreaterThan(0);
    expect(within(journey).getByText("4")).toBeVisible();
    expect(within(journey).getByText("Job J-100")).toBeVisible();
    expect(within(journey).getAllByText(/Original source ID: appointment-1/)).toHaveLength(2);
    expect(within(journey).getByText("Changed earlier version")).toBeVisible();
    expect(within(journey).getAllByText("Earlier prior-only appointment")).toHaveLength(2);
    expect(within(journey).getByRole("heading", { name: "Earlier appointment history with no current Job record" })).toBeVisible();
    expect(within(journey).getByRole("heading", { name: "Held earlier appointment relationships" })).toBeVisible();
    expect(within(journey).getByText(/Schedule and unrelated current identities are withheld/)).toBeVisible();
    expect(within(journey).queryByText("appointment-held")).not.toBeInTheDocument();
    expect(within(journey).getByText("Changed earlier Job version")).toBeVisible();
    expect(within(journey).getByText("Earlier leak description")).toBeVisible();
    expect(within(journey).getByText("Earlier source Job note")).toBeVisible();
    expect(within(journey).getByText("employee-earlier")).toBeVisible();
    expect(within(journey).getByRole("heading", { name: "Earlier Job history with no current Job record" })).toBeVisible();
    expect(within(journey).getByText("Prior-only source Job")).toBeVisible();
    expect(within(journey).getByRole("heading", { name: "Held earlier Job relationships" })).toBeVisible();
    expect(within(journey).getByText(/Narrative, activity, assignment, and identity details are withheld/)).toBeVisible();
    expect(within(journey).queryByText("job-held-private")).not.toBeInTheDocument();
    expect(within(journey).queryByText("other-customer-private")).not.toBeInTheDocument();
    expect(within(journey).getAllByText("3")[0]).toBeVisible();
    expect(within(journey).getByText(/Jan 1, 2026, 10:00 AM UTC/)).toBeVisible();
    expect(within(journey).getByText(/Jan 1, 2026, 4:00 PM UTC/)).toBeVisible();
    expect(within(journey).getByText(/Jan 2, 2026, 10:00 AM UTC/)).toBeVisible();
    expect(within(journey).getByText(/Estimate E-100/)).toBeVisible();
    const prior = within(screen.getByRole("region", { name: "Earlier estimate versions" }));
    expect(prior.getByText("Option status submitted")).toBeVisible();
    expect(prior.getByText("Approval pending")).toBeVisible();
    expect(prior.getByText(/held for customer verification/)).toBeVisible();
    const archived = within(screen.getByRole("region", { name: "Earlier invoice versions" }));
    expect(archived.getByText("Invoice I-OLD")).toBeVisible();
    expect(archived.getByText(/Earlier invoice held/)).toBeVisible();
    expect(archived.queryByText(/Collectible balance/)).toBeNull();
    expect(within(journey).getByText(/Estimate E-200/)).toBeVisible();
    expect(within(journey).getByText(/1 estimate record\(s\) have missing or conflicting/)).toBeVisible();
    expect(within(journey).queryByText("PRIVATE")).not.toBeInTheDocument();
    expect(within(journey).queryByText("Do not expose")).not.toBeInTheDocument();
    expect(within(journey).getByText("Source item amount: $125.00")).toBeVisible();
    expect(within(journey).getByText("Invoiced amount: $100.00")).toBeVisible();
    expect(within(journey).getByText("Source item total: $110.00")).toBeVisible();
    expect(within(journey).getByText("Invoiced amount: $0.00")).toBeVisible();
    expect(within(journey).getByText("Source item total: $0.00")).toBeVisible();
    expect(within(journey).getAllByText(/Amount unavailable in source evidence/)).toHaveLength(3);
    expect(within(journey).getByText(/Source item ID: line-1 · Invoice invoice-1 · Job job-1/)).toBeVisible();
    expect(within(journey).getAllByText(/Held relationship: source Location unavailable/).length).toBeGreaterThan(0);
    expect(within(journey).getByText("Invoice I-100")).toBeVisible();
    expect(within(journey).getByText("Invoice I-101")).toBeVisible();
    expect(within(journey).getAllByText(/Source status: Canceled/).length).toBeGreaterThan(0);
    expect(within(journey).getAllByText("Historical source due: $0.00").length).toBeGreaterThan(0);
    expect(within(journey).getByText("Historical source due: $100.00")).toBeVisible();
    expect(within(journey).getAllByText(/Collectible balance: Not collectible — canceled/)).toHaveLength(2);
    expect(within(journey).queryByText("Paid")).not.toBeInTheDocument();
    expect(within(journey).getByText(/Payment payment-1/)).toBeVisible();
    expect(within(journey).getByText(/Appointment retrieval failed with HTTP 400/)).toBeVisible();
    expect(within(journey).getByText(/Request timestamp unavailable/)).toBeVisible();
    expect(within(journey).getAllByText(/Payment payment-failed/).length).toBeGreaterThan(0);
    expect(within(journey).getAllByText(/Source status: paid; no successful payment transaction in source evidence/).length).toBeGreaterThan(0);
    expect(within(journey).getByText("Original payment payment-refunded")).toBeVisible();
    expect(within(journey).getByText("Refund tip $0.00")).toBeVisible();
    expect(within(journey).getByText("Refund surcharge $0.12")).toBeVisible();
    for (const number of ["I-307", "I-308", "I-309"]) {
      const summary = within(journey).getByText("Invoice " + number).closest("p");
      expect(summary).toHaveTextContent("Payment and refund totals require reconciliation");
      expect(summary).not.toHaveTextContent("fully refunded");
    }
    expect(within(journey).getAllByText(/Source status: paid; successful payment evidence is fully refunded/).length).toBeGreaterThan(0);
    expect(within(journey).getByText("Inspect each fixture")).toBeVisible();
    expect(within(journey).queryByText(/source evidence contains no payment record/i)).not.toBeInTheDocument();
    expect(within(journey).getAllByText("On my way").length).toBeGreaterThanOrEqual(2);
    expect(within(journey).getAllByText("Work started").length).toBeGreaterThanOrEqual(2);
    expect(within(journey).getAllByText("Work completed").length).toBeGreaterThanOrEqual(2);
    expect(within(journey).getAllByText(/HCP source timestamp/).length).toBeGreaterThanOrEqual(3);
    expect(within(journey).getAllByText("Job canceled").length).toBeGreaterThanOrEqual(2);
    expect(within(journey).getByText("Job deleted")).toBeVisible();
    expect(within(journey).getByText(/Lifecycle timestamps do not establish why appointment evidence/)).toBeVisible();
    expect(within(journey).getByText(/Repair option note/)).toBeVisible();
    expect(within(journey).getByText(/Replacement option note/)).toBeVisible();
    expect(within(journey).getByText(/Provider deposit note/)).toBeVisible();
    expect(within(journey).getByText(/This note is not transaction authority/)).toBeVisible();
    expect(within(journey).getAllByText("No work activity timestamps are present in source evidence.")).toHaveLength(2);
    expect(screen.queryByRole("button", { name: /edit|admit|import|create/i })).not.toBeInTheDocument();
    expect(within(journey).queryByText("Private job")).toBeNull();
    const files = within(journey).getByLabelText("Filter files for job J-200");
    expect(within(journey).queryByText(/Warranty.pdf · HELD/)).toBeNull();
    fireEvent.click(within(journey).getByText("More job files"));
    expect(within(journey).getByText(/Warranty.pdf · HELD/)).toBeVisible();
    fireEvent.change(files, { target: { value: "photo-6" } });
    expect(within(journey).getByText(/yard-6.jpg · HELD/)).toBeVisible();
    expect(within(journey).queryByText(/Warranty.pdf · HELD/)).toBeNull();
    fireEvent.click(within(journey).getByText("Clear job file search"));
    expect(within(journey).getByText("1–8 of 9 files")).toBeVisible();
    fireEvent.change(files, { target: { value: "yard" } });
    const filter = within(journey).getByLabelText("Filter historical jobs");
    fireEvent.change(filter, { target: { value: "fixture WARRANTY.pdf" } });
    expect(files).toHaveValue("");
    expect(within(journey).getByText("1 of 3 historical jobs")).toBeVisible();
    expect(within(journey).getByText("Job J-200")).toBeVisible();
    expect(within(journey).queryByText("Job J-100")).toBeNull();
    expect(within(journey).getByText(/Warranty.pdf · HELD/)).toBeVisible();
    fireEvent.change(filter, { target: { value: "Oak 2026-01-01" } });
    expect(within(journey).getByText("Job J-100")).toBeVisible();
    expect(within(journey).queryByText("Job J-200")).toBeNull();
    fireEvent.click(within(journey).getByText("Clear job filter"));
    expect(within(journey).getByText("Job J-200")).toBeVisible();
    fireEvent.change(filter, { target: { value: "appointment-1 2026-01-02" } });
    expect(within(journey).queryByText("Job J-100")).toBeNull();
    fireEvent.change(filter, { target: { value: "appointment-3 2026-01-01" } });
    expect(within(journey).queryByText("Job J-100")).toBeNull();
    fireEvent.change(filter, { target: { value: "visit-standalone 2025-11-01" } });
    const appointments = within(journey).getByRole("region", { name: "Earlier appointment matches" });
    fireEvent.click(within(appointments).getByText("Show current job J-200"));
    expect(within(journey).getByText("Job J-200").closest("article")).toHaveFocus();
    fireEvent.change(filter, { target: { value: "appointment-3 2026-01-02" } });
    expect(within(journey).getByText("Job J-100")).toBeVisible();
    fireEvent.change(filter, { target: { value: "appointment-1 OLD-77 2025-11-30" } });
    expect(within(journey).getByText("Changed earlier version")).toBeVisible();
    expect(within(journey).getByText(/2025-11-30 23:00:00 UTC-11:00/)).toBeVisible();
    expect(within(journey).queryByText("Job J-100")).toBeNull();
    expect(within(journey).queryByText("Earlier prior-only appointment")).toBeNull();
    fireEvent.change(filter, { target: { value: "appointment-1 J-100 2025-11-30" } });
    expect(within(journey).queryByText("Changed earlier version")).toBeNull();
    fireEvent.change(filter, { target: { value: "" } });
    const site = within(journey).getByLabelText("Historical service location");
    fireEvent.change(site, { target: { value: "id:old-site" } });
    expect(within(journey).getByText("Earlier leak description")).toBeVisible();
    expect(within(journey).getByText("81 Bay St")).toBeVisible();
    expect(within(journey).queryByText("Job J-100")).toBeNull();
    fireEvent.click(within(journey).getByText("Show current job J-100"));
    expect(within(journey).getByText("Job J-100").closest("article")).toHaveFocus();
    expect(site).toHaveValue("");
    fireEvent.change(site, { target: { value: "missing" } });
    expect(within(journey).queryByText("Earlier leak description")).toBeNull();
    fireEvent.change(site, { target: { value: "" } });
    fireEvent.change(filter, { target: { value: "OLD-77 Oak" } });
    expect(within(journey).queryByText("Earlier leak description")).toBeNull();
    fireEvent.change(filter, { target: { value: "OLD-77 Bay" } });
    expect(within(journey).getByText("Earlier leak description")).toBeVisible();
    expect(within(journey).queryByText("Job J-100")).toBeNull();
  });

  it("labels separately sealed earlier metadata without making it current", () => {
    const earlier = {
      display_name: "Earlier Family Name",
      addresses: [{ street: "Old billing street" }, { street: "44 Earlier Way", street_line_2: "Unit 7", city: "Clearwater", state: "FL", zip: "33755" }],
      source_manifest_sha256: "a".repeat(64),
      acquisition_cutoff: "2026-08-31T23:59:59Z",
      authority: "HCP_SOURCE_BACKED_EARLIER_CUSTOMER_SNAPSHOT",
    };
    searchHook.mockReturnValue({
      isLoading: false,
      isError: false,
      data: {
        source_manifest_sha256: "b".repeat(64),
        match_count: 1,
        limited: false,
        items: [{
          source_customer_id: "customer-other",
          display_name: "Name unavailable",
          primary_location: null,
          customer_evidence_disposition: "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE",
          earlier_customer_snapshot: earlier,
        }],
      },
    });
    historyHook.mockImplementation((sourceId: string | null) => ({
      isLoading: false,
      isError: false,
      data: sourceId ? {
        source_customer_id: sourceId,
        source_manifest_sha256: "b".repeat(64),
        customer_evidence_disposition: "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE",
        customer_reference_domains: ["estimate"],
        earlier_history_substituted: false,
        earlier_customer_snapshot: earlier,
        earlier_contact: { display_name: "Earlier Family Name", home_number: "727-555-0199" },
        counts: { locations: 0, jobs: 0, appointments: 0, estimates: 1, invoices: 0, payments: 0, refunds: 0 },
        locations: [], jobs: [], appointments: [], estimates: [], invoices: [],
      } : undefined,
    }));

    render(<HistoricalCustomerSearch query="Earlier Way" />);
    expect(screen.getByText(/Earlier Family Name.*44 Earlier Way/)).toBeVisible();
    expect(screen.getByText(/source-backed earlier snapshot.*Earlier Family Name/i)).toBeVisible();
    expect(screen.getByText(/Not current Customer truth/)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: /Name unavailable/ }));
    const journey = screen.getByRole("region", { name: "Historical customer journey" });
    expect(within(journey).getByText(/source-backed earlier snapshot.*Earlier Family Name/i)).toBeVisible();
    const addresses = within(journey).getByRole("region", { name: "Earlier customer addresses" });
    expect(within(addresses).getByText("Old billing street")).toBeVisible();
    expect(within(addresses).getByText("44 Earlier Way, Unit 7, Clearwater, FL, 33755")).toBeVisible();
    const priorContact = within(journey).getByRole("region", { name: "Earlier contact details" });
    expect(within(priorContact).getByText("727-555-0199")).toBeVisible();
    expect(within(journey).queryByRole("region", { name: "Historical customer contact" })).toBeNull();
    expect(within(journey).getByText(/not substituted as current truth/i)).toBeVisible();
  });

  it("keeps paging available when all results on a page already appear above", () => {
    searchHook.mockImplementation((_query: string, offset: number) => ({
      data: {
        match_count: 21, limited: offset === 0,
        items: offset === 0
          ? [{ source_customer_id: "old", native_customer_id: "native", display_name: "Listed" }]
          : [{ source_customer_id: "next", display_name: "Next customer" }],
      },
    }));
    render(<HistoricalCustomerSearch nativeItems={[{ id: "native" } as import("../../types/customers").CustomerSummary]} />);
    expect(screen.queryByText("Listed")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "More customers" }));
    expect(screen.getByText("Next customer")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Previous" }));
    expect(searchHook).toHaveBeenLastCalledWith("", 0);
  });

  it("distinguishes shared names and closes a selected result", () => {
    searchHook.mockReturnValue({ data: {
      held_customer_count: 1, match_count: 2, source_manifest_sha256: "original",
      items: [
        { source_customer_id: "first", display_name: "Alex Lee", customer_number: "11" },
        { source_customer_id: "second", display_name: "Alex Lee", customer_number: "12",
          matching_locations: [{ kind: "job", label: "7 Side Street" }] },
      ],
    } });
    const view = render(<HistoricalCustomerSearch query="Side" locationQuery="7 Side" />);
    expect(screen.getByRole("status")).toHaveTextContent(/withheld for reconciliation · 1/);
    const row = screen.getByRole("button", { name: /Customer #12 · HCP ID second.*Historical job address · 7 Side Street/ });
    fireEvent.click(row);
    expect(historyHook).toHaveBeenLastCalledWith("second");
    view.rerender(<HistoricalCustomerSearch query="Side" locationQuery="Street" />);
    expect(historyHook).toHaveBeenLastCalledWith(null);
    const replacement = screen.getByRole("button", { name: /HCP ID second/ });
    fireEvent.click(replacement);
    expect(historyHook).toHaveBeenLastCalledWith("second");
    fireEvent.click(replacement);
    expect(historyHook).toHaveBeenLastCalledWith(null);
  });

  it("rejects stale details and requires selection again after a directory replacement", () => {
    const refetch = vi.fn();
    const data = { source_manifest_sha256: "new", match_count: 1, items: [{ source_customer_id: "one", display_name: "Alex" }] };
    searchHook.mockReturnValue({ data, refetch });
    historyHook.mockReturnValue({ data: { source_customer_id: "one", source_manifest_sha256: "old" }, refetch });
    const view = render(<HistoricalCustomerSearch query="Alex" />);
    fireEvent.click(screen.getByRole("button", { name: /Alex/ }));
    fireEvent.click(screen.getByRole("button", { name: "Refresh history" }));
    expect(refetch).toHaveBeenCalledTimes(2);
    searchHook.mockReturnValue({ data: { ...data, source_manifest_sha256: "replacement" } });
    view.rerender(<HistoricalCustomerSearch query="Alex" />);
    expect(historyHook).toHaveBeenLastCalledWith(null);
    expect(screen.getByText(/directory changed/)).toBeVisible();
  });

  it("explains the one-character history search limit", () => {
    render(<HistoricalCustomerSearch query="A" />);
    expect(screen.getByRole("status")).toHaveTextContent(/at least two characters/);
  });

  it("distinguishes earlier and imported phone matches without hiding a linked result", () => {
    searchHook.mockReturnValue({ data: {
      source_manifest_sha256: "pin", match_count: 1, items: [{
        source_customer_id: "matched", native_customer_id: "native", display_name: "Alex",
        matching_channels: ["mobile_number", "work_number"], earlier_matching_channels: ["home_number", "private value"],
      }],
    } });
    render(<MemoryRouter><HistoricalCustomerSearch query="555-0199"
      nativeItems={[{ id: "native" } as import("../../types/customers").CustomerSummary]} /></MemoryRouter>);
    expect(screen.getAllByText("Imported match · Mobile phone, Work phone")[0]).toBeVisible();
    expect(screen.getAllByText("Earlier snapshot match · Home phone")[0]).toBeVisible();
    expect(screen.queryByText(/private value/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Open imported history for Alex/ }));
    expect(historyHook).toHaveBeenLastCalledWith("matched");
  });

  it("keeps imported tag matches when the native customer is already listed", () => {
    searchHook.mockReturnValue({ data: {
      source_manifest_sha256: "pin", match_count: 1, items: [{
        source_customer_id: "matched", native_customer_id: "native", display_name: "Alex",
        matching_tags: ["Priority"],
      }],
    } });
    render(<MemoryRouter><HistoricalCustomerSearch query="priority"
      nativeItems={[{ id: "native" } as import("../../types/customers").CustomerSummary]} /></MemoryRouter>);
    expect(screen.getAllByText("Matching customer tags · Priority")[0]).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: /Open imported history for Alex/ }));
    expect(historyHook).toHaveBeenLastCalledWith("matched");
  });

  it("opens the exact matched source separately from the native record and drops detail on access loss", () => {
    searchHook.mockReturnValue({ data: {
      source_manifest_sha256: "pin", match_count: 1, items: [{
        source_customer_id: "matched", native_customer_id: "native", display_name: "Alex",
        matching_locations: [{ kind: "job", label: "7 Side Street" }],
      }],
    } });
    const page = () => <MemoryRouter><HistoricalCustomerSearch query="Side"
      nativeItems={[{ id: "native" } as import("../../types/customers").CustomerSummary]} /></MemoryRouter>;
    const view = render(page());
    expect(screen.getByRole("link", { name: /Alex/ })).toHaveAttribute("href", "/customers/native");
    fireEvent.click(screen.getByRole("button", { name: /Open imported history for Alex/ }));
    expect(historyHook).toHaveBeenLastCalledWith("matched");
    hasPermission.mockImplementation(code => code !== "COMPANY_INVOICE_READ");
    view.rerender(page());
    expect(historyHook).toHaveBeenLastCalledWith(null);
    expect(screen.queryByRole("button", { name: /imported history for Alex/ })).toBeNull();
    expect(screen.getByRole("button", { name: /Open imported service history for Alex/ })).toBeVisible();
    hasPermission.mockImplementation(code => code === "COMPANY_CUSTOMER_READ");
    view.rerender(page());
    expect(screen.getByText(/limited to directory information/)).toBeVisible();
    expect(screen.getByRole("link", { name: /Alex/ })).toBeVisible();
  });
});
