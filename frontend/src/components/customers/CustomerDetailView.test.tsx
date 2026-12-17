import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { fireEvent, render as renderView, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Routes, Route } from "react-router";
import { webcrypto } from "node:crypto";
import { apiClient } from "../../api/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useCustomerScope } from "../../hooks/useCustomerScope";
import * as customerHooks from "../../hooks/useCustomers";
import type { CustomerDetail } from "../../types/customers";
import { CustomerDetailRoute } from "../../routes/CustomerDetailRoute";
import { CustomerDetailView } from "./CustomerDetailView";

function render(view: React.ReactElement) {
  const client = new QueryClient();
  return renderView(view, { wrapper: ({ children }) =>
    <QueryClientProvider client={client}>{children}</QueryClientProvider> });
}

vi.mock("../../hooks/useCustomers");
vi.mock("../../api/client", () => ({ apiClient: { get: vi.fn(), post: vi.fn() } }));
let branch: string | undefined;
const permissions = new Set<string>();
vi.mock("../../auth", () => ({
  useAuth: () => ({ sessionId: "session", activeCompany: branch ? { default_branch_id: branch } : undefined, permissionCodes: [...permissions] }),
  useHasPermission: (code: string) => permissions.has(code),
}));
vi.mock("./CustomerOperationsPanel", () => ({
  CustomerOperationsPanel: ({ onNextTimelinePage, onTimelineFilter }: {
    onNextTimelinePage: () => void; onTimelineFilter: (value: string) => void;
  }) => <>
    <div>Customer operational workspace</div>
    <button onClick={onNextTimelinePage}>Next events page</button>
    <button onClick={() => onTimelineFilter("contact")}>Contact events</button>
  </>,
}));

const customer: CustomerDetail = {
  id: "customer-1",
  customer_type: "individual",
  first_name: "Alexandra",
  last_name: "Long-Customer-Name",
  business_name: null,
  primary_phone: "555-0100",
  secondary_phone: null,
  email: "alexandra.with.a.long.address@example.com",
  preferred_contact_method: "email",
  status: "active",
  source: "referral",
  is_vip: false,
  internal_notes: "Authoritative customer context",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-02T00:00:00Z",
  archived_at: null,
  properties: [],
  contacts: [],
  notes: [],
  source_lineage: [],
};

const mutation = (mutate = vi.fn(), isPending = false) => ({
  mutate,
  isPending,
  error: null,
});

