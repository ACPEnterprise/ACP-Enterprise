import { render, screen, fireEvent } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, expect, it, vi } from "vitest";
import { apiClient } from "../../api/client";
import { CustomerPaymentActivity } from "./CustomerPaymentActivity";

vi.mock("../../api/client", () => ({ apiClient: { get: vi.fn() } }));
const entry = { id: "entry", currency: "USD", amount: "20.04", occurred_at: "2026-01-01T01:01:00Z" };
const application = { ...entry, status: "payment_application", payment_method: "check", invoice_id:"invoice", invoice_number:"INV-200" };
const reversal = { ...entry, status:"application_reversal", receipt_id:"receipt" };
const refund = { ...entry, status: "reconciliation_required", needs_review:true, receipt_id:"receipt" };
const page = (row: typeof entry, has_more=false) => ({ data:{ customer_id:"customer", items:[row], has_more } });
beforeEach(() => { vi.resetAllMocks(); });

it("loads manual applications on demand and separates reversals and refund requests", async () => {
  vi.mocked(apiClient.get).mockResolvedValueOnce(page(application, true)).mockResolvedValueOnce(page(reversal)).mockResolvedValueOnce(page(refund));
  render(<MemoryRouter><CustomerPaymentActivity customerId="customer" canReadInvoices /></MemoryRouter>);
  expect(apiClient.get).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Invoice payments & reversals"));
  expect(await screen.findByText(/USD 20.04 · Applied to invoice · Check/)).toBeVisible();
  expect(screen.getByRole("link")).toHaveAttribute("href","/invoices/invoice");
  fireEvent.click(screen.getByText("More entries"));
  expect(await screen.findByText(/Application reversed/)).toBeVisible();
  expect(screen.queryByText("INV-200")).toBeNull();
  expect(apiClient.get).toHaveBeenLastCalledWith("/api/v1/customers/customer/payment-activity/applications",expect.objectContaining({params:{page:2}}));
  fireEvent.click(screen.getByText("Refund requests"));
  expect(await screen.findByText("Needs review")).toBeVisible();
  expect(screen.queryByText(/Application reversed/)).toBeNull();
  expect(screen.getByRole("link")).toHaveAttribute("href","/payments/receipt");
  expect(apiClient.get).toHaveBeenLastCalledWith("/api/v1/customers/customer/payment-activity/refunds",expect.objectContaining({params:{page:1}}));
});

it("limits invoice access and rejects data belonging to another customer", async () => {
  vi.mocked(apiClient.get).mockResolvedValueOnce(page(refund)).mockResolvedValueOnce({data:{customer_id:"other",items:[]}});
  render(<MemoryRouter><CustomerPaymentActivity customerId="other" canReadInvoices={false} /></MemoryRouter>);
  expect(screen.queryByText("Invoice payments & reversals")).toBeNull();
  fireEvent.click(screen.getByText("Refund requests"));
  expect(await screen.findByRole("alert")).toHaveTextContent("History unavailable");
  expect(screen.queryByRole("link")).toBeNull();
  fireEvent.click(screen.getByText("Retry history"));
  expect(await screen.findByText("No refund requests found.")).toBeVisible();
});
