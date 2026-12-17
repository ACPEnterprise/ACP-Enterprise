import { afterEach, describe, expect, it, vi } from "vitest";

import { normalizeCustomerSource } from "../types/customers";
import { apiClient } from "./client";
import {
  archiveCustomer,
  restoreCustomer,
  addCustomerContact,
  addCustomerNote,
  updateCustomerContact,
  addCustomerProperty,
  admitCustomerCleanMajority,
  createCustomer,
  getCustomer,
  getCustomerTimeline,
  listCustomerConsents,
  recordCustomerConsent,
  listCustomers,
  refreshCustomerPopulation,
  searchCustomers,
  updateCustomer,
  updateCustomerProperty,
} from "./customers";

const customerResponse = {
  id: "customer-1",
  customer_type: "individual",
  first_name: "Alex",
  last_name: "Rivera",
  business_name: null,
  primary_phone: "555-0100",
  secondary_phone: null,
  email: null,
  preferred_contact_method: "phone",
  status: "active",
  source: null,
  is_vip: false,
  internal_notes: null,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  archived_at: null,
};

afterEach(() => vi.restoreAllMocks());

describe("customer response normalization", () => {
  it.each([
    [null, "unknown"],
    [undefined, "unknown"],
    ["", "unknown"],
    ["   ", "unknown"],
    [" Legacy Import ", "legacy_import"],
    ["HOME-ADVISOR", "home_advisor"],
    [{ legacy: true }, "unknown"],
  ])("normalizes source %j to %s", (source, expected) => {
    expect(normalizeCustomerSource(source)).toBe(expected);
  });

  it("normalizes nullable sources in customer-list responses", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({
      data: { items: [customerResponse], total: 1, limit: 20, offset: 0 },
    } as never);

    const response = await listCustomers("", 20, 0);

    expect(response.items[0]?.source).toBe("unknown");
  });

  it("uses authoritative server search and preserves total pagination evidence", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({
      data: { items: [customerResponse], page: 2, page_size: 20, total_count: 41, total_pages: 3 },
    } as never);

    const response = await searchCustomers({ query: "Rivera", status: "active", page: 2, page_size: 20 });

    expect(get).toHaveBeenCalledWith("/api/v1/customers/search", {
      params: { query: "Rivera", status: "active", page: 2, page_size: 20 },
    });
    expect(response).toMatchObject({ page: 2, total_count: 41, total_pages: 3 });
    expect(response.items[0]?.source).toBe("unknown");
  });

  it("initiates population refresh with a caller-owned replay identity", async () => {
    const result = {
      classification: "CUSTOMER_POPULATION_RECONCILED",
      run_id: "run-1",
      receipt_id: "receipt-1",
      replay: "executed",
      source_system: "housecall_pro",
      counts: { total: 1, bound: 0, held: 0, ambiguous: 0, unexplained: 1 },
      evidence_digest: "a".repeat(64),
      completed_at: "2026-09-17T22:00:00Z",
      customer_admission_performed: false,
    } as const;
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: result } as never);

    await expect(
      refreshCustomerPopulation("refresh-request-1", "branch-1"),
    ).resolves.toEqual(result);
    expect(post).toHaveBeenCalledWith(
      "/api/v1/customer-migration/population/refresh",
      { source_system: "housecall_pro" },
      {
        timeout: 300_000,
        headers: {
          "Idempotency-Key": "refresh-request-1",
          "X-Branch-ID": "branch-1",
        },
      },
    );
  });

  it("keeps deterministic admission connected through a governed long-running receipt", async () => {
    const result = {
      classification: "CUSTOMER_CLEAN_MAJORITY_ADMITTED",
      source_system: "housecall_pro",
      selected: 2,
      processed: 2,
      admitted: 1,
      replayed: 0,
      quarantined: 1,
      rejected: 0,
      provider_unavailable: 0,
      quarantine_records: [{ source_customer_id: "provider-2", reason_code: "deterministic_admission_review_required", reason: "Review required." }],
      remaining_unexplained: 0,
      before_evidence_digest: "a".repeat(64),
      after_evidence_digest: "b".repeat(64),
      customer_admission_performed: true,
    } as const;
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: result } as never);

    await expect(admitCustomerCleanMajority("branch-1")).resolves.toEqual(result);
    expect(post).toHaveBeenCalledWith(
      "/api/v1/customer-migration/population/admit-clean-majority",
      { source_system: "housecall_pro", limit: 5000 },
      {
        timeout: 1_800_000,
        headers: { "X-Branch-ID": "branch-1" },
      },
    );
  });

  it("isolates foreign contact evidence while keeping unrelated customer results visible", async () => {
    const row = { ...customerResponse, company_id: "ours" };
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: {
      items: [row, { ...row, id: "second", primary_phone: null, preferred_contact: {
        customer_id: "foreign", mobile_phone: "private", email: "private",
      } }, null, { ...row, id: "other", company_id: "foreign" },
      { ...row, id: "archived", archived_at: "2026-01-01" }, { ...row, id: "dup" }, { ...row, id: "dup" }],
      page: 2, page_size: 20, total_count: 58, total_pages: 3,
    } } as never);
    const result = await searchCustomers({ page: 2, page_size: 20 }, "ours");
    expect(result.items.map(item => item.id)).toEqual(["customer-1", "second"]);
    expect(result.items[1]).toMatchObject({ preferred_contact_withheld: true, primary_phone: "", email: null });
    expect(JSON.stringify(result)).not.toContain("private");
    expect(result).toMatchObject({ withheld: 5, page: 2, total_count: 58, total_pages: 3 });
  });

  it("preserves exact archived match evidence and excludes current records from archived searches", async () => {
    const archived = { ...customerResponse, id: "prior", archived_at: "2026-01-01",
      matching_locations: [{ id: "site", customer_id: "prior", active: false, address_line_1: "12 Oak" }],
      matching_contacts: [{ id: "contact", customer_id: "prior", first_name: "Jess" }] };
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { items: [customerResponse, archived] } } as never);
    const result = await searchCustomers({ record_state: "archived", page: 1, page_size: 20 });
    expect(result.withheld).toBe(1);
    expect(result.items).toHaveLength(1);
    expect(result.items[0].matching_locations?.[0]).toMatchObject({ customer_id: "prior", active: false, address_line_1: "12 Oak" });
    expect(result.items[0].matching_contacts?.[0]).toMatchObject({ customer_id: "prior", first_name: "Jess" });
  });

  it("keeps matching addresses scoped and distinct from the primary site", async () => {
    const site = { customer_id: customerResponse.id, address_line_1: "1 Lake", id: "site" };
    vi.spyOn(apiClient, "get").mockResolvedValue({
      data: { items: [{ ...customerResponse, primary_location: site, matching_locations: [
        { ...site, id: "other", customer_id: "wrong" },
        { ...site, id: "inactive", nickname: "Annex", address_line_2: "Unit 2", active: false },
      ] }] },
    } as never);
    const { items } = await searchCustomers({ query: "Annex", page: 1, page_size: 20 });
    expect(items[0]?.primary_location?.id).toBe("site");
    expect(items[0]?.matching_locations).toEqual([
      expect.objectContaining({ id: "inactive", nickname: "Annex", address_line_2: "Unit 2", active: false }),
    ]);
  });

  it("projects preferred Contact details into roster phone and email", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({
      data: {
        items: [{
          ...customerResponse,
          primary_phone: null,
          email: null,
          preferred_contact: {
            mobile_phone: "727-555-0198",
            email: "dispatch@example.com",
            is_preferred: true,
          },
        }],
        page: 1,
        page_size: 20,
        total_count: 1,
        total_pages: 1,
      },
    } as never);

    const response = await searchCustomers({ page: 1, page_size: 20 });

    expect(response.items[0]?.primary_phone).toBe("727-555-0198");
    expect(response.items[0]?.email).toBe("dispatch@example.com");
  });

  it("normalizes missing sources in customer-detail responses", async () => {
    const detail: Record<string, unknown> = { ...customerResponse };
    delete detail.source;
    vi.spyOn(apiClient, "get").mockResolvedValue({
      data: { ...detail, properties: [], contacts: [], notes: [] },
    } as never);

    const response = await getCustomer("customer-1");

    expect(response.source).toBe("unknown");
  });

  it("adapts the current Preview customer-detail contract without legacy arrays", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({
      data: {
        id: "customer-preview-1",
        company_id: "company-1",
        customer_number: "CUS-000001",
        customer_type: "residential",
        display_name: "Preview Customer",
        legal_name: null,
        preferred_contact_method: "phone",
        marketing_source: null,
        tax_exempt: false,
        notes: "Migrated customer context",
        status: "active",
        primary_contact_id: "contact-1",
        created_at: "2026-08-01T12:00:00Z",
        updated_at: "2026-08-01T12:00:00Z",
        preferred_contact: {
          id: "contact-1",
          customer_id: "customer-preview-1",
          first_name: "Preview",
          last_name: "Customer",
          title: null,
          email: null,
          mobile_phone: "555-0100",
          office_phone: null,
          is_preferred: true,
          active: true,
          notes: null,
          created_at: "2026-08-01T12:00:00Z",
          updated_at: "2026-08-01T12:00:00Z",
        },
        contacts: [],
        locations: [
          {
            id: "location-1",
            customer_id: "customer-preview-1",
            nickname: "Pump house",
            address: "10 Preview Street",
            address_line_2: null,
            city: "Albany",
            state: "NY",
            postal_code: "12207",
            country: "US",
            gate_code: "0421",
            property_notes: null,
            active: true,
            created_at: "2026-08-01T12:00:00Z",
            updated_at: "2026-08-01T12:00:00Z",
          },
        ],
        active_service_locations: [],
        inactive_service_locations: [],
        metadata: {
          company_id: "company-1",
          customer_number: "CUS-000001",
          status: "active",
          customer_type: "residential",
          preferred_contact_method: "phone",
          created_at: "2026-08-01T12:00:00Z",
          updated_at: "2026-08-01T12:00:00Z",
        },
      },
    } as never);

    const response = await getCustomer("customer-preview-1");

    expect(response).toMatchObject({
      business_name: "Preview Customer",
      primary_phone: "555-0100",
      source: "unknown",
      internal_notes: "Migrated customer context",
      contacts: [],
      notes: [],
    });
    expect(response.properties).toEqual([
      expect.objectContaining({
        id: "location-1",
        address_line_1: "10 Preview Street",
        nickname: "Pump house",
        gate_code: "0421",
        gate_access_instructions: null,
        property_type: "unknown",
        sewer_septic: "unknown",
      }),
    ]);
  });

  it("distinguishes a flagged waste classification from an explicit unknown", async () => {
    const patch = vi.spyOn(apiClient, "patch").mockResolvedValueOnce({
      data: { id: "location", customer_id: "customer", review_fields: ["sewer_septic"], sewer_septic: "legacy" },
    } as never).mockResolvedValueOnce({
      data: { id: "location", customer_id: "customer", review_fields: [], sewer_septic: "unknown" },
    } as never);
    expect((await updateCustomerProperty("customer", "location", { active: false })).sewer_septic).toBeNull();
    expect((await updateCustomerProperty("customer", "location", { sewer_septic: "unknown" })).sewer_septic).toBe("unknown");
    expect(patch).toHaveBeenLastCalledWith("/api/v1/customers/customer/locations/location", { sewer_septic: "unknown" });
  });

  it("preserves zero coordinates and sends explicit location corrections", async () => {
    const corrections = { gps_latitude: 0, gps_longitude: null, country: "CA" };
    const patch = vi.spyOn(apiClient, "patch").mockResolvedValue({
      data: { id: "location", customer_id: "customer", ...corrections },
    } as never);
    const updated = await updateCustomerProperty("customer", "location", corrections);
    expect(patch).toHaveBeenCalledWith("/api/v1/customers/customer/locations/location", corrections);
    expect(updated).toMatchObject(corrections);
  });

  it("clears a gate code without overwriting instructions", async () => {
    const patch = vi.spyOn(apiClient, "patch").mockResolvedValue({
      data: { id: "location", customer_id: "customer", nickname: "Rear", gate_access_instructions: "Ring bell", gate_code: null },
    } as never);
    const updated = await updateCustomerProperty("customer", "location", { nickname: "Rear", gate_code: null });
    expect(patch).toHaveBeenCalledWith("/api/v1/customers/customer/locations/location", { nickname: "Rear", gate_code: null });
    expect(updated).toMatchObject({ nickname: "Rear", gate_access_instructions: "Ring bell", gate_code: null });
  });

  it("preserves the entire edit timestamp without sending it as a business field", async () => {
    const patch = vi.spyOn(apiClient, "patch")
      .mockResolvedValueOnce({ data: { ...customerResponse, contacts: [], locations: [] } } as never)
      .mockResolvedValueOnce({ data: { id: "site", customer_id: "customer-1" } } as never)
      .mockResolvedValueOnce({ data: { id: "person", customer_id: "customer-1" } } as never);
    const version = { expected_updated_at: "2026-01-01T12:00:00.123456+00:00" };
    await updateCustomer("customer-1", { ...version, is_vip: true });
    await updateCustomerProperty("customer-1", "site", { ...version, nickname: "Depot" });
    await updateCustomerContact("customer-1", "person", { ...version, notes: "Ring" });
    const url = "/api/v1/customers/customer-1";
    const query = "?expected_updated_at=2026-01-01T12%3A00%3A00.123456%2B00%3A00";
    expect(patch.mock.calls).toEqual([
      [url + query, { is_vip: true }],
      [url + "/locations/site" + query, { nickname: "Depot" }],
      [url + "/contacts/person" + query, { notes: "Ring" }],
    ]);
  });

  it("maps launch customer edits to the expanded authoritative update contract", async () => {
    const patch = vi.spyOn(apiClient, "patch").mockResolvedValue({
      data: { ...customerResponse, properties: [], contacts: [], notes: [] },
    } as never);

    await updateCustomer("customer-1", {
      customer_type: "residential",
      first_name: null,
      last_name: null,
      business_name: "Preview Customer",
      primary_phone: "555-0100",
      email: "preview@example.com",
      preferred_contact_method: "phone",
      status: "active",
      source: "legacy_import",
      internal_notes: "Not part of the bounded update contract",
    });

    expect(patch).toHaveBeenCalledWith("/api/v1/customers/customer-1", {
      customer_type: "residential",
      business_name: "Preview Customer",
      display_name: "Preview Customer",
      email: "preview@example.com",
      first_name: null,
      last_name: null,
      marketing_source: "legacy_import",
      notes: "Not part of the bounded update contract",
      preferred_contact_method: "phone",
      primary_phone: "555-0100",
      status: "active",
    });
  });

  it.each([
    { company_id: "other" }, { company_id: undefined },
    { company_id: "ours", metadata: { company_id: "other" } },
  ])("rejects unverified customer company on detail and save confirmation %o", async ownership => {
    const data = { ...customerResponse, ...ownership };
    vi.spyOn(apiClient, "get").mockResolvedValue({ data });
    vi.spyOn(apiClient, "patch").mockResolvedValue({ data });
    await expect(getCustomer("customer-1", "ours")).rejects.toThrow(/company mismatch/);
    await expect(updateCustomer("customer-1", { is_vip: true }, "ours")).rejects.toThrow(/company mismatch/);
  });

  it("checks the saved primary site and sends the retry key only as a header", async () => {
    const site = { address: "10 Main", city: "Albany", state: "NY", postal_code: "12207", country: "US" };
    const payload = {
      customer_type: "residential" as const, first_name: "Alex", last_name: "Rivera",
      business_name: null, primary_phone: "555-0100", secondary_phone: null,
      email: null, preferred_contact_method: "phone" as const, status: "active" as const,
      source: "referral", is_vip: false, internal_notes: null, initial_location: site,
    };
    const input = { ...payload, request_id: "intake-key" };
    const location = { ...site, id: "site", customer_id: customerResponse.id, active: true, is_primary: true };
    const response = (locations: typeof location[]) => ({ data: {
      customer: { ...customerResponse, locations, contacts: [], note_history: [] }, duplicate_warnings: [],
    } });
    const post = vi.spyOn(apiClient, "post").mockResolvedValueOnce(response([]))
      .mockResolvedValueOnce(response([{ ...location, address: "Elsewhere" }]))
      .mockResolvedValueOnce(response([location]));
    post.mockResolvedValueOnce(response([location]));
    await expect(createCustomer(input)).rejects.toThrow(/location could not be confirmed/);
    await expect(createCustomer(input)).rejects.toThrow(/location could not be confirmed/);
    expect((await createCustomer(input)).customer.properties[0].id).toBe("site");
    await expect(createCustomer(input, "ours")).rejects.toThrow(/company mismatch/);
    expect(post).toHaveBeenCalledWith("/api/v1/customers/intake", payload, { headers: { "Idempotency-Key": "intake-key" } });
  });

  it("uses the launch intake and authoritative child-resource contracts", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValueOnce({
      data: {
        customer: { ...customerResponse, locations: [], contacts: [], note_history: [] },
        duplicate_warnings: [],
      },
    } as never).mockResolvedValueOnce({
      data: { id: "contact-1", customer_id: "customer-1", first_name: "Alex", last_name: "Rivera", mobile_phone: "555-0100", email: null, is_preferred: true, can_approve_work: true, created_at: "now", updated_at: "now" },
    } as never).mockResolvedValueOnce({
      data: { id: "location-1", customer_id: "customer-1", address: "10 Main", city: "Albany", state: "NY", postal_code: "12207", country: "US", property_type: "condo", is_primary: true, active: true, created_at: "now", updated_at: "now" },
    } as never);
    await createCustomer({
      customer_type: "individual", first_name: "Alex", last_name: "Rivera",
      business_name: null, primary_phone: "555-0100", secondary_phone: null,
      email: null, preferred_contact_method: "phone", status: "active",
      source: "referral", is_vip: false, internal_notes: null,
    });
    await addCustomerContact("customer-1", { first_name: "Alex", last_name: "Rivera", relationship_or_role: "Owner", phone: "555-0100", email: null, is_preferred: true, can_approve_work: true });
    await addCustomerProperty("customer-1", { address_line_1: "10 Main", address_line_2: null, city: "Albany", state: "NY", postal_code: "12207", property_type: "condo", gate_access_instructions: null, water_shutoff_location: null, sewer_septic: "sewer", property_notes: null, is_primary: true });
    expect(post.mock.calls[0]?.[0]).toBe("/api/v1/customers/intake");
    expect(post.mock.calls[1]).toEqual(["/api/v1/customers/customer-1/contacts", expect.objectContaining({ mobile_phone: "555-0100", relationship_or_role: "Owner", can_approve_work: true }), { headers: { "Idempotency-Key": expect.any(String) } }]);
    expect(post.mock.calls[2]).toEqual(["/api/v1/customers/customer-1/locations", expect.objectContaining({ address: "10 Main", property_type: "condo", is_primary: true }), { headers: { "Idempotency-Key": expect.any(String) } }]);
  });
});

