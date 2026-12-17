import { searchRows } from "./searchRows";
import { apiClient } from "./client";
import type {
  ConsentChannel,
  CustomerContact,
  CustomerContactInput,
  CustomerConsent,
  CustomerConsentInput,
  CustomerCreateResponse,
  CustomerDetail,
  CustomerInput,
  CustomerIntakeInput,
  CustomerListResponse,
  CustomerNote,
  CustomerProperty,
  CustomerPropertyInput,
  CustomerSummary,
  CustomerSearchCriteria,
  CustomerSearchResponse,
  CustomerTimelineResponse,
  DuplicateCheckInput,
  DuplicateMatch,
} from "../types/customers";
import { normalizeCustomerSource } from "../types/customers";

type CustomerResponseRecord = Record<string, unknown>;
type CustomerSummaryResponse = CustomerResponseRecord;
type CustomerDetailResponse = CustomerResponseRecord;
type DuplicateMatchResponse = CustomerResponseRecord;

export interface CustomerPopulationRefreshResult {
  classification: "CUSTOMER_POPULATION_RECONCILED";
  run_id: string;
  receipt_id: string;
  replay: "executed" | "replayed";
  source_system: "housecall_pro";
  counts: {
    total: number;
    bound: number;
    held: number;
    ambiguous: number;
    unexplained: number;
  };
  evidence_digest: string;
  completed_at: string;
  customer_admission_performed: false;
}

export interface CustomerCleanMajorityAdmissionResult {
  classification: "CUSTOMER_CLEAN_MAJORITY_ADMITTED";
  source_system: "housecall_pro";
  selected: number;
  processed: number;
  admitted: number;
  replayed: number;
  quarantined: number;
  rejected: number;
  provider_unavailable: number;
  quarantine_records: Array<{
    source_customer_id: string;
    reason_code: string;
    reason: string;
  }>;
  remaining_unexplained: number;
  before_evidence_digest: string;
  after_evidence_digest: string;
  customer_admission_performed: true;
}

function stringValue(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function optionalString(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

function recordValue(value: unknown): CustomerResponseRecord | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as CustomerResponseRecord)
    : null;
}

function recordArray(value: unknown): CustomerResponseRecord[] {
  return Array.isArray(value)
    ? value.flatMap((item) => {
        const record = recordValue(item);
        return record ? [record] : [];
      })
    : [];
}

function reviewFields(record: CustomerResponseRecord): string[] {
  return Array.isArray(record.review_fields)
    ? record.review_fields.filter((value): value is string => typeof value === "string")
    : [];
}

function preferredContact(
  customer: CustomerResponseRecord,
): CustomerResponseRecord | null {
  const explicit = recordValue(customer.preferred_contact);
  const eligible = (contact: CustomerResponseRecord) =>
    contact.active !== false && !contact.archived_at && !reviewFields(contact).length
    && (contact.customer_id === undefined || contact.customer_id === customer.id);
  if (explicit) {
    if (explicit.customer_id !== undefined && explicit.customer_id !== customer.id) {
      throw new Error("Customer contact ownership mismatch");
    }
    return eligible(explicit) ? explicit : null;
  }
  if (customer.preferred_contact === null) return null;
  return recordArray(customer.contacts).find(
    (contact) => contact.is_preferred === true && eligible(contact),
  ) ?? null;
}

function customerDisplayName(customer: CustomerResponseRecord): string {
  const current = optionalString(customer.display_name);
  if (current) return current;
  const business = optionalString(customer.business_name);
  if (business) return business;
  return [optionalString(customer.first_name), optionalString(customer.last_name)]
    .filter(Boolean)
    .join(" ");
}

