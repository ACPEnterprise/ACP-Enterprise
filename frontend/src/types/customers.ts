export type CustomerType =
  | "individual"
  | "business"
  | "residential"
  | "commercial"
  | "municipal"
  | "hoa"
  | "property_management";
export type PreferredContactMethod = "phone" | "sms" | "email";
export type CustomerStatus =
  | "prospect"
  | "active"
  | "inactive"
  | "do_not_service";
export type PropertyType =
  | "single_family"
  | "multi_family"
  | "commercial"
  | "condo"
  | "townhome"
  | "mobile_home"
  | "other"
  | "unknown";
export type SewerSeptic = "sewer" | "septic" | "unknown";

export function normalizeCustomerSource(value: unknown): string {
  if (typeof value !== "string") return "unknown";

  const normalized = value
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
  return normalized || "unknown";
}

export function repeatedPhoneDigits(value: string | null | undefined) {
  const digits = typeof value === "string" ? value.replace(/\D/g, "") : "";
  return digits.length >= 7 && new Set(digits).size === 1;
}

export function validCustomerPhone(value: string | null | undefined) {
  return !!value && value.length <= 30 && /^\d{7,15}$/.test(value.replace(/\D/g, ""));
}

export function validCustomerEmail(value: string | null | undefined) {
  return !!value && value.length <= 320 && /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value.trim());
}

export function formatCustomerSource(value: unknown): string {
  return normalizeCustomerSource(value).replaceAll("_", " ");
}

export interface CustomerInput {
  customer_type: CustomerType;
  first_name: string | null;
  last_name: string | null;
  business_name: string | null;
  primary_phone: string;
  secondary_phone: string | null;
  email: string | null;
  preferred_contact_method: PreferredContactMethod;
  status: CustomerStatus;
  source: string;
  is_vip: boolean;
  internal_notes: string | null;
}
export interface CustomerSummary extends CustomerInput {
  preferred_contact_withheld?: boolean;
  withheld_children?: Partial<Record<"contacts" | "locations" | "notes", number>>;
  id: string;
  customer_number?: string;
  display_name?: string;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
  primary_location?: CustomerProperty;
  matching_locations?: CustomerProperty[];
  matching_channels?: string[];
  matching_contacts?: (Pick<CustomerContact, "id" | "customer_id" | "first_name" | "last_name" | "title" | "relationship_or_role" | "active"> & { matching_channels?: string[] })[];
}

export interface CustomerSearchCriteria {
  location_query?: string;
  is_vip?: boolean;
  query?: string;
  status?: "prospect" | "active" | "inactive";
  customer_type?: Exclude<CustomerType, "individual" | "business">;
  has_preferred_contact?: boolean;
  has_active_service_locations?: boolean;
  sort_by?: "customer_number" | "display_name" | "created_at" | "updated_at" | "status";
  sort_direction?: "asc" | "desc";
  record_state?: "current" | "archived" | "all";
  page: number;
  page_size: number;
}

export interface CustomerSearchResponse {
  withheld?: number;
  items: CustomerSummary[];
  page: number;
  page_size: number;
  total_count: number;
  total_pages: number;
}

export interface CustomerPropertyInput {
  country?: string;
  gps_latitude?: number | null;
  gps_longitude?: number | null;
  nickname?: string | null;
  gate_code?: string | null;
  active?: boolean;
  address_line_1: string;
  address_line_2: string | null;
  city: string;
  state: string;
  postal_code: string;
  property_type: PropertyType;
  gate_access_instructions: string | null;
  water_shutoff_location: string | null;
  sewer_septic: SewerSeptic | null;
  property_notes: string | null;
  is_primary: boolean;
}

export interface CustomerProperty extends CustomerPropertyInput {
  review_fields?: string[];
  id: string;
  customer_id: string;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
}

export interface CustomerContactInput {
  title?: string | null;
  notes?: string | null;
  active?: boolean;
  office_phone?: string | null;
  first_name: string;
  last_name: string | null;
  relationship_or_role: string | null;
  phone: string | null;
  email: string | null;
  is_preferred: boolean;
  can_approve_work: boolean;
}

export interface CustomerContact extends CustomerContactInput {
  review_fields?: string[];
  id: string;
  customer_id: string;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
}

export interface CustomerNote {
  id: string;
  customer_id: string;
  author_user_id: string | null;
  author_display_name?: string | null;
  body: string;
  created_at: string;
}

export type ConsentChannel = "sms" | "email";
export type ConsentDecision = "granted" | "withdrawn";
export interface CustomerConsent {
  id: string;
  customer_id: string;
  channel: ConsentChannel;
  decision: ConsentDecision;
  source: string;
  reason: string | null;
  recorded_at: string;
  recorded_by_user_id: string | null;
  branch_id: string | null;
}
export interface CustomerConsentInput {
  channel: ConsentChannel;
  decision: ConsentDecision;
  source: string;
  reason: string | null;
}

export interface CustomerTimelineEntry {
  id: string;
  timestamp: string;
  event_type: string;
  actor: { id: string; display_name: string } | null;
  entity: { type: string; id: string | null };
  summary: string;
  metadata: Record<string, unknown>;
  branch_id: string | null;
  company_id: string;
  customer_id: string;
  correlation_id: string;
}

export interface CustomerTimelineResponse {
  items: CustomerTimelineEntry[];
  page: number;
  page_size: number;
  total_count: number;
  total_pages: number;
}

export interface CustomerDetail extends CustomerSummary {
  company_id?: string;
  properties: CustomerProperty[];
  contacts: CustomerContact[];
  notes: CustomerNote[];
  consents?: CustomerConsent[];
  source_lineage: Array<{
    source_system: string;
    source_customer_id: string;
    branch_id: string;
    bound_at: string;
  }>;
}

export interface DuplicateMatch extends CustomerSummary {
  reasons: string[];
}

export interface CustomerListResponse {
  items: CustomerSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface CustomerCreateResponse {
  customer: CustomerDetail;
  duplicate_warnings: DuplicateMatch[];
}

export interface CustomerIntakeInput extends CustomerInput {
  reviewed_duplicate_ids?: string[];
  request_id?: string;
  initial_location?: {
    address: string;
    address_line_2?: string | null;
    city: string;
    state: string;
    postal_code: string;
    country: string;
    nickname?: string | null;
  };
}

export interface DuplicateCheckInput {
  include_archived?: boolean;
  secondary_phone?: string | null;
  first_name?: string | null;
  last_name?: string | null;
  business_name?: string | null;
  phone?: string | null;
  email?: string | null;
  address_line_1?: string | null;
  address_line_2?: string | null;
  city?: string | null;
  state?: string | null;
  postal_code?: string | null;
}

export function serviceLocationLabel(site: CustomerProperty) {
  const region = [site.state, site.postal_code].filter(Boolean).join(" ");
  return [site.nickname, site.address_line_1, site.address_line_2, site.city, region]
    .filter(Boolean).join(", ");
}

/** Historical addresses stay on the customer but cannot receive new work. */
export function serviceLocationsForWork(customer: CustomerDetail | undefined, customerId: string) {
  if (!customer || customer.archived_at || customer.id !== customerId) return [];
  return customer.properties.filter((location) =>
    location.customer_id === customerId && location.active !== false && !location.archived_at
    && !location.review_fields?.some(field => ["address", "city", "state", "postal_code", "country"].includes(field)),
  );
}