describe("customer ownership", () => {
  it("keeps title, role and notes separate and only sends requested contact changes", async () => {
    const contact = { customer_id: "customer-1", id: "c", title: "Manager", notes: "Call first", relationship_or_role: null };
    const patch = vi.spyOn(apiClient, "patch").mockResolvedValueOnce({ data: contact } as never);
    expect(await updateCustomerContact("customer-1", "c", { notes: "Call first" })).toMatchObject(contact);
    expect(patch).toHaveBeenCalledWith("/api/v1/customers/customer-1/contacts/c", { notes: "Call first" });
  });

  it("rejects unrelated contact, site and note receipts", async () => {
    vi.spyOn(apiClient, "patch").mockResolvedValue({
      data: { id: "other", customer_id: "customer-1" },
    } as never);
    vi.spyOn(apiClient, "post").mockResolvedValueOnce({
      data: { id: "n", customer_id: "other" },
    } as never);
    await expect(updateCustomerContact("customer-1", "c", { title: null })).rejects.toThrow(/confirmation mismatch/);
    await expect(updateCustomerProperty("customer-1", "l", { nickname: null })).rejects.toThrow(/confirmation mismatch/);
    await expect(addCustomerNote("customer-1", "Test")).rejects.toThrow(/confirmation mismatch/);
  });

  it("sends the note identity and checks the returned text and timestamp", async () => {
    const note = { id: "note-1", customer_id: "customer-1", body: "After 4", created_at: "2026-12-15T16:00:00Z" };
    const post = vi.spyOn(apiClient, "post").mockResolvedValueOnce({ data: note })
      .mockResolvedValueOnce({ data: { ...note, body: "Other note" } })
      .mockResolvedValueOnce({ data: { ...note, created_at: "" } });
    await expect(addCustomerNote("customer-1", " After 4 ", "request")).resolves.toEqual(note);
    expect(post).toHaveBeenCalledWith("/api/v1/customers/customer-1/notes", { body: "After 4", request_id: "request" });
    for (let i = 0; i < 2; i++) {
      await expect(addCustomerNote("customer-1", "After 4", "request")).rejects.toThrow(/confirmation mismatch/);
    }
  });

  it("uses the selected primary contact when older preference flags disagree", async () => {
    const primary = { id: "primary", customer_id: "customer-1", is_preferred: false };
    vi.spyOn(apiClient, "get").mockResolvedValueOnce({ data: {
      ...customerResponse, company_id: "company", preferred_contact: primary,
      contacts: [primary, { ...primary, id: "other", is_preferred: true }],
    } } as never);
    const customer = await getCustomer("customer-1");
    expect(customer.company_id).toBe("company");
    expect(customer.contacts.map((contact) => contact.is_preferred)).toEqual([true, false]);
  });

  it("discards unrelated contact matches and withholds flagged preferred recipients", async () => {
    const siteLead = { id: "lead", customer_id: "customer-1", first_name: "Jess", title: "Site lead" };
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { items: [{
      ...customerResponse, primary_phone: null, email: null,
      preferred_contact: { ...siteLead, mobile_phone: "ext 12", review_fields: ["mobile_phone"] },
      matching_channels: ["secondary_phone", false],
      matching_contacts: [{ ...siteLead, matching_channels: ["office_phone", {}] }, { ...siteLead, id: "elsewhere", customer_id: "other" }],
    }] } } as never);
    const { items } = await searchCustomers({ query: "Site lead", page: 1, page_size: 20 });
    expect(items[0]?.primary_phone).toBe("");
    expect(items[0]?.matching_channels).toEqual(["secondary_phone"]);
    expect(items[0]?.matching_contacts).toEqual([expect.objectContaining({ ...siteLead, matching_channels: ["office_phone"] })]);
  });

  it("limits partial record warnings to known sections and positive counts", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { ...customerResponse,
      withheld_children: { contacts: 2, locations: -1, notes: "1", private: 4 },
    } } as never);
    expect((await getCustomer("customer-1")).withheld_children).toEqual({ contacts: 2 });
  });

  it("retains staff attribution on customer notes", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { ...customerResponse, note_history: [{
      customer_id: "customer-1", id: "n", author_user_id: "user", author_display_name: "José",
    }] } } as never);
    expect((await getCustomer("customer-1")).notes[0].author_display_name).toBe("José");
  });

  it.each(["contacts", "locations", "note_history"])("holds conflicting %s", async (field) => {
    vi.spyOn(apiClient, "get").mockResolvedValue({
      data: { ...customerResponse, [field]: [{ customer_id: "other" }] },
    } as never);
    await expect(getCustomer("customer-1")).rejects.toThrow(/ownership mismatch/);
  });

  it.each(["contact", "customer_file", "customer_note"])("checks the selected %s across activity pages", async kind => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { items: [{
      customer_id: "customer-1", entity: { type: kind, id: "another" },
    }] } } as never);
    await expect(getCustomerTimeline("customer-1", 3, 25, kind + ":selected")).rejects.toThrow(/ownership mismatch/);
    expect(get).toHaveBeenCalledWith("/api/v1/customers/customer-1/timeline", expect.objectContaining({
      params: expect.objectContaining({ page: 3, entity_type: kind, entity_id: "selected" }),
    }));
  });

  it("sends exact location activity scope on each page and rejects another location", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { items: [{
      customer_id: "customer-1", entity: { type: "service_location", id: "site-2" },
    }] } } as never);
    await expect(getCustomerTimeline("customer-1", 2, 25, "site:site-1")).rejects.toThrow(/ownership mismatch/);
    expect(get).toHaveBeenCalledWith("/api/v1/customers/customer-1/timeline", expect.objectContaining({
      params: { page: 2, page_size: 25, entity_type: "service_location", location_id: "site-1" },
    }));
  });

  it("rejects mismatched identity, timeline, consent and preferred contact", async () => {
    const other = { customer_id: "other" };
    vi.spyOn(apiClient, "get")
      .mockResolvedValueOnce({ data: customerResponse } as never)
      .mockResolvedValueOnce({ data: { items: [other] } } as never)
      .mockResolvedValueOnce({ data: [other] } as never)
      .mockResolvedValueOnce({ data: { ...customerResponse, preferred_contact: other } } as never);
    await expect(getCustomer("other")).rejects.toThrow(/identity mismatch/);
    await expect(getCustomerTimeline("customer-1")).rejects.toThrow(/ownership mismatch/);
    await expect(listCustomerConsents("customer-1")).rejects.toThrow(/ownership mismatch/);
    await expect(getCustomer("customer-1")).rejects.toThrow(/ownership mismatch/);
  });

  it("rejects a receipt for a different consent decision", async () => {
    vi.spyOn(apiClient, "post").mockResolvedValue({
      data: { customer_id: "customer-1", channel: "sms", decision: "granted" },
    } as never);
    await expect(recordCustomerConsent("customer-1", {
      channel: "sms", decision: "withdrawn", source: "customer_request", reason: null,
    })).rejects.toThrow(/confirmation mismatch/);
  });

  it("preserves empty customer recipients when a preferred contact has its own details", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({
      data: { ...customerResponse, primary_phone: null, email: null, preferred_contact: {
        customer_id: "customer-1", active: true, office_phone: "555-0199", email: "office@example.com",
      } },
    } as never);
    expect(await getCustomer("customer-1")).toMatchObject({ primary_phone: "", email: null });
  });

  it("keeps inactive and alternate contacts out of the preferred recipient", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({
      data: { ...customerResponse, primary_phone: null, contacts: [
        { customer_id: "customer-1", is_preferred: true, active: false, mobile_phone: "555-0100" },
        { customer_id: "customer-1", is_preferred: false, mobile_phone: "555-0101" },
      ] },
    } as never);
    const detail = await getCustomer("customer-1");
    expect(detail.primary_phone).toBe("");
    expect(detail.contacts).toHaveLength(2);
  });
});