function normalizeContact(contact: CustomerResponseRecord): CustomerContact {
  return {
    id: stringValue(contact.id),
    customer_id: stringValue(contact.customer_id),
    first_name: stringValue(contact.first_name, "Unknown"),
    last_name: optionalString(contact.last_name),
    title: optionalString(contact.title),
    notes: optionalString(contact.notes),
    relationship_or_role: optionalString(contact.relationship_or_role),
    review_fields: reviewFields(contact),
    active: contact.active !== false,
    phone: optionalString(contact.mobile_phone ?? contact.phone),
    office_phone: optionalString(contact.office_phone),
    email: optionalString(contact.email),
    is_preferred: contact.is_preferred === true,
    can_approve_work: contact.can_approve_work === true,
    created_at: stringValue(contact.created_at),
    updated_at: stringValue(contact.updated_at),
    archived_at: optionalString(contact.archived_at),
  };
}

function normalizeProperty(property: CustomerResponseRecord): CustomerProperty {
  const propertyType = normalizeCustomerSource(property.property_type);
  return {
    id: stringValue(property.id),
    active: property.active !== false,
    review_fields: reviewFields(property),
    customer_id: stringValue(property.customer_id),
    address_line_1: stringValue(property.address_line_1 ?? property.address),
    address_line_2: optionalString(property.address_line_2),
    city: stringValue(property.city),
    country: typeof property.country === "string" ? property.country : undefined,
    gps_latitude: typeof property.gps_latitude === "number" ? property.gps_latitude : null,
    gps_longitude: typeof property.gps_longitude === "number" ? property.gps_longitude : null,
    state: stringValue(property.state),
    postal_code: stringValue(property.postal_code),
    property_type: propertyType as CustomerProperty["property_type"],
    nickname: optionalString(property.nickname),
    gate_code: optionalString(property.gate_code),
    gate_access_instructions: optionalString(property.gate_access_instructions),
    water_shutoff_location: optionalString(property.water_shutoff_location),
    sewer_septic:
      property.sewer_septic === "sewer" || property.sewer_septic === "septic"
        ? property.sewer_septic
        : reviewFields(property).includes("sewer_septic") ? null : "unknown",
    property_notes: optionalString(property.property_notes),
    is_primary: property.is_primary === true,
    created_at: stringValue(property.created_at),
    updated_at: stringValue(property.updated_at),
    archived_at: optionalString(property.archived_at),
  };
}

function matchingChannels(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((key): key is string => typeof key === "string") : [];
}

function normalizeCustomerSummary(
  customer: CustomerSummaryResponse,
): CustomerSummary {
  // Keep a conflicting pointer out of roster channels. Detail reads and
  // write confirmations still enforce the full ownership contract.
  const preferred = recordValue(customer.preferred_contact);
  const conflict = preferred?.customer_id !== undefined && preferred.customer_id !== customer.id;
  const contact = conflict ? null : preferredContact(customer);
  const counts = recordValue(customer.withheld_children);
  const withheld: NonNullable<CustomerSummary["withheld_children"]> = {};
  for (const key of ["contacts", "locations", "notes"] as const) {
    const count = counts?.[key];
    if (typeof count === "number" && Number.isSafeInteger(count) && count > 0) withheld[key] = count;
  }
  const name = customerDisplayName(customer);
  const primary = recordValue(customer.primary_location);
  const matching = recordArray(customer.matching_locations)
    .filter(site => site.customer_id === customer.id && typeof site.id === "string" && /^[a-zA-Z0-9_-]+$/.test(site.id))
    .map(normalizeProperty);
  return {
    id: stringValue(customer.id),
    customer_number: stringValue(customer.customer_number),
    display_name: name,
    ...(conflict && { preferred_contact_withheld: true }),
    ...(Object.keys(withheld).length > 0 && { withheld_children: withheld }),
    customer_type: stringValue(
      customer.customer_type,
      "residential",
    ) as CustomerSummary["customer_type"],
    first_name: optionalString(customer.first_name),
    last_name: optionalString(customer.last_name),
    business_name: customer.business_name === undefined
      ? (name || null)
      : optionalString(customer.business_name),
    primary_phone: stringValue(
      customer.primary_phone ?? contact?.mobile_phone ?? contact?.office_phone,
    ),
    secondary_phone: optionalString(customer.secondary_phone),
    email: optionalString(customer.email ?? contact?.email),
    preferred_contact_method: stringValue(
      customer.preferred_contact_method,
      "phone",
    ) as CustomerSummary["preferred_contact_method"],
    status: stringValue(customer.status, "inactive") as CustomerSummary["status"],
    source: normalizeCustomerSource(customer.source ?? customer.marketing_source),
    is_vip: customer.is_vip === true,
    internal_notes: optionalString(customer.internal_notes ?? customer.notes),
    created_at: stringValue(customer.created_at),
    updated_at: stringValue(customer.updated_at),
    archived_at: optionalString(customer.archived_at),
    primary_location: primary && (primary.customer_id === undefined || primary.customer_id === customer.id)
      ? normalizeProperty(primary)
      : undefined,
    matching_locations: matching,
    matching_channels: matchingChannels(customer.matching_channels),
    matching_contacts: recordArray(customer.matching_contacts)
      .filter(row => row.customer_id === customer.id && typeof row.id === "string" && /^[a-zA-Z0-9_-]+$/.test(row.id))
      .map(row => ({ ...normalizeContact(row), matching_channels: matchingChannels(row.matching_channels) })),
  };
}

