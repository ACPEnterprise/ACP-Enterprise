import { accountingDate, addCalendarDays } from "../../presentation/accountingDate";
import { useMemo, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { useAuth } from "../../auth";
import { useCustomerDetail, useCustomerSearch } from "../../hooks/useCustomers";
import { useInvoiceMutations, useInvoices } from "../../hooks/useInvoices";
import { usePriceBook } from "../../hooks/usePriceBook";
import type {
  CreateDirectInvoiceInput,
  DirectInvoiceLineInput,
  Invoice,
} from "../../types/invoices";
import {
  Alert,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Input,
  Select,
  Textarea,
} from "../../ui";

const blankLine = (): DirectInvoiceLineInput => ({
  line_type: "service",
  pricing_method: "flat_rate",
  title: "",
  description: "",
  quantity: "1",
  unit_price: "0.00",
  taxable: false,
  tax_classification_id: undefined,
});

function dueDate(code: Invoice["payment_terms_code"], timeZone?: string): string {
  const offsets: Partial<Record<Invoice["payment_terms_code"], number>> = {
    due_on_receipt: 0,
    net_15: 15,
    net_30: 30,
    net_45: 45,
    net_60: 60,
  };
  return addCalendarDays(accountingDate(timeZone), offsets[code] ?? 0);
}

export function DirectInvoiceForm() {
  const { activeCompany } = useAuth();
  const mutations = useInvoiceMutations();
  const existingInvoices = useInvoices();
  const [customerSearch, setCustomerSearch] = useState("");
  const [customerId, setCustomerId] = useState("");
  const [locationId, setLocationId] = useState("");
  const customers = useCustomerSearch({
    query: customerSearch || undefined,
    sort_by: "display_name",
    sort_direction: "asc",
    page: 1,
    page_size: 25,
  });
  const customer = useCustomerDetail(customerId || null);
  const [form, setForm] = useState({
    branch_id:
      activeCompany?.default_branch_id ?? activeCompany?.branches[0]?.id ?? "",
    workflow_type: "residential_service" as Invoice["workflow_type"],
    billing_type: "standard" as Invoice["billing_type"],
    payment_terms_code: "net_30" as Invoice["payment_terms_code"],
    due_date: dueDate("net_30", activeCompany?.timezone),
    terms: "Net 30",
    contract_reference: "",
    billing_sequence: "",
    parent_invoice_id: "",
    discount_type: "" as "" | "fixed" | "percentage",
    discount_value: "",
  });
  const priceBook = usePriceBook(form.branch_id, Boolean(form.branch_id));
  const [lines, setLines] = useState<DirectInvoiceLineInput[]>([blankLine()]);
  const total = useMemo(
    () =>
      lines.reduce(
        (sum, line) =>
          sum + Number(line.quantity || 0) * Number(line.unit_price || 0),
        0,
      ),
    [lines],
  );
  const updateLine = (index: number, update: Partial<DirectInvoiceLineInput>) =>
    setLines((current) =>
      current.map((line, position) =>
        position === index ? { ...line, ...update } : line,
      ),
    );
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const payload: CreateDirectInvoiceInput = {
      branch_id: form.branch_id,
      customer_id: customerId,
      service_location_id: locationId,
      workflow_type: form.workflow_type,
      billing_type: form.billing_type,
      payment_terms_code: form.payment_terms_code,
      contract_reference: form.contract_reference || undefined,
      billing_sequence: form.billing_sequence
        ? Number(form.billing_sequence)
        : undefined,
      parent_invoice_id: form.parent_invoice_id || undefined,
      currency: "USD",
      due_date: form.due_date,
      terms: form.terms,
      discount_type: form.discount_type || undefined,
      discount_value: form.discount_type ? form.discount_value : undefined,
      lines,
      idempotency_key: crypto.randomUUID(),
    };
    await mutations.createDirect.mutateAsync(payload);
  };
  const stagedBilling = ["progress", "final", "change_order"].includes(
    form.billing_type,
  );
  return (
    <Card>
      <CardHeader>
        <CardTitle>Create direct or staged invoice</CardTitle>
        <CardDescription>
          Bill authorized service, material, deposits, progress, final work, or
          additional work without inventing an Estimate. Values entered here are
          operator-configured authority.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {mutations.createDirect.isError && (
          <Alert variant="danger">
            Direct Invoice creation failed safely. Verify Customer, terms,
            scope, and line authority.
          </Alert>
        )}
        {mutations.createDirect.data && (
          <Alert variant="success" title="Draft Invoice created">
            <Link
              className="font-semibold underline"
              to={`/invoices/${mutations.createDirect.data.id}`}
            >
              Open {mutations.createDirect.data.invoice_number}
            </Link>
          </Alert>
        )}
        <form
          className="mt-4 grid gap-4 sm:grid-cols-2"
          onSubmit={(event) => void submit(event)}
        >
          <label className="grid gap-1 text-sm">
            <span>Branch</span>
            <Select
              required
              value={form.branch_id}
              onChange={(event) =>
                setForm({ ...form, branch_id: event.target.value })
              }
            >
              <option value="">Select Branch</option>
              {activeCompany?.branches.map((branch) => (
                <option key={branch.id} value={branch.id}>
                  {branch.name}
                </option>
              ))}
            </Select>
          </label>
          <label className="grid gap-1 text-sm">
            <span>Find Customer</span>
            <Input
              value={customerSearch}
              onChange={(event) => setCustomerSearch(event.target.value)}
              placeholder="Search admitted Customers"
            />
          </label>
          <label className="grid gap-1 text-sm">
            <span>Customer</span>
            <Select
              required
              value={customerId}
              onChange={(event) => {
                setCustomerId(event.target.value);
                setLocationId("");
              }}
            >
              <option value="">Select Customer</option>
              {customers.data?.items.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.display_name || item.business_name}
                </option>
              ))}
            </Select>
          </label>
          <label className="grid gap-1 text-sm">
            <span>Service Location</span>
            <Select
              required
              value={locationId}
              onChange={(event) => setLocationId(event.target.value)}
              disabled={!customerId}
            >
              <option value="">Select Service Location</option>
              {customer.data?.properties.map((location) => (
                <option key={location.id} value={location.id}>
                  {location.address_line_1}, {location.city}
                </option>
              ))}
            </Select>
          </label>
          <label className="grid gap-1 text-sm">
            <span>Workflow</span>
            <Select
              value={form.workflow_type}
              onChange={(event) =>
                setForm({
                  ...form,
                  workflow_type: event.target.value as Invoice["workflow_type"],
                })
              }
            >
              <option value="residential_service">Residential service</option>
              <option value="commercial_service">Commercial service</option>
              <option value="new_construction">New construction</option>
            </Select>
          </label>
          <label className="grid gap-1 text-sm">
            <span>Billing stage</span>
            <Select
              value={form.billing_type}
              onChange={(event) =>
                setForm({
                  ...form,
                  billing_type: event.target.value as Invoice["billing_type"],
                })
              }
            >
              <option value="standard">Standard</option>
              <option value="deposit">Deposit request</option>
              <option value="progress">Progress billing</option>
              <option value="final">Final billing</option>
              <option value="change_order">
                Change order / additional work
              </option>
            </Select>
          </label>
          {stagedBilling && (
            <>
              <label className="grid gap-1 text-sm">
                <span>Contract / authorization reference</span>
                <Input
                  required
                  value={form.contract_reference}
                  onChange={(event) =>
                    setForm({ ...form, contract_reference: event.target.value })
                  }
                />
              </label>
              <label className="grid gap-1 text-sm">
                <span>Billing sequence</span>
                <Input
                  required
                  min="1"
                  type="number"
                  value={form.billing_sequence}
                  onChange={(event) =>
                    setForm({ ...form, billing_sequence: event.target.value })
                  }
                />
              </label>
            </>
          )}
          {form.billing_type === "change_order" && (
            <label className="grid gap-1 text-sm sm:col-span-2">
              <span>Parent Invoice</span>
              <Select
                required
                value={form.parent_invoice_id}
                onChange={(event) =>
                  setForm({ ...form, parent_invoice_id: event.target.value })
                }
              >
                <option value="">Select original Invoice</option>
                {existingInvoices.data
                  ?.filter(
                    (invoice) =>
                      (!customerId || invoice.customer_id === customerId) &&
                      (!locationId ||
                        invoice.service_location_id === locationId),
                  )
                  .map((invoice) => (
                    <option key={invoice.id} value={invoice.id}>
                      {invoice.invoice_number} · {invoice.total_amount}{" "}
                      {invoice.currency}
                    </option>
                  ))}
              </Select>
            </label>
          )}
          <label className="grid gap-1 text-sm">
            <span>Payment terms</span>
            <Select
              value={form.payment_terms_code}
              onChange={(event) => {
                const code = event.target
                  .value as Invoice["payment_terms_code"];
                setForm({
                  ...form,
                  payment_terms_code: code,
                  due_date: code === "custom" ? form.due_date : dueDate(code, activeCompany?.timezone),
                  terms:
                    code === "custom"
                      ? form.terms
                      : code.replace("_", " ").replace("net", "Net"),
                });
              }}
            >
              <option value="due_on_receipt">Due on receipt</option>
              <option value="net_15">Net 15</option>
              <option value="net_30">Net 30</option>
              <option value="net_45">Net 45</option>
              <option value="net_60">Net 60</option>
              <option value="custom">Custom</option>
            </Select>
          </label>
          <label className="grid gap-1 text-sm">
            <span>Direct Invoice due date</span>
            <Input
              required
              type="date"
              value={form.due_date}
              onChange={(event) =>
                setForm({ ...form, due_date: event.target.value })
              }
              readOnly={form.payment_terms_code !== "custom"}
            />
          </label>
          <label className="grid gap-1 text-sm sm:col-span-2">
            <span>Customer terms</span>
            <Textarea
              required
              value={form.terms}
              onChange={(event) =>
                setForm({ ...form, terms: event.target.value })
              }
            />
          </label>
          <div className="space-y-3 sm:col-span-2">
            <div className="flex items-center justify-between">
              <h3 className="font-semibold">Service and material lines</h3>
              <Button
                type="button"
                variant="secondary"
                onClick={() => setLines([...lines, blankLine()])}
              >
                Add custom line
              </Button>
            </div>
            {lines.map((line, index) => (
              <div
                className="grid gap-3 rounded-lg border border-stroke p-3 sm:grid-cols-2"
                key={index}
              >
                <label className="grid gap-1 text-sm">
                  <span>Line type</span>
                  <Select
                    value={line.line_type}
                    onChange={(event) =>
                      updateLine(index, {
                        line_type: event.target
                          .value as DirectInvoiceLineInput["line_type"],
                      })
                    }
                  >
                    <option value="service">Service</option>
                    <option value="material">Material</option>
                    <option value="other">Other</option>
                  </Select>
                </label>
                <label className="grid gap-1 text-sm">
                  <span>Pricing method</span>
                  <Select
                    value={line.pricing_method}
                    onChange={(event) =>
                      updateLine(index, {
                        pricing_method: event.target
                          .value as DirectInvoiceLineInput["pricing_method"],
                        quantity:
                          event.target.value === "flat_rate"
                            ? "1"
                            : line.quantity,
                      })
                    }
                  >
                    <option value="flat_rate">Flat rate</option>
                    <option value="custom">Custom quantity</option>
                  </Select>
                </label>
                <Input
                  required
                  aria-label={`Line ${index + 1} title`}
                  placeholder="Customer-facing title"
                  value={line.title}
                  onChange={(event) =>
                    updateLine(index, { title: event.target.value })
                  }
                />
                <Input
                  required
                  aria-label={`Line ${index + 1} description`}
                  placeholder="Customer-facing description"
                  value={line.description}
                  onChange={(event) =>
                    updateLine(index, { description: event.target.value })
                  }
                />
                <Input
                  required
                  aria-label={`Line ${index + 1} quantity`}
                  min="0.000001"
                  step="0.000001"
                  type="number"
                  readOnly={line.pricing_method === "flat_rate"}
                  value={line.quantity}
                  onChange={(event) =>
                    updateLine(index, { quantity: event.target.value })
                  }
                />
                <Input
                  required
                  aria-label={`Line ${index + 1} unit price`}
                  min="0"
                  step="0.0001"
                  type="number"
                  value={line.unit_price}
                  onChange={(event) =>
                    updateLine(index, { unit_price: event.target.value })
                  }
                />
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={line.taxable}
                    onChange={(event) =>
                      updateLine(index, {
                        taxable: event.target.checked,
                        tax_classification_id: undefined,
                      })
                    }
                  />
                  Taxable under configured policy
                </label>
                {line.taxable && (
                  <label className="grid gap-1 text-sm">
                    <span>Tax classification</span>
                    <Select
                      required
                      aria-label={`Line ${index + 1} tax classification`}
                      value={line.tax_classification_id ?? ""}
                      onChange={(event) =>
                        updateLine(index, {
                          tax_classification_id:
                            event.target.value || undefined,
                        })
                      }
                    >
                      <option value="">Select approved classification</option>
                      {priceBook.data?.tax_classifications
                        .filter(
                          (item) => item.taxable && item.status === "active",
                        )
                        .map((item) => (
                          <option key={item.id} value={item.id}>
                            {item.name}
                          </option>
                        ))}
                    </Select>
                  </label>
                )}
                {lines.length > 1 && (
                  <Button
                    type="button"
                    variant="ghost"
                    onClick={() =>
                      setLines(
                        lines.filter((_, position) => position !== index),
                      )
                    }
                  >
                    Remove line
                  </Button>
                )}
              </div>
            ))}
          </div>
          <label className="grid gap-1 text-sm">
            <span>Discount type</span>
            <Select
              value={form.discount_type}
              onChange={(event) =>
                setForm({
                  ...form,
                  discount_type: event.target
                    .value as typeof form.discount_type,
                  discount_value: "",
                })
              }
            >
              <option value="">No discount</option>
              <option value="fixed">Fixed amount</option>
              <option value="percentage">Percentage</option>
            </Select>
          </label>
          <label className="grid gap-1 text-sm">
            <span>Discount value</span>
            <Input
              disabled={!form.discount_type}
              min="0"
              step="0.01"
              type="number"
              value={form.discount_value}
              onChange={(event) =>
                setForm({ ...form, discount_value: event.target.value })
              }
            />
          </label>
          <p className="text-sm font-semibold sm:col-span-2">
            Pre-discount, pre-tax lines:{" "}
            {total.toLocaleString(undefined, {
              style: "currency",
              currency: "USD",
            })}
          </p>
          <Alert className="sm:col-span-2" variant="warning">
            No tax rate, price, commercial term, or policy is inferred. Use only
            approved configured values. Creating a draft does not post
            Accounting, send a document, or move money.
          </Alert>
          <Button
            className="sm:col-span-2"
            type="submit"
            loading={mutations.createDirect.isPending}
          >
            Create direct draft Invoice
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}