describe("customer visibility confirmations", () => {
  const version = "2026-01-01T08:00:00.123456+00:00";
  const receipt = { customer_id: "customer", company_id: "company", archived: true, archived_at: version, updated_at: version };

  it("sends the reviewed version and checks both archive and restore", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValueOnce({ data: receipt } as never)
      .mockResolvedValueOnce({ data: { ...receipt, archived: false, archived_at: null } } as never);
    await archiveCustomer("customer", "company", version);
    await restoreCustomer("customer", "company", version);
    expect(post.mock.calls.map(call => call[0])).toEqual(["archive", "restore"].map(action =>
      "/api/v1/customers/customer/" + action + "?expected_updated_at=" + encodeURIComponent(version)));
  });

  it.each([{ customer_id: "other" }, { company_id: "other" }, { archived: false }, { archived_at: null }, { updated_at: "" }])(
    "rejects a mismatched archive confirmation %o", async mismatch => {
      vi.spyOn(apiClient, "post").mockResolvedValueOnce({ data: { ...receipt, ...mismatch } } as never);
      await expect(archiveCustomer("customer", "company", version)).rejects.toThrow(/confirmation mismatch/);
    },
  );

  it("never attempts an unscoped or unversioned restoration", async () => {
    const post = vi.spyOn(apiClient, "post");
    await expect(restoreCustomer("customer", "", version)).rejects.toThrow(/unavailable/);
    await expect(restoreCustomer("customer", "company", "")).rejects.toThrow(/unavailable/);
    expect(post).not.toHaveBeenCalled();
  });
});