export async function searchCustomers(
  criteria: CustomerSearchCriteria, companyId?: string,
): Promise<CustomerSearchResponse> {
  const response = await apiClient.get<
    Omit<CustomerSearchResponse, "items"> & { items: (CustomerSummaryResponse & { id: string })[] }
  >("/api/v1/customers/search", { params: criteria });
  const page = response.data;
  if (!Array.isArray(page?.items) || page.items.length > criteria.page_size
    || (page.page !== undefined && page.page !== criteria.page)
    || (page.page_size !== undefined && page.page_size !== criteria.page_size)) {
    throw new Error("Unexpected customer search page");
  }
  const checked = searchRows(page.items, row => {
    if (!/^[a-zA-Z0-9_-]+$/.test(row.id) || (companyId && row.company_id !== companyId)) return false;
    const archived = row.archived_at != null;
    if (archived && (typeof row.archived_at !== "string" || !Number.isFinite(Date.parse(row.archived_at)))) return false;
    return criteria.record_state === "all" || archived === (criteria.record_state === "archived");
  });
  return {
    ...page,
    withheld: checked.withheld,
    items: checked.items.map(normalizeCustomerSummary),
  };
}

export async function refreshCustomerPopulation(
  idempotencyKey: string,
  branchId: string,
): Promise<CustomerPopulationRefreshResult> {
  return (
    await apiClient.post<CustomerPopulationRefreshResult>(
      "/api/v1/customer-migration/population/refresh",
      { source_system: "housecall_pro" },
      {
        // The current authoritative HCP population is classified row by row.
        // Keep the browser request alive long enough to receive the governed
        // receipt instead of reporting a false transport failure while the
        // backend continues the transaction.
        timeout: 300_000,
        headers: {
          "Idempotency-Key": idempotencyKey,
          "X-Branch-ID": branchId,
        },
      },
    )
  ).data;
}

export async function admitCustomerCleanMajority(
  branchId: string,
): Promise<CustomerCleanMajorityAdmissionResult> {
  return (
    await apiClient.post<CustomerCleanMajorityAdmissionResult>(
      "/api/v1/customer-migration/population/admit-clean-majority",
      { source_system: "housecall_pro", limit: 5000 },
      {
        // Admission applies thousands of deterministic rows independently and
        // returns one truthful completion receipt. Avoid an ambiguous client
        // timeout that could invite a duplicate operator attempt.
        timeout: 1_800_000,
        headers: { "X-Branch-ID": branchId },
      },
    )
  ).data;
}

