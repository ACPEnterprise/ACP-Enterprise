import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as estimatesApi from "../api/estimates";
import * as priceBookApi from "../api/priceBook";
import { EstimatesRoute } from "./EstimatesRoute";

let permissions = new Set<string>();

vi.mock("../auth", () => ({
  useAuth: () => ({
    activeCompany: {
      default_branch_id: "11111111-1111-4111-8111-111111111111",
      branches: [{ id: "11111111-1111-4111-8111-111111111111", name: "Main", code: "MAIN" }],
    },
  }),
  useHasPermission: (code: string) => permissions.has(code),
}));

vi.mock("../hooks/useCustomers", () => ({
  useCustomerSearch: () => ({
    isLoading: false,
    isPending: false,
    isError: false,
    data: {
      items: [{ id: "customer-1", display_name: "Michael Customer" }],
      page: 1,
      page_size: 8,
      total_count: 1,
      total_pages: 1,
    },
  }),
  useCustomerDetail: (customerId: string | null) => ({
    isLoading: false,
    isPending: false,
    data: customerId
      ? {
          id: customerId,
          display_name: "Michael Customer",
          properties: [{ id: "location-1", address_line_1: "10 Main Street", city: "Clearwater", is_primary: true }],
        }
      : undefined,
  }),
}));

vi.mock("../api/estimates", () => ({
  listEstimates: vi.fn().mockResolvedValue({ total: 0, items: [] }),
  getEstimate: vi.fn().mockResolvedValue({
    id: "estimate-1",
    branch_id: "branch-1",
    customer_id: "customer-1",
    service_location_id: "location-1",
    estimate_number: "EST-000001",
    status: "draft",
    acceptance_status: "not_requested",
    version: 1,
    current_revision: {
      id: "revision-1",
      revision_number: 1,
      proposal_title: "Heating proposal",
      currency: "USD",
      subtotal_amount: "100.00",
      discount_type: "fixed",
      discount_value: "10.00",
      discount_amount: "10.00",
      taxable_basis: "90.00",
      tax_amount: "7.20",
      total_amount: "97.20",
      customer_message: null,
      terms: null,
      lines: [{
        id: "line-1",
        title: "Heating service",
        description: null,
        snapshot_id: "snapshot-1",
        snapshot_digest: "a".repeat(64),
        quantity: "1",
        unit_price: "100",
        line_total: "100",
        currency: "USD",
        option_group_id: null,
        option_id: null,
        discount_allocation: "10",
        discounted_basis: "90",
        tax_amount: "7.20",
        taxable: true,
      }],
    },
  }),
  createEstimate: vi.fn(),
  reviseEstimate: vi.fn(),
  transitionEstimate: vi.fn(),
  decideEstimate: vi.fn(),
  convertEstimateToJob: vi.fn(),
}));

vi.mock("../api/priceBook", () => ({
  getPriceBook: vi.fn().mockResolvedValue({
    categories: [{ id: "category-1", code: "DRAIN", name: "Drain Cleaning", status: "active" }],
    tax_classifications: [],
    option_groups: [],
    options: [],
    service_items: [{
      id: "service-1",
      code: "HEAT-1",
      name: "Heating service",
      customer_description: "Heating service",
      item_type: "service",
      pricing_method: "flat_rate",
      status: "active",
      unit_of_measure: "each",
      current_version_id: "version-1",
    }],
    versions: [{ id: "version-1", service_item_id: "service-1", status: "active", currency: "USD", unit_price: "149.00" }],
    total_service_items: 1,
    limit: 12,
    offset: 0,
    costs_visible: false,
  }),
  createCommercialSnapshot: vi.fn().mockResolvedValue({ id: "snapshot-1" }),
  createCustomEstimateSnapshot: vi.fn().mockResolvedValue({ id: "custom-snapshot-1" }),
  calculateEstimatePricing: vi.fn().mockResolvedValue({
    pricing_method: "calculate",
    material_selling_price: "0.00",
    labor_recovery: "0.00",
    recommended_selling_price: "0.00",
    estimated_direct_cost: "0.00",
    gross_profit_before_unentered_labor_burden: "0.00",
    contribution_toward_overhead: "0.00",
    net_profit: null,
    pricing_status: "CALCULATED",
    limitations: [],
  }),
  getCompanyTaxPolicy: vi.fn().mockResolvedValue({ current: null, history: [] }),
  createCompanyTaxPolicy: vi.fn(),
  updateCompanyTaxPolicy: vi.fn(),
  certifyCompanyTaxPolicy: vi.fn(),
  createCategory: vi.fn(),
  createTax: vi.fn(),
  createServiceItem: vi.fn(),
  updateServiceItem: vi.fn(),
  createPriceVersion: vi.fn(),
  activatePriceVersion: vi.fn(),
  createOptionGroup: vi.fn(),
  addOption: vi.fn(),
  createReviewBatch: vi.fn(),
  decideReviewBatch: vi.fn(),
  createAdjustmentProposal: vi.fn(),
  decideAdjustmentProposal: vi.fn(),
  materializeAdjustmentProposal: vi.fn(),
  importPriceBookSpreadsheet: vi.fn(),
}));

