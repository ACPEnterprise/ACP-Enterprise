import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as invoicesApi from "../api/invoices";
import * as paymentsApi from "../api/payments";
import { InvoiceDetailRoute } from "./InvoiceDetailRoute";
import { PaymentDetailRoute } from "./PaymentDetailRoute";

let permissions = new Set<string>();

vi.mock("../auth", () => ({ useAuth: () => ({ activeCompany: { timezone: "America/New_York" } }),
  useHasPermission: (code: string) => permissions.has(code),
}));
vi.mock("../api/invoices", () => ({
  getInvoice: vi.fn(),
  getInvoiceOfficeDetail: vi.fn(),
  getCustomerBalance: vi.fn(),
  getInvoiceCandidates: vi.fn(),
  listInvoices: vi.fn(),
  createInvoice: vi.fn(),
  createDirectInvoice: vi.fn(),
  issueInvoice: vi.fn(),
  creditInvoice: vi.fn(),
  writeOffInvoice: vi.fn(),
  voidInvoice: vi.fn(),
  recordManualPayment: vi.fn(),
  getManualPaymentHistory: vi.fn(),
  getPaymentReceiptDocument: vi.fn(),
  getRevenueDocument: vi.fn().mockRejectedValue(new Error("not required")),
  getPostingPreview: vi.fn().mockRejectedValue(new Error("not required")),
}));
vi.mock("../api/payments", () => ({
  getPaymentReceipt: vi.fn(),
  listPaymentReceipts: vi.fn(),
  collectPayment: vi.fn(),
  applyPayment: vi.fn(),
  refundPayment: vi.fn(),
  getMerchantReadiness: vi.fn(),
  createHostedCheckout: vi.fn(),
}));

function renderDetail(path: string) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/invoices/:invoiceId" element={<InvoiceDetailRoute />} />
          <Route path="/payments/:receiptId" element={<PaymentDetailRoute />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("financial object-detail authorization", () => {
  beforeEach(() => {
    permissions = new Set();
    vi.clearAllMocks();
  });

  it("does not request an Invoice object without read authority", () => {
    renderDetail("/invoices/valid-but-unauthorized-id");
    expect(
      screen.getByText(/not authorized to view this Invoice/i),
    ).toBeVisible();
    expect(invoicesApi.getInvoice).not.toHaveBeenCalled();
  });

  it("does not request a Payment object without read authority", () => {
    renderDetail("/payments/valid-but-unauthorized-id");
    expect(
      screen.getByText(/not authorized to view this Payment/i),
    ).toBeVisible();
    expect(paymentsApi.getPaymentReceipt).not.toHaveBeenCalled();
  });

  it("returns from an authorized Payment to its authoritative Customer", async () => {
    permissions = new Set(["COMPANY_PAYMENT_READ"]);
    vi.mocked(paymentsApi.getPaymentReceipt).mockResolvedValue({
      id: "receipt-1",
      branch_id: "branch-1",
      customer_id: "customer-1",
      intent_id: "intent-1",
      currency: "USD",
      status: "settled",
      captured_amount: "25.00",
      available_amount: "0.00",
      applied_amount: "25.00",
      refunded_amount: "0.00",
      disputed_amount: "0.00",
      version: 1,
      captured_at: "2026-09-01T00:00:00Z",
    });
    renderDetail("/payments/receipt-1");
    expect(
      await screen.findByRole("link", { name: "Back to Customer" }),
    ).toHaveAttribute("href", "/customers/customer-1");
  });

  it("classifies manual methods without claiming processor or settlement authority", async () => {
    permissions = new Set([
      "COMPANY_INVOICE_READ",
      "COMPANY_INVOICE_MANUAL_PAYMENT_RECORD",
      "COMPANY_PAYMENT_READ",
    ]);
    vi.mocked(invoicesApi.getInvoice).mockResolvedValue({
      id: "invoice-1",
      company_id: "company-1",
      branch_id: "branch-1",
      customer_id: "customer-1",
      service_location_id: "location-1",
      job_id: "job-1",
      estimate_id: "estimate-1",
      estimate_revision_id: "revision-1",
      parent_invoice_id: null,
      source_type: "estimate",
      workflow_type: "residential_service",
      billing_type: "standard",
      payment_terms_code: "custom",
      contract_reference: null,
      billing_sequence: null,
      invoice_number: "INV-000001",
      status: "issued",
      accounting_status: "pending",
      currency: "USD",
      issue_date: "2026-11-28",
      due_date: "2026-12-28",
      terms: "Net 30",
      subtotal_amount: "125.00",
      discount_amount: "0.00",
      taxable_basis: "125.00",
      tax_amount: "0.00",
      total_amount: "125.00",
      open_amount: "125.00",
      calculation_digest: "a".repeat(64),
      legacy_evidence_missing: false,
      version: 2,
      issued_at: "2026-11-28T12:00:00Z",
      created_at: "2026-11-28T12:00:00Z",
      updated_at: "2026-11-28T12:00:00Z",
    });
    vi.mocked(invoicesApi.getInvoiceOfficeDetail).mockRejectedValue(
      new Error("not required"),
    );
    vi.mocked(invoicesApi.getManualPaymentHistory).mockResolvedValue([
      {
        id: "manual-payment-1",
        invoice_id: "invoice-1",
        customer_id: "customer-1",
        payment_method: "check",
        reference_label: "CHECK-1001",
        amount: "25.00",
        currency: "USD",
        occurred_at: "2026-11-28T12:00:00Z",
        settlement_state: "not_asserted",
        accounting_state: "not_posted",
        evidence_digest: "b".repeat(64),
        recorded_by_user_id: "user-1",
        created_at: "2026-11-28T12:00:00Z",
      },
    ]);
    vi.mocked(invoicesApi.getPaymentReceiptDocument).mockResolvedValue({
      document_type: "payment_receipt",
      document_number: "RCPT-MANUAL-PAYMENT-1",
      document_digest: "b".repeat(64),
      invoice_id: "invoice-1",
      invoice_number: "INV-000001",
      customer_name: "Acceptance Customer",
      payment_method: "check",
      reference_label: "CHECK-1001",
      amount: "25.00",
      currency: "USD",
      occurred_at: "2026-11-28T12:00:00Z",
      settlement_state: "not_asserted",
      accounting_state: "not_posted",
      evidence_notice:
        "Receipt for operator-observed payment evidence. Bank settlement and Accounting posting are not asserted.",
    });

    renderDetail("/invoices/invoice-1");

    const method = await screen.findByLabelText("Manual payment method");
    expect(method).toHaveTextContent("Cash");
    expect(method).toHaveTextContent("Externally verified ACH evidence");
    expect(method).toHaveTextContent("Externally verified card evidence");
    expect(
      screen.getByText(
        /No choice charges a card, debits a bank, or claims settlement/i,
      ),
    ).toBeVisible();
    fireEvent.click(
      await screen.findByRole("button", { name: "Open customer receipt" }),
    );
    expect(
      await screen.findByText("RCPT-MANUAL-PAYMENT-1"),
    ).toBeVisible();
    expect(screen.getByText(/Bank settlement and Accounting posting/)).toBeVisible();
  });
});