function normalizeCustomerDetail(
  customer: CustomerDetailResponse,
  expectedId?: string,
  expectedCompany?: string,
): CustomerDetail {
  if (!customer.id || (expectedId !== undefined && customer.id !== expectedId)) {
    throw new Error("Customer identity mismatch");
  }
  const metadata = recordValue(customer.metadata);
  if ((expectedCompany && customer.company_id !== expectedCompany)
      || (metadata?.company_id !== undefined && metadata.company_id !== customer.company_id)) {
    throw new Error("Customer company mismatch");
  }
  const summary = normalizeCustomerSummary(customer);
  const preferredId = preferredContact(customer)?.id;
  const locations = Array.isArray(customer.properties)
    ? recordArray(customer.properties)
    : recordArray(customer.locations);
  const notes = Array.isArray(customer.note_history)
    ? recordArray(customer.note_history)
    : Array.isArray(customer.notes)
      ? recordArray(customer.notes)
      : [];
  for (const child of [...locations, ...recordArray(customer.contacts), ...notes]) {
    if (child.customer_id !== summary.id) throw new Error("Customer history ownership mismatch");
  }
  return {
    ...summary,
    ...(typeof customer.company_id === "string" && { company_id: customer.company_id }),
    // Legacy responses omit these fields. Explicit nulls belong to the customer.
    primary_phone: customer.primary_phone === null ? "" : summary.primary_phone,
    email: customer.email === null ? null : summary.email,
    properties: locations.map(normalizeProperty),
    contacts: recordArray(customer.contacts).map((record) => ({
      ...normalizeContact(record),
      is_preferred: Boolean(preferredId && record.id === preferredId),
    })),
    source_lineage: recordArray(customer.source_lineage).map((identity) => ({
      source_system: stringValue(identity.source_system),
      source_customer_id: stringValue(identity.source_customer_id),
      branch_id: stringValue(identity.branch_id),
      bound_at: stringValue(identity.bound_at),
    })),
    notes: notes.map((note) => ({
      id: stringValue(note.id),
      customer_id: stringValue(note.customer_id, summary.id),
      author_user_id: optionalString(note.author_user_id),
      author_display_name: optionalString(note.author_display_name),
      body: stringValue(note.body),
      created_at: stringValue(note.created_at),
    })),
  };
}

function authoritativeCustomerType(value: CustomerInput["customer_type"]): string {
  if (value === "individual") return "residential";
  if (value === "business") return "commercial";
  return value;
}

function customerUpdatePayload(
  input: Partial<CustomerInput>,
): CustomerResponseRecord {
  const payload: CustomerResponseRecord = {};
  if (input.customer_type !== undefined) {
    payload.customer_type = authoritativeCustomerType(input.customer_type);
  }
  if (
    input.business_name !== undefined ||
    input.first_name !== undefined ||
    input.last_name !== undefined
  ) {
    const displayName =
      optionalString(input.business_name) ??
      [optionalString(input.first_name), optionalString(input.last_name)]
        .filter(Boolean)
        .join(" ");
    if (displayName) payload.display_name = displayName;
  }
  if (input.preferred_contact_method !== undefined) {
    payload.preferred_contact_method = input.preferred_contact_method;
  }
  if (input.source !== undefined) payload.marketing_source = normalizeCustomerSource(input.source);
  if (input.internal_notes !== undefined) payload.notes = input.internal_notes;
  if (input.first_name !== undefined) payload.first_name = input.first_name;
  if (input.last_name !== undefined) payload.last_name = input.last_name;
  if (input.business_name !== undefined) payload.business_name = input.business_name;
  if (input.primary_phone !== undefined) payload.primary_phone = input.primary_phone;
  if (input.secondary_phone !== undefined) payload.secondary_phone = input.secondary_phone;
  if (input.email !== undefined) payload.email = input.email;
  if (input.is_vip !== undefined) payload.is_vip = input.is_vip;
  if (
    input.status === "prospect" ||
    input.status === "active" ||
    input.status === "inactive"
  ) {
    payload.status = input.status;
  }
  return payload;
}

