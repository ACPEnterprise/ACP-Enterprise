import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as invoicesApi from "../api/invoices";
import { InvoicesRoute } from "./InvoicesRoute";

let permissions = new Set<string>();
vi.mock("../auth", () => ({
  useHasPermission: (code: string) => permissions.has(code),
  useAuth: () => ({
    activeCompany: {
      default_branch_id: "branch-1",
      branches: [{ id: "branch-1", name: "Main Branch" }],
    },
  }),
}));
vi.mock("../hooks/useCustomers", () => ({
  useCustomerSearch: () => ({ isLoading: false, data: { items: [] } }),
  useCustomerDetail: () => ({ isLoading: false, data: undefined }),
}));
vi.mock("../hooks/usePriceBook", () => ({
  usePriceBook: () => ({
    isLoading: false,
    data: { tax_classifications: [] },
  }),
}));
vi.mock("../api/invoices", () => ({
  getInvoiceCandidates: vi.fn().mockResolvedValue([]),
  getInvoiceWorkspace: vi
    .fn()
    .mockImplementation(async (filters: { query?: string }) =>
      filters.query
        ? []
        : [
            {
              id: "invoice-1",
              invoice_number: "INV-000001",
              status: "issued",
              open_amount: "125.00",
              total_amount: "125.00",
              currency: "USD",
              customer_display_name: "Synthetic Customer",
              customer_number: "CUS-000001",
              job_number: "JOB-000001",
              service_location_label: "123 Test Street",
              due_date: "2026-08-01",
              age_days: 32,
              attention_reasons: ["INVOICE_OVERDUE"],
            },
          ],
    ),
  getCustomerBalance: vi.fn(),
  listInvoices: vi.fn().mockResolvedValue([
    {
      id: "invoice-1",
      invoice_number: "INV-000001",
      status: "issued",
      open_amount: "125.00",
      currency: "USD",
    },
  ]),
  createInvoice: vi.fn(),
  createDirectInvoice: vi.fn(),
  issueInvoice: vi.fn(),
  getInvoice: vi.fn(),
  creditInvoice: vi.fn(),
  writeOffInvoice: vi.fn(),
  voidInvoice: vi.fn(),
}));

function renderRoute(initialEntry = "/invoices") {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <InvoicesRoute />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("InvoicesRoute", () => {
  beforeEach(() => {
    permissions = new Set();
    vi.mocked(invoicesApi.getInvoiceWorkspace).mockClear();
  });
  it("fails closed without Invoice read permission", () => {
    renderRoute();
    expect(
      screen.getByText("You are not authorized to view Invoices."),
    ).toBeVisible();
    expect(invoicesApi.getInvoiceWorkspace).not.toHaveBeenCalled();
  });
  it("shows receivables without mutation controls for read-only users", async () => {
    permissions = new Set(["COMPANY_INVOICE_READ"]);
    renderRoute();
    expect(await screen.findByText("INV-000001")).toBeVisible();
    expect(
      screen.queryByText("Create from accepted work"),
    ).not.toBeInTheDocument();
  });
  it("exposes accepted-work creation only with manage permission", async () => {
    permissions = new Set(["COMPANY_INVOICE_READ", "COMPANY_INVOICE_MANAGE"]);
    renderRoute();
    expect(await screen.findByText("Create from accepted work")).toBeVisible();
    expect(screen.getByLabelText("Completed accepted work")).toBeVisible();
    expect(screen.getByLabelText("Due date")).not.toHaveValue("");
    expect(screen.queryByLabelText("Estimate ID")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Job ID")).not.toBeInTheDocument();
    expect(screen.getByText("Create direct or staged invoice")).toBeVisible();
  });
  it("filters the operational receivables queue without changing authority", async () => {
    permissions = new Set(["COMPANY_INVOICE_READ"]);
    renderRoute();
    expect(await screen.findByText("INV-000001")).toBeVisible();
    await userEvent.type(screen.getByLabelText("Search invoices"), "missing");
    expect(
      await screen.findByText("No invoices match these filters."),
    ).toBeVisible();
  });
  it("preserves Customer context from Customer detail", async () => {
    permissions = new Set(["COMPANY_INVOICE_READ"]);
    renderRoute("/invoices?customerId=customer-1");
    expect(await screen.findByText("INV-000001")).toBeVisible();
    expect(invoicesApi.getInvoiceWorkspace).toHaveBeenCalledWith(
      expect.objectContaining({ customerId: "customer-1" }),
    );
    expect(
      screen.getByRole("link", { name: "Return to Customer" }),
    ).toHaveAttribute("href", "/customers/customer-1");
  });
});