function renderRoute(path = "/estimates") {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={[path]}>
        <EstimatesRoute />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("EstimatesRoute", () => {
  beforeEach(() => {
    permissions = new Set();
    vi.mocked(estimatesApi.createEstimate).mockReset();
    vi.mocked(estimatesApi.listEstimates).mockClear();
    vi.mocked(estimatesApi.getEstimate).mockClear();
    vi.mocked(priceBookApi.getPriceBook).mockClear();
    vi.mocked(priceBookApi.createCommercialSnapshot).mockClear();
    vi.mocked(priceBookApi.createCustomEstimateSnapshot).mockClear();
  });

  it("keeps protected estimate detail closed without read permission", () => {
    renderRoute("/estimates?id=estimate-1");
    expect(screen.getByText("You are not authorized to view Estimates.")).toBeVisible();
    expect(estimatesApi.getEstimate).not.toHaveBeenCalled();
  });

  it("opens with the four ordinary estimate tasks and no legacy pipeline controls", () => {
    permissions = new Set(["COMPANY_CUSTOMER_READ", "COMPANY_PRICE_BOOK_READ"]);
    renderRoute();
    expect(screen.getByText("Search Customer")).toBeVisible();
    expect(screen.getByText("Search Price Book")).toBeVisible();
    expect(screen.getByText("ASK LIA")).toBeVisible();
    expect(screen.getByRole("button", { name: "Build Estimate" })).toBeVisible();
    expect(screen.getByText("Add New Customer")).toBeVisible();
    expect(screen.queryByText(/Estimate pipeline/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Open by identity/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Previous Customers/i)).not.toBeInTheDocument();
    expect(estimatesApi.listEstimates).not.toHaveBeenCalled();
  });

  it("opens the dedicated workspace with automatic branch and customer context", () => {
    permissions = new Set(["COMPANY_CUSTOMER_READ", "COMPANY_PRICE_BOOK_READ", "COMPANY_ESTIMATE_MANAGE"]);
    renderRoute("/estimates?workspace=1&customerId=customer-1");
    expect(screen.getByText("Build Estimate")).toBeVisible();
    expect(screen.getAllByText("Michael Customer")[0]).toBeVisible();
    expect(screen.getByLabelText("Find customer in estimate")).toBeVisible();
    expect(screen.getByLabelText("Search Price Book in estimate")).toBeVisible();
    expect(screen.queryByLabelText("Estimate branch")).not.toBeInTheDocument();
    expect(screen.getByText("ASK LIA")).toBeVisible();
  });

  it("searches the Price Book and stages an editable line", async () => {
    permissions = new Set(["COMPANY_CUSTOMER_READ", "COMPANY_PRICE_BOOK_READ", "COMPANY_ESTIMATE_MANAGE"]);
    renderRoute("/estimates?workspace=1&customerId=customer-1");
    fireEvent.change(screen.getByLabelText("Search Price Book in estimate"), { target: { value: "heat" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Search" })[1]);
    expect(await screen.findByRole("button", { name: /Heating service ·/ })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: /Heating service ·/ }));
    expect(screen.getByLabelText("Line 1 title")).toHaveValue("Heating service");
    fireEvent.change(screen.getByLabelText("Line 1 quantity"), { target: { value: "2" } });
    expect(screen.getByLabelText("Line 1 quantity")).toHaveValue(2);
    expect(screen.getByRole("button", { name: "Remove" })).toBeVisible();
  });

  it("saves a custom line through governed snapshot evidence", async () => {
    permissions = new Set(["COMPANY_CUSTOMER_READ", "COMPANY_PRICE_BOOK_READ", "COMPANY_ESTIMATE_READ", "COMPANY_ESTIMATE_MANAGE"]);
    vi.mocked(estimatesApi.createEstimate).mockResolvedValue({
      id: "estimate-custom",
      branch_id: "11111111-1111-4111-8111-111111111111",
      customer_id: "customer-1",
      estimate_number: "EST-000002",
      status: "draft",
      acceptance_status: "not_requested",
      version: 1,
      current_revision: {
        proposal_title: "Utility sink replacement",
        currency: "USD",
        subtotal_amount: "425.00",
        discount_amount: "0.00",
        tax_amount: "0.00",
        total_amount: "425.00",
        customer_message: null,
        terms: null,
        lines: [],
      },
    } as never);
    renderRoute("/estimates?workspace=1&customerId=customer-1");
    fireEvent.click(screen.getByRole("button", { name: "Add Line Item" }));
    fireEvent.change(screen.getByLabelText("Line 1 title"), { target: { value: "Utility sink replacement" } });
    fireEvent.change(screen.getByLabelText("Line 1 customer description"), { target: { value: "Supply and replace utility sink" } });
    fireEvent.change(screen.getByLabelText("Line 1 unit price"), { target: { value: "425.00" } });
    fireEvent.click(screen.getByRole("button", { name: "Save Draft" }));
    await waitFor(() => expect(priceBookApi.createCustomEstimateSnapshot).toHaveBeenCalled());
    await waitFor(() => expect(estimatesApi.createEstimate).toHaveBeenCalled());
  });

  it("renders a read-only saved estimate without management controls", async () => {
    permissions = new Set(["COMPANY_ESTIMATE_READ"]);
    renderRoute("/estimates?id=estimate-1");
    expect(await screen.findByText("Heating proposal")).toBeVisible();
    expect(screen.getByText(/EST-000001/)).toBeVisible();
    expect(screen.getAllByText("$100.00").length).toBeGreaterThan(0);
    expect(screen.queryByText("Approve estimate")).not.toBeInTheDocument();
  });
});