function normalizeDuplicateMatch(
  customer: DuplicateMatchResponse,
): DuplicateMatch {
  return {
    ...normalizeCustomerSummary(customer),
    reasons: Array.isArray(customer.reasons)
      ? customer.reasons.filter(
          (reason): reason is string => typeof reason === "string",
        )
      : [],
  };
}

export async function listCustomers(
  search: string,
  limit: number,
  offset: number,
): Promise<CustomerListResponse> {
  const response = await apiClient.get<
    Omit<CustomerListResponse, "items"> & { items: CustomerSummaryResponse[] }
  >(
    "/api/v1/customers",
    { params: { search: search || undefined, limit, offset } },
  );
  return {
    ...response.data,
    items: response.data.items.map(normalizeCustomerSummary),
  };
}
export async function getCustomer(customerId: string, companyId?: string): Promise<CustomerDetail> {
  const response = await apiClient.get<CustomerDetailResponse>(
    `/api/v1/customers/${customerId}`,
  );
  return normalizeCustomerDetail(response.data, customerId, companyId);
}

export async function createCustomer(
  input: CustomerIntakeInput,
  companyId?: string,
): Promise<CustomerCreateResponse> {
  const { request_id, ...payload } = input;
  const response = await apiClient.post<{
    customer: CustomerDetailResponse;
    duplicate_warnings: DuplicateMatchResponse[];
  }>(
    "/api/v1/customers/intake",
    payload,
    { headers: { "Idempotency-Key": request_id ?? crypto.randomUUID() } },
  );
  const customer = normalizeCustomerDetail(response.data.customer, undefined, companyId);
  const site = input.initial_location;
  if (site && !customer.properties.some(row => row.id && row.is_primary && row.active && !row.archived_at
    && row.address_line_1 === site.address && (row.address_line_2 ?? null) === (site.address_line_2 ?? null)
    && row.city === site.city && row.state === site.state && row.postal_code === site.postal_code
    && row.country === site.country)) {
    throw new Error("The initial service location could not be confirmed. Check the customer record before retrying.");
  }
  return {
    customer,
    duplicate_warnings: response.data.duplicate_warnings.map(
      normalizeDuplicateMatch,
    ),
  };
}

type VersionedEdit<T> = Partial<T> & { expected_updated_at?: string };

function editVersion(input: { expected_updated_at?: string }) {
  // Preserve the server's microseconds and explicit UTC offset.
  return input.expected_updated_at ? "?expected_updated_at=" + encodeURIComponent(input.expected_updated_at) : "";
}

export async function updateCustomer(
  customerId: string,
  input: VersionedEdit<CustomerInput>,
  companyId?: string,
): Promise<CustomerDetail> {
  const response = await apiClient.patch<CustomerDetailResponse>(
    `/api/v1/customers/${customerId}` + editVersion(input),
    customerUpdatePayload(input),
  );
  return normalizeCustomerDetail(response.data, customerId, companyId);
}

async function changeCustomerArchive(customerId: string, companyId: string, version: string, archived: boolean) {
  if (!customerId || !companyId || !version || !Number.isFinite(Date.parse(version))) {
    throw new Error("Customer version unavailable");
  }
  const action = archived ? "archive" : "restore";
  const { data } = await apiClient.post<CustomerResponseRecord>(
    `/api/v1/customers/${encodeURIComponent(customerId)}/${action}` + editVersion({ expected_updated_at: version }),
  );
  const timestamp = (value: unknown) => typeof value === "string" && Number.isFinite(Date.parse(value));
  if (data?.customer_id !== customerId || data.company_id !== companyId || data.archived !== archived
    || !timestamp(data.updated_at) || (archived ? !timestamp(data.archived_at) : data.archived_at !== null)) {
    throw new Error("Customer visibility confirmation mismatch");
  }
}