describe("CustomerDetailView", () => {
  afterEach(() => {
    branch = undefined;
    vi.unstubAllGlobals();
  });

  beforeEach(() => {
    vi.resetAllMocks();
    permissions.clear();
    permissions.add("COMPANY_CUSTOMER_MANAGE");
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      isLoading: false,
      isError: false,
      data: customer,
    } as never);
    vi.mocked(customerHooks.useCustomerConsents).mockReturnValue({
      isError: false,
      isSuccess: true,
      data: [],
    } as never);
    vi.mocked(customerHooks.useCustomerMutations).mockReturnValue({
      archive: mutation(), restore: mutation(), update: mutation(), addNote: mutation(),
      recordConsent: mutation(), duplicateCheck: mutation(), addProperty: mutation(),
      updateProperty: mutation(), addContact: mutation(), updateContact: mutation(),
    } as never);
    vi.mocked(customerHooks.useCustomerTimeline).mockReturnValue({
      isLoading: false,
      isError: false,
      isSuccess: true,
      data: {
        items: [{
          id: "event-1", timestamp: "2026-08-07T12:00:00Z",
          event_type: "customer.created", actor: null,
          entity: { type: "customer", id: customer.id },
          summary: "Customer created", metadata: {}, branch_id: "branch-1",
          company_id: "company-1", customer_id: customer.id,
          correlation_id: "correlation-1",
        }],
        page: 1, page_size: 50, total_count: 1, total_pages: 1,
      },
    } as never);
  });

  it("submits an internal note by clicking Add note and displays the confirmed record", async () => {
    const user = userEvent.setup();
    vi.stubGlobal("crypto", webcrypto);
    const real = await vi.importActual<typeof customerHooks>("../../hooks/useCustomers");
    vi.mocked(customerHooks.useCustomerMutations).mockImplementation(real.useCustomerMutations);
    vi.mocked(customerHooks.useCustomerDetail).mockImplementation(function useCachedDetail() {
      const scope = useCustomerScope();
      return useQuery({ queryKey: ["customer", customer.id, scope], initialData: customer, enabled: false }) as never;
    });
    const post = vi.mocked(apiClient.post).mockResolvedValueOnce({ data: {
      id: "note-1", customer_id: customer.id, body: "Gate access", created_at: "2026-12-01T12:00:00Z",
    } });
    render(<MemoryRouter><CustomerDetailView customerId={customer.id} onBack={vi.fn()} /></MemoryRouter>);
    const field = screen.getByLabelText("Internal customer note");
    const submit = screen.getByRole("button", { name: "Add note" });
    expect(submit).toBeDisabled();
    await user.type(field, "  Gate access  ");
    await user.click(submit);
    expect(post).toHaveBeenCalledTimes(1);
    expect(post).toHaveBeenCalledWith("/api/v1/customers/customer-1/notes", {
      body: "Gate access", request_id: expect.any(String),
    });
    expect(await screen.findByText("Gate access")).toBeVisible();
    expect(field).toHaveValue("");
    expect(submit).toBeDisabled();
  });

  it("distinguishes unavailable rows from empty sections and keeps customer actions available", async () => {
    const refetch = vi.fn();
    const user = userEvent.setup();
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      data: { ...customer, withheld_children: { contacts: 3, locations: 2, notes: 1 } }, refetch,
    } as never);
    render(<MemoryRouter><CustomerDetailView customerId={customer.id} onBack={vi.fn()} /></MemoryRouter>);
    expect(screen.getByText(/Contacts \(3\) · Service locations \(2\) · Internal notes \(1\)/)).toBeInTheDocument();
    expect(screen.queryByText(/No internal notes have|No additional Contacts|No Service Locations/)).toBeNull();
    expect(screen.getByRole("button", { name: "Add contact" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Add service location" })).toBeEnabled();
    await user.type(screen.getByLabelText("Internal customer note"), "Gate access");
    await user.click(screen.getByRole("button", { name: "Refresh customer" }));
    expect(refetch).toHaveBeenCalledTimes(1);
    expect(screen.getByLabelText("Internal customer note")).toHaveValue("Gate access");
  });

  it("keeps contact, location and note drafts through a temporary refresh failure", async () => {
    const user = userEvent.setup();
    const refetch = vi.fn();
    const view = () => <CustomerDetailView customerId={customer.id} onBack={vi.fn()} />;
    const { rerender } = render(view());
    await user.click(screen.getByText("Add contact"));
    await user.type(screen.getByLabelText("Job title"), "Owner");
    await user.click(screen.getByText("Add service location"));
    await user.type(screen.getByLabelText("Address line 1"), "1 River");
    await user.type(screen.getByLabelText("Internal customer note"), "Repair");
    const detail = vi.mocked(customerHooks.useCustomerDetail);
    detail.mockReturnValue({ data: customer, isError: true, isRefetchError: true,
      error: { isAxiosError: true }, refetch } as never);
    rerender(view());
    expect(screen.getByText("Customer refresh failed")).toBeVisible();
    for (const action of ["Save contact", "Save property", "Add note", "Archive", "Record consent"]) {
      expect(screen.getByRole("button", { name: action })).toBeDisabled();
    }
    await user.type(screen.getByLabelText("Address line 1"), " St");
    await user.click(screen.getByText("Retry refresh"));
    expect(refetch).toHaveBeenCalledOnce();
    detail.mockReturnValue({ data: customer } as never);
    rerender(view());
    expect(screen.getByLabelText("Job title")).toHaveValue("Owner");
    expect(screen.getByLabelText("Address line 1")).toHaveValue("1 River St");
    expect(screen.getByLabelText("Internal customer note")).toHaveValue("Repair");
    expect(screen.getByText("Save contact")).toBeEnabled();
    expect(screen.queryByText("Customer refresh failed")).toBeNull();
  });

  it("keeps a pending upload across refresh failure and aborts on lost access", async () => {
    branch = "branch-1";
    vi.stubGlobal("crypto", webcrypto);
    vi.mocked(apiClient.get).mockResolvedValue({ data: { items: [], has_more: false } });
    const post = vi.mocked(apiClient.post).mockImplementation(() => new Promise(() => {}));
    const view = () => <CustomerDetailView customerId={customer.id} onBack={vi.fn()} />;
    const { rerender } = render(view());
    const picker = screen.getByLabelText("Choose customer file");
    await waitFor(() => expect(picker).toBeEnabled());
    const file = new File(["abc"], "site.jpg", { type: "image/jpeg" });
    Object.defineProperty(file, "arrayBuffer", { value: async () => new TextEncoder().encode("abc").buffer });
    fireEvent.change(picker, { target: { files: [file] } });
    await waitFor(() => expect(post).toHaveBeenCalledOnce());
    const signal = post.mock.calls[0][2]?.signal;
    const detail = vi.mocked(customerHooks.useCustomerDetail);
    const failed = (status: number) => {
      detail.mockReturnValue({ data: customer, isError: true, isRefetchError: true,
        error: { isAxiosError: true, response: { status } } } as never);
      rerender(view());
    };
    failed(503);
    expect(signal?.aborted).toBe(false);
    expect(screen.getByLabelText("Choose customer file")).toBe(picker);
    failed(403);
    expect(signal?.aborted).toBe(true);
    expect(screen.getByText("Access denied")).toBeVisible();
    failed(503);
    expect(screen.queryByText("Authoritative customer context")).toBeNull();
    expect(screen.queryByLabelText("Choose customer file")).toBeNull();
  });

  it("preserves an open draft across refresh and requires review against the new version", async () => {
    const user = userEvent.setup();
    const update = vi.fn();
    const hooks = vi.mocked(customerHooks.useCustomerMutations);
    hooks.mockReturnValue({ ...hooks(customer.id), update: mutation(update) } as never);
    const view = () => <MemoryRouter><CustomerDetailView customerId={customer.id} onBack={vi.fn()} /></MemoryRouter>;
    const { rerender } = render(view());
    await user.click(screen.getByRole("button", { name: "Edit" }));
    await user.type(screen.getByLabelText("Notes for your team"), " draft");
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({ data: customer, isError: true,
      isRefetchError: true, error: { isAxiosError: true, response: { status: 503 } } } as never);
    rerender(view());
    expect(screen.getByText("Save customer")).toBeDisabled();
    const latest = { ...customer, updated_at: "2026-01-02T00:00:00.000001Z", internal_notes: "Other edit", is_vip: true };
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({ data: latest } as never);
    rerender(view());
    expect(screen.getByLabelText("Notes for your team")).toHaveValue("Authoritative customer context draft");
    await user.click(screen.getByText("Save customer"));
    expect(update).not.toHaveBeenCalled();
    expect(screen.getByText("Current · Other edit")).toBeVisible();
    expect(screen.getByText("Your edit · Authoritative customer context draft")).toBeVisible();
    await user.click(screen.getByText("Keep editing"));
    await user.type(screen.getByLabelText("Notes for your team"), " revised");
    await user.click(screen.getByText("Save customer"));
    await user.click(screen.getByText("Apply reviewed changes"));
    expect(update).toHaveBeenCalledWith({
      expected_updated_at: latest.updated_at, internal_notes: "Authoritative customer context draft revised",
    }, expect.anything());
  });

  it("refreshes a rejected contact edit and preserves the draft for a reviewed retry", async () => {
    const user = userEvent.setup();
    const update = vi.fn().mockImplementationOnce((_, options) => options.onError({ response: { status: 409 } }));
    const hooks = vi.mocked(customerHooks.useCustomerMutations);
    hooks.mockReturnValue({ ...hooks(customer.id), updateContact: mutation(update) } as never);
    const refetch = vi.fn();
    const contact = { customer_id: customer.id, id: "lead", first_name: "Jess", last_name: "Smith",
      title: null, relationship_or_role: null, notes: "Call first", active: true, updated_at: customer.updated_at,
      phone: null, office_phone: "7275550125", email: null, is_preferred: false, can_approve_work: false };
    const detail = vi.mocked(customerHooks.useCustomerDetail);
    detail.mockReturnValue({ data: { ...customer, contacts: [contact] }, refetch } as never);
    const view = () => <CustomerDetailView customerId={customer.id} onBack={vi.fn()} />;
    const { rerender } = render(view());
    await user.click(screen.getByText("Edit contact"));
    await user.type(screen.getByLabelText("Contact notes"), " tomorrow");
    await user.click(screen.getByText("Save contact"));
    expect(refetch).toHaveBeenCalledOnce();
    const latest = { ...contact, updated_at: "2026-01-05T12:00:00Z", notes: "Text only", title: "Manager" };
    detail.mockReturnValue({ data: { ...customer, contacts: [latest] }, refetch } as never);
    rerender(view());
    expect(screen.getByLabelText("Contact notes")).toHaveValue("Call first tomorrow");
    await user.click(screen.getByText("Save contact"));
    expect(screen.getByText("Current · Text only")).toBeVisible();
    expect(update).toHaveBeenCalledTimes(1);
    await user.click(screen.getByText("Apply reviewed changes"));
    expect(update).toHaveBeenLastCalledWith({
      contactId: "lead", input: { expected_updated_at: latest.updated_at, notes: "Call first tomorrow" },
    }, expect.anything());
  });

  it("discards the prior draft and rejects mismatched detail after navigation", async () => {
    const user = userEvent.setup();
    const view = (id: string) => <MemoryRouter><CustomerDetailView customerId={id} onBack={vi.fn()} /></MemoryRouter>;
    const { rerender } = render(view(customer.id));
    await user.type(screen.getByLabelText("Internal customer note"), "Private draft");
    rerender(view("second"));
    expect(screen.getByText(/does not match the requested customer/)).toBeVisible();
    expect(screen.queryByText("Authoritative customer context")).toBeNull();
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      data: { ...customer, id: "second" },
    } as never);
    rerender(view("second"));
    expect(screen.getByLabelText("Internal customer note")).toHaveValue("");
    await user.type(screen.getByLabelText("Internal customer note"), "Other draft");
    permissions.clear();
    rerender(view("second"));
    expect(screen.queryByLabelText("Internal customer note")).toBeNull();
    permissions.add("COMPANY_CUSTOMER_MANAGE");
    rerender(view("second"));
    expect(screen.getByLabelText("Internal customer note")).toHaveValue("");
  });

  it("focuses the matching internal context on entry from the directory", () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    render(<MemoryRouter initialEntries={["/customers/customer-1#internal-context"]}>
      <Routes><Route path="/customers/:customerId" element={<CustomerDetailRoute />} /></Routes>
    </MemoryRouter>);
    expect(screen.getByText("Authoritative customer context")).toHaveFocus();
  });

  it("opens the exact older note and searches the whole history within this customer", async () => {
    const user = userEvent.setup();
    const notes = Array.from({ length: 21 }, (_, i) => ({
      id: `n-${i}`, customer_id: customer.id, author_user_id: "user",
      author_display_name: i === 0 ? "José" : "",
      body: i === 0 ? "Rear entrance" : `Visit ${i}`,
      created_at: `2026-11-${String(i + 1).padStart(2, "0")}T13:00:00Z`,
    }));
    notes.push({ ...notes[0], id: "foreign", customer_id: "other", body: "Other address" });
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({ data: { ...customer, notes } } as never);
    permissions.add("COMPANY_CUSTOMER_READ");
    render(<MemoryRouter initialEntries={["/customers/customer-1#note-n-0"]}>
      <Routes><Route path="/customers/:customerId" element={<CustomerDetailRoute />} /></Routes>
    </MemoryRouter>);
    const history = within(screen.getByRole("region", { name: "Internal note history" }));
    expect(history.getByText("Rear entrance").closest("article")).toHaveFocus();
    expect(history.getByText("21–21 of 21 notes")).toBeVisible();
    await user.click(history.getByText("View note activity"));
    expect(customerHooks.useCustomerTimeline).toHaveBeenLastCalledWith(customer.id, 1, 25, "customer_note:n-0");
    await user.click(history.getByText("Previous notes"));
    expect(history.getByText("11–20 of 21 notes")).toBeVisible();
    const search = history.getByLabelText("Search customer notes");
    await user.type(search, "jose ENTRANCE 2026-11-01");
    expect(history.getByText(/José/)).toBeVisible();
    expect(history.getByText("Rear entrance")).toBeVisible();
    expect(search).toHaveFocus();
    await user.clear(search);
    await user.type(search, "Other address");
    expect(history.getByText("No matching notes.")).toBeVisible();
    await user.click(history.getByText("Clear note search"));
    expect(history.getByText("Visit 20")).toBeVisible();
    expect(history.queryByText("Other address")).toBeNull();
  });

  it("submits only the changed field on an existing municipal customer", async () => {
    const user = userEvent.setup();
    const update = vi.fn();
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      data: { ...customer, customer_type: "municipal", status: "prospect", is_vip: true,
        display_name: "County office", business_name: null, first_name: null, last_name: null,
        secondary_phone: "555-0199", primary_phone: "" },
    } as never);
    const existing = vi.mocked(customerHooks.useCustomerMutations).getMockImplementation()?.(customer.id);
    vi.mocked(customerHooks.useCustomerMutations).mockReturnValue({ ...existing, update: mutation(update) } as never);
    render(<MemoryRouter><CustomerDetailView customerId={customer.id} onBack={vi.fn()} /></MemoryRouter>);
    expect(screen.getByText("County office")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Edit" }));
    expect(screen.getByDisplayValue("Municipal")).toBeVisible();
    expect(screen.getByDisplayValue("Prospect")).toBeVisible();
    await user.type(screen.getByLabelText("Notes for your team"), " updated");
    await user.click(screen.getByRole("button", { name: "Save customer" }));
    expect(update).toHaveBeenCalledWith({ expected_updated_at: customer.updated_at, internal_notes: "Authoritative customer context updated" }, expect.anything());
  });

  it.each(["invalid address", null])("edits a record with preferred email %s and compares only usable channels", async email => {
    const user = userEvent.setup();
    const update = vi.fn();
    const duplicateCheck = vi.fn();
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      data: { ...customer, email, primary_phone: "  ext 12 ", secondary_phone: "555-0188",
        first_name: "  Alex ", internal_notes: "  Unchanged source note  " },
    } as never);
    vi.mocked(customerHooks.useCustomerConsents).mockReturnValue({
      data: [{ id: "grant", channel: "sms", decision: "granted", recorded_at: "2026-01-01", source: "staff" }],
    } as never);
    const hooks = vi.mocked(customerHooks.useCustomerMutations);
    hooks.mockReturnValue({ ...hooks(customer.id), update: mutation(update), duplicateCheck: mutation(duplicateCheck) } as never);
    render(<MemoryRouter><CustomerDetailView customerId={customer.id} onBack={vi.fn()} /></MemoryRouter>);
    expect(screen.getAllByText("Recipient needs correction")).toHaveLength(email ? 2 : 1);
    expect(screen.queryByText("Recipient and recorded preference available")).toBeNull();
    expect(screen.getByText(/Excluded from comparison until corrected · primary phone/)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Check for possible duplicates" }));
    expect(duplicateCheck).toHaveBeenCalledWith(expect.objectContaining({
      first_name: "  Alex ", phone: null, email: null, secondary_phone: "555-0188",
    }), expect.anything());
    await user.click(screen.getByRole("button", { name: "Edit" }));
    const save = screen.getByRole("button", { name: "Save customer" });
    await user.click(screen.getByLabelText("VIP customer"));
    await user.click(save);
    expect(update).toHaveBeenCalledWith({ expected_updated_at: customer.updated_at, is_vip: true }, expect.anything());
    await user.selectOptions(screen.getByLabelText("Preferred contact"), "sms");
    await user.click(save);
    expect(screen.getByText(/Enter 7 to 15 digits for the primary phone/)).toBeVisible();
    expect(update).toHaveBeenCalledTimes(1);
    await user.clear(screen.getByLabelText("Primary phone"));
    await user.type(screen.getByLabelText("Primary phone"), "7275550100");
    await user.click(save);
    expect(update).toHaveBeenLastCalledWith({
      expected_updated_at: customer.updated_at, is_vip: true, primary_phone: "7275550100", preferred_contact_method: "sms",
    }, expect.anything());
  });

  it("opens the exact contact and saves only the edited notes", async () => {
    const updateContact = vi.fn();
    const contact = { customer_id: customer.id, id: "lead", first_name: "Jess", last_name: "Smith",
      updated_at: customer.updated_at, title: "Site lead", relationship_or_role: "Tenant", notes: "Call first", active: true,
      phone: null, office_phone: "7275550125", email: null, is_preferred: false, can_approve_work: false };
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      data: { ...customer, contacts: [contact] },
    } as never);
    const existing = vi.mocked(customerHooks.useCustomerMutations).getMockImplementation()?.(customer.id);
    vi.mocked(customerHooks.useCustomerMutations).mockReturnValue({ ...existing, updateContact: mutation(updateContact) } as never);
    render(<CustomerDetailView customerId={customer.id} contactId="lead" onBack={vi.fn()} />);
    expect(screen.getByRole("article", { name: "Jess Smith" })).toHaveFocus();
    expect(screen.getByText("Site lead · Tenant")).toBeVisible();
    expect(screen.getByText("Call first")).toBeVisible();
    await userEvent.click(screen.getByText("Next events page"));
    await userEvent.click(screen.getByText("View contact activity"));
    expect(customerHooks.useCustomerTimeline).toHaveBeenLastCalledWith(customer.id, 1, 25, "contact:lead");
    await userEvent.click(screen.getByRole("button", { name: "Edit contact" }));
    expect(screen.getByLabelText("Job title")).toHaveValue("Site lead");
    await userEvent.type(screen.getByLabelText("Contact notes"), " after noon");
    await userEvent.click(screen.getByRole("button", { name: "Save contact" }));
    expect(updateContact).toHaveBeenCalledWith({ contactId: "lead", input: { expected_updated_at: customer.updated_at, notes: "Call first after noon" } }, expect.anything());
  });

  it("repairs a contact in stages while retaining untouched flagged fields and allowing revocation", async () => {
    const user = userEvent.setup();
    const updateContact = vi.fn();
    const contact = { customer_id: customer.id, id: "lead", first_name: "Jess", last_name: null,
      updated_at: customer.updated_at, title: "  Site lead  ", relationship_or_role: "Tenant", notes: "Call first", active: true,
      phone: "ext 12", office_phone: null, email: "old address", is_preferred: false, can_approve_work: true,
      review_fields: ["email", "last_name", "mobile_phone"] };
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      data: { ...customer, contacts: [contact] },
    } as never);
    const hooks = vi.mocked(customerHooks.useCustomerMutations);
    hooks.mockReturnValue({ ...hooks(customer.id), updateContact: mutation(updateContact) } as never);
    render(<CustomerDetailView customerId={customer.id} onBack={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: "Edit contact" }));
    const save = screen.getByRole("button", { name: "Save contact" });
    await user.type(screen.getByLabelText("Contact notes"), " after noon");
    await user.click(save);
    expect(updateContact).toHaveBeenCalledWith({
      contactId: "lead", input: { expected_updated_at: customer.updated_at, notes: "Call first after noon" },
    }, expect.anything());
    await user.click(screen.getByLabelText("Preferred contact"));
    await user.click(save);
    expect(updateContact).toHaveBeenCalledTimes(1);
    await user.click(screen.getByLabelText("Active contact"));
    await user.click(screen.getByLabelText("Authorized to approve work"));
    await user.click(save);
    expect(updateContact).toHaveBeenLastCalledWith({
      contactId: "lead", input: { expected_updated_at: customer.updated_at, notes: "Call first after noon", active: false, can_approve_work: false },
    }, expect.anything());
    await user.clear(screen.getByLabelText("Mobile phone"));
    await user.type(screen.getByLabelText("Mobile phone"), "123");
    await user.click(save);
    expect(updateContact).toHaveBeenCalledTimes(2);
    await user.type(screen.getByLabelText("Mobile phone"), "4567");
    await user.click(save);
    expect(updateContact).toHaveBeenLastCalledWith({
      contactId: "lead", input: { expected_updated_at: customer.updated_at, notes: "Call first after noon", active: false, can_approve_work: false, phone: "1234567" },
    }, expect.anything());
  });

  it("keeps flagged contact and site evidence readable without offering the incomplete site for work", () => {
    permissions.add("COMPANY_JOB_READ");
    permissions.add("COMPANY_JOB_MANAGE");
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      data: { ...customer, contacts: [{ id: "lead", customer_id: customer.id, first_name: "Jess", last_name: "Smith",
        review_fields: ["mobile_phone"], phone: "ext 12", is_preferred: true, can_approve_work: true }],
        properties: ["bad", "good"].map(id => ({ id, customer_id: customer.id, address_line_1: id,
          property_type: "unknown", review_fields: id === "bad" ? ["city"] : [],
        })),
      },
    } as never);
    render(<MemoryRouter><CustomerDetailView customerId={customer.id} contactId="missing" onBack={vi.fn()} /></MemoryRouter>);
    expect(screen.getByText("Contact unavailable")).toBeVisible();
    expect(screen.getByText(/Contact needs review · mobile phone/)).toBeVisible();
    expect(screen.queryByText("May approve work")).toBeNull();
    expect(screen.getByText(/Location needs review · city/)).toBeVisible();
    expect(screen.getByRole("link", { name: "Create Job for this Location" })).toHaveAttribute("href",
      "/jobs?create=1&customerId=customer-1&locationId=good");
  });

  it("copies each record ID and offers manual selection when clipboard access fails", async () => {
    const writeText = vi.fn().mockResolvedValueOnce(undefined).mockResolvedValueOnce(undefined)
      .mockRejectedValueOnce(new Error("denied"));
    vi.stubGlobal("navigator", Object.create(navigator, { clipboard: { value: { writeText } } }));
    const site = "1cb540bf-c405-49ef-b799-3fa7310fcfee";
    const contact = "fa221cea-c52f-4aac-8b08-fe53041ef554";
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      data: { ...customer, properties: [{ customer_id: customer.id, id: site, nickname: "Depot",
        property_type: "single_family", active: true }],
        contacts: [{ id: contact, customer_id: customer.id, first_name: "Jess", last_name: "Smith" }] },
    } as never);
    render(<MemoryRouter><CustomerDetailView customerId={customer.id} onBack={vi.fn()} /></MemoryRouter>);
    for (const kind of ["customer", "contact", "location"]) fireEvent.click(screen.getByText("Copy " + kind + " ID"));
    const fallback = await screen.findByLabelText("Select and copy the location ID");
    expect(writeText.mock.calls).toEqual([[customer.id], [contact], [site]]);
    expect(screen.getAllByText("ID copied")).toHaveLength(2);
    expect(fallback).toHaveValue(site);
    expect(fallback).toHaveAttribute("readonly");
  });

  it("opens the exact property's files and preserves the site across archive and active views", async () => {
    permissions.add("COMPANY_CUSTOMER_READ");
    branch = "branch-1";
    const get = vi.mocked(apiClient.get).mockResolvedValue({ data: { items: [], has_more: false } });
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      data: { ...customer, properties: ["home", "shop"].map(id => ({
        customer_id: customer.id, id, nickname: id, property_type: "single_family", active: true,
      })) },
    } as never);
    render(<MemoryRouter initialEntries={["/customers/customer-1"]}><Routes>
      <Route path="/customers/:customerId" element={<CustomerDetailRoute />} />
    </Routes></MemoryRouter>);
    const shop = within(screen.getByRole("article", { name: "shop" }));
    await userEvent.click(shop.getByRole("link", { name: "View photos and documents for this location" }));
    expect(await screen.findByText("No files match these filters.")).toBeVisible();
    expect(screen.getByText("Photos & attachments")).toHaveFocus();
    expect(screen.getByLabelText("File location")).toHaveValue("shop");
    await userEvent.click(screen.getByText("Archived files"));
    await screen.findByText("No files match these filters.");
    expect(get.mock.calls.at(-1)?.[1]?.params).toMatchObject({ location_id: "shop", archived_only: true });
    await userEvent.click(screen.getByText("Active files"));
    await screen.findByText("No files match these filters.");
    expect(get.mock.calls.at(-1)?.[1]?.params).toMatchObject({ location_id: "shop" });
    expect(get.mock.calls.at(-1)?.[1]?.params).not.toHaveProperty("archived_only");
  });

  it("focuses the requested site after loading and reports a missing target without hiding the record", () => {
    const view = (locationId: string) => <CustomerDetailView customerId={customer.id} locationId={locationId} onBack={vi.fn()} />;
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({ isLoading: true } as never);
    const { rerender } = render(view("shop"));
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      data: { ...customer, properties: ["home", "shop"].map(id => ({
        customer_id: customer.id, id, nickname: id, property_type: "single_family", active: id === "home",
      })) },
    } as never);
    rerender(view("shop"));
    expect(screen.getByRole("article", { name: "shop" })).toHaveFocus();
    rerender(view("home"));
    expect(screen.getByRole("article", { name: "home" })).toHaveFocus();
    rerender(view("removed"));
    expect(screen.getByText("Service location unavailable")).toBeVisible();
    expect(screen.getByText("Authoritative customer context")).toBeVisible();
  });

  it("offers permission-gated Job creation with Customer and Location context", () => {
    permissions.add("COMPANY_JOB_READ");
    permissions.add("COMPANY_JOB_MANAGE");
    permissions.add("COMPANY_ESTIMATE_MANAGE");
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      isLoading: false, isError: false,
      data: { ...customer, properties: [{ id: "location-1", customer_id: customer.id, address_line_1: "10 Main", address_line_2: null, city: "Albany", state: "NY", postal_code: "12207", property_type: "single_family", gate_access_instructions: null, water_shutoff_location: null, sewer_septic: "sewer", property_notes: null, is_primary: true, created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z", archived_at: null }] },
    } as never);

    render(<MemoryRouter><CustomerDetailView customerId={customer.id} onBack={vi.fn()} /></MemoryRouter>);

    expect(screen.getByRole("link", { name: "Create Job for this Location" })).toHaveAttribute("href", "/jobs?create=1&customerId=customer-1&locationId=location-1");
    expect(screen.getByRole("link", { name: "Create Estimate for this Location" })).toHaveAttribute("href", "/estimates?customerId=customer-1&locationId=location-1&returnTo=%2Fcustomers%2Fcustomer-1%23service-location-location-1");
    expect(screen.getByRole("link", { name: "View Jobs for this Location" })).toHaveAttribute("href", "/jobs?customerId=customer-1&locationId=location-1");
  });

  it("keeps the customer workflow source-neutral while retaining history limits", () => {
    render(<MemoryRouter><CustomerDetailView customerId={customer.id} onBack={vi.fn()} /></MemoryRouter>);
    expect(screen.getByText("Customer record")).toBeInTheDocument();
    expect(screen.getByText(/Marketing source: referral/)).toBeInTheDocument();
    expect(screen.getByText("History completeness")).toBeInTheDocument();
    expect(screen.getByText(/Missing or unavailable history is never treated as none or zero/)).toBeInTheDocument();
  });

  it("shows exact migration source lineage without conflating it with marketing source", () => {
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      isLoading: false,
      isError: false,
      data: {
        ...customer,
        first_name: "Hammer",
        last_name: "Haag",
        source_lineage: [{
          source_system: "housecall_pro",
          source_customer_id: "147405829",
          branch_id: "branch-1",
          bound_at: "2026-09-29T12:00:00Z",
        }],
      },
    } as never);

    render(<MemoryRouter><CustomerDetailView customerId={customer.id} onBack={vi.fn()} /></MemoryRouter>);

    expect(screen.getByText("Audit & evidence")).toBeInTheDocument();
    expect(screen.getByText(/provider Customer 147405829/)).toBeInTheDocument();
    expect(screen.getByText(/Marketing source: referral/)).toBeInTheDocument();
  });

  it("pages authoritative history instead of silently stopping at the first page", async () => {
    vi.mocked(customerHooks.useCustomerTimeline).mockReturnValue({
      isLoading: false, isFetching: false, isError: false, isSuccess: true,
      data: { items: [], page: 1, page_size: 25, total_count: 30, total_pages: 2 },
    } as never);
    render(<MemoryRouter><CustomerDetailView customerId={customer.id} onBack={vi.fn()} /></MemoryRouter>);
    expect(customerHooks.useCustomerTimeline).toHaveBeenCalledWith(customer.id, 1, 25, "");
    await userEvent.click(screen.getByText("Next events page"));
    expect(customerHooks.useCustomerTimeline).toHaveBeenLastCalledWith(customer.id, 2, 25, "");
    await userEvent.click(screen.getByText("Contact events"));
    expect(customerHooks.useCustomerTimeline).toHaveBeenLastCalledWith(customer.id, 1, 25, "contact");
  });

  it("requires a fresh archive confirmation after the reviewed customer changes", async () => {
    const user = userEvent.setup();
    const archive = vi.fn();
    const hooks = vi.mocked(customerHooks.useCustomerMutations);
    hooks.mockReturnValue({ ...hooks(customer.id), archive: mutation(archive) } as never);
    const view = () => <CustomerDetailView customerId={customer.id} onBack={vi.fn()} />;
    const { rerender } = render(view());
    await user.click(screen.getByRole("button", { name: "Archive" }));
    const updated_at = "2026-01-02T00:00:00.000001Z";
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      data: { ...customer, updated_at, display_name: "Updated customer" },
    } as never);
    rerender(view());
    expect(screen.queryByRole("button", { name: "Archive customer" })).toBeNull();
    expect(archive).not.toHaveBeenCalled();
    await user.click(screen.getByText("Review record"));
    await user.click(screen.getByRole("button", { name: "Archive" }));
    expect(within(screen.getByRole("dialog")).getByText(/Updated customer/)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Archive customer" }));
    expect(archive).toHaveBeenCalledWith(updated_at, expect.anything());
  });

  it("offers an exact directory check after a formerly active record disappears", () => {
    const id = "5e758d1c-0ab7-466a-b611-9f81c97a8c13";
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      isError: true, error: { isAxiosError: true, response: { status: 404 } },
    } as never);
    render(<MemoryRouter><CustomerDetailView customerId={id} onBack={vi.fn()} /></MemoryRouter>);
    expect(screen.getByRole("link", { name: /current and archived customers/ }))
      .toHaveAttribute("href", "/customers?reviewCustomer=" + id);
    expect(screen.queryByText("Restore customer")).toBeNull();
  });

  it("uses the shared accessible confirmation before archiving", async () => {
    const archive = vi.fn((_input, options) => options.onError(new Error("private canary")));
    vi.mocked(customerHooks.useCustomerMutations).mockReturnValue({
      archive: mutation(archive),
      restore: mutation(),
      update: mutation(),
      addNote: mutation(),
      recordConsent: mutation(),
      duplicateCheck: mutation(),
      addProperty: mutation(),
      updateProperty: mutation(),
      addContact: mutation(),
      updateContact: mutation(),
    } as never);

    render(<CustomerDetailView customerId={customer.id} onBack={vi.fn()} />);
    expect(
      screen.getByText((content) => content.includes(customer.email as string)),
    ).toHaveClass("break-words");
    await userEvent.click(screen.getByRole("button", { name: "Archive" }));
    expect(
      screen.getByRole("dialog", { name: "Archive this customer?" }),
    ).toBeInTheDocument();
    expect(archive).not.toHaveBeenCalled();
    await userEvent.click(
      screen.getByRole("button", { name: "Archive customer" }),
    );
    expect(archive).toHaveBeenCalledWith(customer.updated_at, expect.anything());
    expect(within(screen.getByRole("dialog")).getByText("Archive failed")).toBeVisible();
    expect(screen.queryByText(/private canary/)).toBeNull();
  });

  it("classifies a backend failure and retries only when safe", async () => {
    const refetch = vi.fn();
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      isLoading: false,
      isError: true,
      error: { isAxiosError: true, response: { status: 503 } },
      refetch,
    } as never);
    vi.mocked(customerHooks.useCustomerMutations).mockReturnValue({} as never);

    render(<CustomerDetailView customerId={customer.id} onBack={vi.fn()} />);

    expect(screen.getByText("Service unavailable")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(refetch).toHaveBeenCalledOnce();
  });

  it("allows a partial site repair without rewriting legacy evidence or promoting an incomplete address", async () => {
    const user = userEvent.setup();
    const update = vi.fn();
    const hooks = vi.mocked(customerHooks.useCustomerMutations);
    hooks.mockReturnValue({ ...hooks(customer.id), updateProperty: mutation(update) } as never);
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      data: { ...customer, properties: [{
        id: "site", customer_id: customer.id, active: true, is_primary: false,
        country: "??", nickname: "Old", gate_code: " 012 ", gate_access_instructions: null,
        water_shutoff_location: null, property_notes: " Long note " + "a".repeat(4001) + " ",
        address_line_1: "10 Main", address_line_2: null, city: "", state: "FL",
        postal_code: "33602", property_type: "unknown", sewer_septic: null,
        review_fields: ["city", "country", "property_notes", "sewer_septic"],
      }] },
    } as never);
    render(<MemoryRouter><CustomerDetailView customerId={customer.id} onBack={vi.fn()} /></MemoryRouter>);
    await user.click(screen.getByRole("button", { name: "Edit property" }));
    expect(screen.getByLabelText("Waste system")).toHaveDisplayValue("Keep existing classification for review");
    await user.type(screen.getByLabelText("Location nickname"), " site");
    await user.click(screen.getByLabelText("Primary property"));
    await user.click(screen.getByText("Save property"));
    expect(update).not.toHaveBeenCalled();
    await user.click(screen.getByLabelText("Active service location"));
    await user.click(screen.getByText("Save property"));
    expect(update).toHaveBeenCalledWith({
      propertyId: "site", input: { nickname: "Old site", active: false },
    }, expect.anything());
    await user.selectOptions(screen.getByLabelText("Waste system"), "unknown");
    await user.type(screen.getByLabelText("City"), "Tampa");
    await user.click(screen.getByText("Save property"));
    expect(update).toHaveBeenLastCalledWith({
      propertyId: "site", input: { nickname: "Old site", active: false, sewer_septic: "unknown", city: "Tampa" },
    }, expect.anything());
  });

  it("shows site instructions on demand and updates only the selected location fields", async () => {
    const user = userEvent.setup();
    const update = vi.fn();
    const hooks = vi.mocked(customerHooks.useCustomerMutations);
    hooks.mockReturnValue({ ...hooks(customer.id), updateProperty: mutation(update) } as never);
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      data: { ...customer, properties: [{
        id: "site", customer_id: customer.id, active: true, is_primary: false,
        updated_at: customer.updated_at, country: "??", gps_latitude: 0, gps_longitude: -82.455,
        nickname: "Pump house", gate_code: "0421", gate_access_instructions: "Ring bell",
        water_shutoff_location: "Behind shed", property_notes: "Use rear parking",
        address_line_1: "10 Main", address_line_2: null, city: "Tampa", state: "FL",
        postal_code: "33602", property_type: "unknown", sewer_septic: "unknown",
      }] },
    } as never);
    render(<MemoryRouter><CustomerDetailView customerId={customer.id} onBack={vi.fn()} /></MemoryRouter>);
    expect(screen.getByText("Pump house")).toBeVisible();
    expect(screen.getByText("0421")).not.toBeVisible();
    await user.click(screen.getByText("Access and property details"));
    for (const value of ["0421", "Ring bell", "Behind shed", "Use rear parking"]) {
      expect(screen.getByText(value)).toBeVisible();
    }
    await user.click(screen.getByRole("button", { name: "Edit property" }));
    expect(screen.getByText("Latitude 0 · Longitude -82.455")).toBeVisible();
    await user.clear(screen.getByLabelText("Country code"));
    await user.type(screen.getByLabelText("Country code"), "us");
    await user.clear(screen.getByLabelText("Longitude"));
    await user.clear(screen.getByLabelText("Gate code"));
    await user.type(screen.getByLabelText("Location nickname"), " A");
    await user.click(screen.getByRole("button", { name: "Save property" }));
    expect(update).toHaveBeenCalledWith({
      propertyId: "site", input: { expected_updated_at: customer.updated_at, nickname: "Pump house A", gate_code: null, country: "US", gps_longitude: null },
    }, expect.anything());
  });

  it("renders an adapted current-contract location with unknown legacy facts", () => {
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      isLoading: false,
      isError: false,
      data: {
        ...customer,
        customer_type: "residential",
        business_name: "Preview Customer",
        properties: [
          {
            id: "location-1",
            customer_id: customer.id,
            address_line_1: "10 Preview Street",
            address_line_2: null,
            city: "Albany",
            state: "NY",
            postal_code: "12207",
            property_type: "unknown",
            gate_access_instructions: null,
            water_shutoff_location: null,
            sewer_septic: "unknown",
            property_notes: null,
            is_primary: false,
            created_at: "2026-08-01T12:00:00Z",
            updated_at: "2026-08-01T12:00:00Z",
            archived_at: null,
          },
        ],
      },
    } as never);
    vi.mocked(customerHooks.useCustomerMutations).mockReturnValue({
      archive: mutation(),
      restore: mutation(),
      update: mutation(),
      addNote: mutation(),
      recordConsent: mutation(),
      duplicateCheck: mutation(),
      addProperty: mutation(),
      updateProperty: mutation(),
      addContact: mutation(),
      updateContact: mutation(),
    } as never);

    render(<CustomerDetailView customerId={customer.id} onBack={vi.fn()} />);

    expect(screen.getByText("Preview Customer")).toBeInTheDocument();
    expect(screen.getByText("10 Preview Street")).toBeInTheDocument();
    expect(screen.getByText("unknown · unknown")).toBeInTheDocument();
  });

  it("renders a full Customer with multiple Locations and missing optional Contact data", () => {
    const location = {
      id: "location-1",
      customer_id: customer.id,
      address_line_1: "10 Main Street",
      address_line_2: null,
      city: "Albany",
      state: "NY",
      postal_code: "12207",
      property_type: "single_family" as const,
      gate_access_instructions: null,
      water_shutoff_location: null,
      sewer_septic: "sewer" as const,
      property_notes: null,
      is_primary: true,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
      archived_at: null,
    };
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      isLoading: false,
      isError: false,
      data: {
        ...customer,
        properties: [
          location,
          { ...location, id: "location-2", address_line_1: "20 Second Street", is_primary: false },
        ],
        contacts: [{
          id: "contact-1",
          customer_id: customer.id,
          first_name: "Morgan",
          last_name: null,
          relationship_or_role: null,
          phone: null,
          email: null,
          is_preferred: false,
          can_approve_work: false,
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
          archived_at: null,
        }],
      },
    } as never);

    render(<MemoryRouter><CustomerDetailView customerId={customer.id} onBack={vi.fn()} /></MemoryRouter>);

    expect(screen.getByText("10 Main Street")).toBeInTheDocument();
    expect(screen.getByText("20 Second Street")).toBeInTheDocument();
    expect(screen.getByText("Morgan")).toBeInTheDocument();
    expect(screen.getByText("No phone or email")).toBeInTheDocument();
  });

  it("does not equate empty admitted Locations or Contacts with empty source", () => {
    render(<MemoryRouter><CustomerDetailView customerId={customer.id} onBack={vi.fn()} /></MemoryRouter>);

    expect(screen.getByText(/Add the address where service will take place/)).toBeInTheDocument();
    expect(screen.getByText(/No additional Contacts are linked/)).toBeInTheDocument();
  });

  it("flags a repeated phone number without masking withdrawal or implying readiness", () => {
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      data: { ...customer, primary_phone: "(000) 000-0000" },
    } as never);
    const view = () => <CustomerDetailView customerId={customer.id} onBack={vi.fn()} />;
    const decision = (value: string) => vi.mocked(customerHooks.useCustomerConsents).mockReturnValue({
      data: [], latest: [{ channel: "sms", decision: value }],
    } as never);
    decision("granted");
    const result = render(view());
    expect(screen.getByText(/Confirm the repeated-digit phone/)).toBeVisible();
    expect(screen.queryByText("Recipient and recorded preference available")).toBeNull();
    decision("withdrawn");
    result.rerender(view());
    expect(screen.getByText("Consent withdrawn")).toBeVisible();
    expect(screen.getByText(/Primary phone ·/)).toBeVisible();
  });

  it("records explicit consent and renders consent-safe history", async () => {
    const recordConsent = vi.fn();
    vi.mocked(customerHooks.useCustomerConsents).mockReturnValue({
      isError: false,
      isSuccess: true,
      data: [
        {
          id: "consent-1",
          customer_id: customer.id,
          channel: "sms",
          decision: "withdrawn",
          source: "customer_request",
          reason: null,
          recorded_at: "2026-08-07T12:00:00Z",
          recorded_by_user_id: "user-1",
          branch_id: "branch-1",
        },
      ],
    } as never);
    vi.mocked(customerHooks.useCustomerMutations).mockReturnValue({
      archive: mutation(), update: mutation(), addNote: mutation(),
      restore: mutation(),
      recordConsent: mutation(recordConsent), addProperty: mutation(),
      duplicateCheck: mutation(),
      updateProperty: mutation(), addContact: mutation(), updateContact: mutation(),
    } as never);

    render(<CustomerDetailView customerId={customer.id} onBack={vi.fn()} />);
    expect(screen.getByText("SMS")).toBeInTheDocument();
    expect(screen.getByText(/· withdrawn/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Record consent" }));
    expect(recordConsent).toHaveBeenCalledWith({
      channel: "sms",
      decision: "granted",
      source: "staff_confirmed",
      reason: null,
    });
    expect(screen.getByText("Consent withdrawn")).toBeInTheDocument();
  });

  it("withholds stale grants after a failed refresh and keeps the customer record usable", async () => {
    const refetch = vi.fn();
    vi.mocked(customerHooks.useCustomerConsents).mockReturnValue({
      isError: true, data: [{ id: "stale", channel: "sms", decision: "granted", source: "test" }],
      error: new Error("unavailable"), refetch,
    } as never);
    render(<CustomerDetailView customerId={customer.id} onBack={vi.fn()} />);
    expect(screen.queryByText("Recipient and recorded preference available")).toBeNull();
    expect(screen.getByText("Authoritative customer context")).toBeVisible();
    await userEvent.click(screen.getByText("Retry consent history"));
    expect(refetch).toHaveBeenCalledOnce();
  });

  it("restores archived evidence without rewriting history", async () => {
    const restore = vi.fn();
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      isLoading: false, isError: false,
      data: { ...customer, archived_at: "2026-08-08T12:00:00Z" },
    } as never);
    vi.mocked(customerHooks.useCustomerMutations).mockReturnValue({
      archive: mutation(), restore: mutation(restore), update: mutation(),
      addNote: mutation(), recordConsent: mutation(), addProperty: mutation(),
      duplicateCheck: mutation(),
      updateProperty: mutation(), addContact: mutation(), updateContact: mutation(),
    } as never);

    render(<CustomerDetailView customerId={customer.id} onBack={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: "Restore customer" }));
    expect(restore).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Confirm restore" }));
    expect(restore).toHaveBeenCalledWith(customer.updated_at, expect.anything());
    expect(screen.queryByRole("button", { name: "Archive" })).not.toBeInTheDocument();
  });

  it("reviews duplicate evidence without offering an unsafe merge", async () => {
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({
      data: { ...customer, secondary_phone: "555-0199" },
    } as never);
    const duplicateCheck = vi.fn((_input, options) => options.onSuccess([{
      ...customer, id: "candidate-2", customer_number: "CUS-002", reasons: ["matching_normalized_email"],
    }]));
    vi.mocked(customerHooks.useCustomerMutations).mockReturnValue({
      archive: mutation(), restore: mutation(), update: mutation(), addNote: mutation(),
      recordConsent: mutation(), duplicateCheck: mutation(duplicateCheck),
      addProperty: mutation(), updateProperty: mutation(), addContact: mutation(),
      updateContact: mutation(),
    } as never);

    const { rerender } = render(<MemoryRouter><CustomerDetailView customerId={customer.id} onBack={vi.fn()} /></MemoryRouter>);
    expect(screen.getByText("Secondary phone · 555-0199")).toBeVisible();
    expect(screen.getByText("Preferred contact · email")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Check for possible duplicates" }));
    expect(duplicateCheck).toHaveBeenCalledWith(expect.objectContaining({ secondary_phone: "555-0199" }), expect.anything());
    const link = screen.getByRole("link", { name: /CUS-002/ });
    expect(link).toHaveAttribute("href", "/customers/candidate-2");
    expect(link).not.toHaveAttribute("target");
    expect(screen.getByText("matching normalized email")).toBeInTheDocument();
    expect(screen.getByText(/Customer consolidation authority is not available/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /merge/i })).not.toBeInTheDocument();
    vi.mocked(customerHooks.useCustomerDetail).mockReturnValue({ data: customer } as never);
    rerender(<MemoryRouter><CustomerDetailView customerId={customer.id} onBack={vi.fn()} /></MemoryRouter>);
    expect(screen.queryByRole("link", { name: /CUS-002/ })).toBeNull();
  });

  it("shows customer evidence to read-only users without mutation controls", () => {
    permissions.clear();
    permissions.add("COMPANY_CUSTOMER_READ");
    vi.mocked(customerHooks.useCustomerMutations).mockReturnValue({
      archive: mutation(), update: mutation(), addNote: mutation(),
      recordConsent: mutation(), duplicateCheck: mutation(), addProperty: mutation(), updateProperty: mutation(),
      addContact: mutation(), updateContact: mutation(),
    } as never);

    render(<CustomerDetailView customerId={customer.id} onBack={vi.fn()} />);

    expect(screen.getByText("Authoritative customer context")).toBeInTheDocument();
    for (const name of ["Edit", "Archive", "Record consent", "Record withdrawal", "Add property", "Add contact", "Add note"]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
  });

  it("does not render protected backend details in Customer failure states", () => {
    vi.mocked(customerHooks.useCustomerConsents).mockReturnValue({
      isError: true,
      isSuccess: false,
      error: {
        isAxiosError: true,
        response: { status: 500, data: { detail: "sql://customer-secret-canary" } },
      },
    } as never);
    vi.mocked(customerHooks.useCustomerMutations).mockReturnValue({
      archive: mutation(), update: mutation(), addNote: mutation(),
      recordConsent: mutation(), duplicateCheck: mutation(), addProperty: mutation(), updateProperty: mutation(),
      addContact: mutation(), updateContact: mutation(),
    } as never);

    render(<CustomerDetailView customerId={customer.id} onBack={vi.fn()} />);

    expect(screen.getByText("The service could not be reached. Try again.")).toBeInTheDocument();
    expect(screen.queryByText(/customer-secret-canary/)).not.toBeInTheDocument();
  });
});