export function archiveCustomer(customerId: string, companyId: string, version: string) {
  return changeCustomerArchive(customerId, companyId, version, true);
}

export function restoreCustomer(customerId: string, companyId: string, version: string) {
  return changeCustomerArchive(customerId, companyId, version, false);
}

export async function getCustomerTimeline(
  customerId: string,
  page = 1,
  pageSize = 50,
  filter = "",
  signal?: AbortSignal,
): Promise<CustomerTimelineResponse> {
  const location = filter.startsWith("site:") ? filter.slice(5) : "";
  const exact = /^(contact|customer_file|customer_note):(.+)$/.exec(filter);
  const kind = location ? "service_location" : exact?.[1] ?? filter;
  const target = location || exact?.[2];
  const response = await apiClient.get<CustomerTimelineResponse>(
    `/api/v1/customers/${customerId}/timeline`,
    { params: { page, page_size: pageSize, entity_type: kind || undefined, location_id: location || undefined, entity_id: exact?.[2] }, signal },
  );
  if (response.data.items.some((entry) => entry.customer_id !== customerId
    || (kind && entry.entity?.type !== kind) || (target && entry.entity?.id !== target))) {
    throw new Error("Customer activity ownership mismatch");
  }
  return response.data;
}

export async function checkCustomerDuplicates(
  input: DuplicateCheckInput,
): Promise<DuplicateMatch[]> {
  const response = await apiClient.post<{ matches: DuplicateMatchResponse[] }>(
    "/api/v1/customers/duplicate-check",
    input,
  );
  return response.data.matches.map(normalizeDuplicateMatch);
}

function confirmChild(record: CustomerResponseRecord, customerId: string, expectedId?: string) {
  if (record.customer_id !== customerId || !record.id || (expectedId !== undefined && record.id !== expectedId)) {
    throw new Error("Customer record confirmation mismatch");
  }
}

export async function addCustomerProperty(
  customerId: string,
  input: CustomerPropertyInput,
  requestId: string = crypto.randomUUID(),
): Promise<CustomerProperty> {
  const response = await apiClient.post<CustomerResponseRecord>(
    `/api/v1/customers/${customerId}/locations`,
    propertyPayload(input),
    { headers: { "Idempotency-Key": requestId } },
  );
  confirmChild(response.data, customerId);
  return normalizeProperty(response.data);
}

export async function updateCustomerProperty(
  customerId: string,
  propertyId: string,
  input: VersionedEdit<CustomerPropertyInput>,
): Promise<CustomerProperty> {
  const response = await apiClient.patch<CustomerResponseRecord>(
    `/api/v1/customers/${customerId}/locations/${propertyId}` + editVersion(input),
    propertyPayload(input),
  );
  confirmChild(response.data, customerId, propertyId);
  return normalizeProperty(response.data);
}

export async function addCustomerContact(
  customerId: string,
  input: CustomerContactInput,
  requestId: string = crypto.randomUUID(),
): Promise<CustomerContact> {
  const response = await apiClient.post<CustomerResponseRecord>(
    `/api/v1/customers/${customerId}/contacts`,
    contactPayload(input),
    { headers: { "Idempotency-Key": requestId } },
  );
  confirmChild(response.data, customerId);
  return normalizeContact(response.data);
}

export async function updateCustomerContact(
  customerId: string,
  contactId: string,
  input: VersionedEdit<CustomerContactInput>,
): Promise<CustomerContact> {
  const response = await apiClient.patch<CustomerResponseRecord>(
    `/api/v1/customers/${customerId}/contacts/${contactId}` + editVersion(input),
    contactPayload(input),
  );
  confirmChild(response.data, customerId, contactId);
  return normalizeContact(response.data);
}

export async function addCustomerNote(
  customerId: string,
  body: string,
  requestId: string = crypto.randomUUID(),
): Promise<CustomerNote> {
  const response = await apiClient.post<CustomerNote>(
    `/api/v1/customers/${customerId}/notes`,
    { body: body.trim(), request_id: requestId },
  );
  if (!response.data?.id || response.data.customer_id !== customerId
    || response.data.body !== body.trim() || !Number.isFinite(Date.parse(response.data.created_at))) {
    throw new Error("Customer note confirmation mismatch");
  }
  return response.data;
}

function contactPayload(
  input: Partial<CustomerContactInput>,
): CustomerResponseRecord {
  const payload: CustomerResponseRecord = {};
  if (input.active !== undefined) payload.active = input.active;
  if (input.first_name !== undefined) payload.first_name = input.first_name;
  if (input.last_name !== undefined) {
    if (!input.last_name?.trim()) throw new Error("Enter the contact’s last name.");
    payload.last_name = input.last_name.trim();
  }
  if (input.title !== undefined) payload.title = input.title;
  if (input.notes !== undefined) payload.notes = input.notes;
  if (input.office_phone !== undefined) payload.office_phone = input.office_phone;
  if (input.relationship_or_role !== undefined) {
    payload.relationship_or_role = input.relationship_or_role;
  }
  if (input.phone !== undefined) payload.mobile_phone = input.phone;
  if (input.email !== undefined) payload.email = input.email;
  if (input.is_preferred !== undefined) payload.is_preferred = input.is_preferred;
  if (input.can_approve_work !== undefined) {
    payload.can_approve_work = input.can_approve_work;
  }
  return payload;
}

function propertyPayload(
  input: Partial<CustomerPropertyInput>,
): CustomerResponseRecord {
  const payload: CustomerResponseRecord = {};
  if (input.active !== undefined) payload.active = input.active;
  if (input.address_line_1 !== undefined) payload.address = input.address_line_1;
  if (input.address_line_2 !== undefined) payload.address_line_2 = input.address_line_2;
  if (input.city !== undefined) payload.city = input.city;
  if (input.state !== undefined) payload.state = input.state;
  if (input.postal_code !== undefined) payload.postal_code = input.postal_code;
  if (input.country !== undefined) payload.country = input.country;
  if (input.gps_latitude !== undefined) payload.gps_latitude = input.gps_latitude;
  if (input.gps_longitude !== undefined) payload.gps_longitude = input.gps_longitude;
  if (input.nickname !== undefined) payload.nickname = input.nickname;
  if (input.gate_code !== undefined) payload.gate_code = input.gate_code;
  if (input.gate_access_instructions !== undefined) {
    payload.gate_access_instructions = input.gate_access_instructions;
  }
  if (input.property_notes !== undefined) payload.property_notes = input.property_notes;
  if (input.property_type !== undefined) payload.property_type = input.property_type;
  if (input.water_shutoff_location !== undefined) payload.water_shutoff_location = input.water_shutoff_location;
  if (input.sewer_septic !== undefined) payload.sewer_septic = input.sewer_septic;
  if (input.is_primary !== undefined) payload.is_primary = input.is_primary;
  return payload;
}

export async function listCustomerConsents(
  customerId: string,
  params?: { limit: number; offset: number; channel?: ConsentChannel },
  signal?: AbortSignal,
): Promise<CustomerConsent[]> {
  const response = await apiClient.get<CustomerConsent[]>(
    `/api/v1/customers/${customerId}/consents`,
    { params, signal },
  );
  if (response.data.some((entry) => entry.customer_id !== customerId || (params?.channel && entry.channel !== params.channel))) {
    throw new Error("Customer consent ownership mismatch");
  }
  return response.data;
}

export async function recordCustomerConsent(
  customerId: string,
  input: CustomerConsentInput,
): Promise<CustomerConsent> {
  const response = await apiClient.post<CustomerConsent>(
    `/api/v1/customers/${customerId}/consents`,
    input,
  );
  if (response.data.customer_id !== customerId || response.data.channel !== input.channel
      || response.data.decision !== input.decision) {
    throw new Error("Customer consent confirmation mismatch");
  }
  return response.data;
}
