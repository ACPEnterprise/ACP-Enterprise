export type HcpSourcePayment = {
  source_invoice_id?: string;
  source_job_id?: string;
  surcharge_cents?: number | null;
  source_id: string;
  status: string;
  amount_cents: number;
  date: string | null;
  payment_method: string | null;
  source_note?: {
    content: string;
    authority: "HCP_SOURCE_BACKED_PAYMENT_NOTE_NOT_TRANSACTION_AUTHORITY";
  } | null;
  overlap_disposition: "HCP_ONLY_SOURCE_EVIDENCE" | "HOLD_FROM_AGGREGATION_PENDING_QBO_RECONCILIATION";
  authority: "HCP_SOURCE_BACKED_PAYMENT_EVIDENCE_NOT_ACCOUNTING_POSTING";
};

export type HcpCustomerSourceHistory = {
  contract: "hcp-customer-source-history/v3";
  authority: "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY";
  accepted_as_acp_accounting: false;
  mutation_authority: "none";
  source_customer_id: string;
  attachment_index_unavailable?: boolean;
  customer_tags?: string[];
  held_job_count?: number;
  incomplete_job_count?: number;
  held_location_count?: number;
  held_estimate_count?: number;
  earlier_contact?: HcpCustomerSourceHistory["historical_contact"];
  historical_contact?: {
    display_name: string;
    first_name?: string;
    last_name?: string;
    company_name?: string;
    company?: string;
    customer_number?: string;
    email?: string;
    mobile_number?: string;
    home_number?: string;
    work_number?: string;
    phone?: string;
  } | null;
  held_appointment_attempts?: Array<{
    source_job_id: string;
    source_customer_id: string;
    source_cutoff: string;
    original_source_manifest_sha256: string;
    disposition: "HELD_MISSING_REQUEST_EVIDENCE";
    http_status: 400;
    request_timestamp: null;
    response_sha256: string;
    retry_response_sha256: string | null;
  }>;
  customer_note?: {
    content: string;
    source_customer_id: string;
    source_manifest_sha256: string;
    source_cutoff: string | null;
    authority: "HCP_SOURCE_BACKED_CUSTOMER_NOTE";
  } | null;
  customer_evidence_disposition?: "EXACT_SOURCE_CUSTOMER_PAYLOAD" | "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE";
  customer_reference_domains?: string[];
  earlier_history_substituted?: false;
  earlier_customer_snapshot?: HcpEarlierCustomerSnapshot | null;
  source_manifest_sha256: string;
  counts: {
    locations: number;
    jobs: number;
    appointments: number;
    estimates: number;
    invoices: number;
    payments: number;
    refunds: number;
  };
  locations: Array<{
    source_id: string;
    address: string | null;
    address_line_2: string | null;
    city: string | null;
    state: string | null;
    postal_code: string | null;
    authority: "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY";
  }>;
  jobs: Array<{
    source_id: string;
    source_customer_id: string;
    source_location_id: string | null;
    number: string | null;
    status: string | null;
    created_at: string | null;
    updated_at: string | null;
    scheduled_start: string | null;
    scheduled_end: string | null;
    service_times?: Partial<Record<"scheduled_start" | "scheduled_end" | "on_my_way_at" | "started_at" | "completed_at", string>>;
    service_date: string | null;
    source_location: {
      source_id: string | null;
      address: string | null;
      address_line_2: string | null;
      city: string | null;
      state: string | null;
      postal_code: string | null;
      authority: "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY";
    } | null;
    description: string | null;
    notes: Array<{ source_id: string | null; content: string | null }>;
    work_timestamps: {
      started_at?: string | null;
      completed_at?: string | null;
      on_my_way_at?: string | null;
    };
    deleted_at?: string | null;
    canceled_at?: string | null;
    appointment_retrieval?: {
      source_job_id: string;
      disposition: "AVAILABLE" | "EMPTY_SUCCESS" | "RETRIEVAL_FAILED" | "RETRY_EXHAUSTED" | "NOT_REQUESTED" | "HELD_INVALID_EVIDENCE";
      http_status: number | null;
      request_timestamp: string | null;
      response_sha256: string | null;
      authority: "HCP_SOURCE_BACKED_APPOINTMENT_RETRIEVAL_EVIDENCE";
    };
    original_estimate_id: string | null;
    original_estimate_ids: string[];
    invoice_number: string | null;
    total_amount: number | string | null;
    outstanding_balance: number | string | null;
    assigned_employee_source_ids: string[];
    tags?: string[];
    assigned_employee_names: string[];
    attachments: Array<{
      source_id: string | null;
      file_name: string | null;
      file_type: string | null;
      size_bytes: number | null;
      content_sha256: string | null;
      status: string | null;
      body_available: boolean;
      verification_key?: string;
      conflict_reason: string | null;
      view_url: string | null;
    }>;
    authority: "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY";
  }>;
  appointments: Array<{
    service_start?: string | null;
    service_end?: string | null;
    source_id: string;
    source_job_id: string | null;
    scheduled_start: string | null;
    scheduled_end: string | null;
    assigned_employee_source_ids: string[];
    authority: "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY";
  }>;
  earlier_appointment_versions?: Array<{
    service_start?: string | null;
    service_end?: string | null;
    source_id: string;
    source_job_id: string;
    source_customer_id: string;
    scheduled_start: string | null;
    scheduled_end: string | null;
    assigned_employee_source_ids: string[];
    version_disposition: "EARLIER_PRIOR_ONLY" | "EARLIER_CHANGED_VERSION";
    source_cutoff: string;
    source_manifest_sha256: string;
    original_source_manifest_sha256: string;
    source_response_sha256: string;
    active_source_manifest_sha256: string;
    authority: "HCP_SOURCE_BACKED_EARLIER_APPOINTMENT_VERSION_NOT_CURRENT";
  }>;
  held_earlier_appointment_versions?: Array<{
    source_id: string | null;
    source_job_id: string;
    source_customer_id: string;
    current_source_customer_id: string | null;
    current_source_job_id: string | null;
    disposition: "HELD_JOB_PARENT_CHANGED" | "HELD_CUSTOMER_PARENT_CHANGED" | "HELD_CONFLICTING_VISIT" | "HELD_INVALID_EVIDENCE";
    source_cutoff: string;
    source_manifest_sha256: string;
    original_source_manifest_sha256: string;
    source_response_sha256: string;
    active_source_manifest_sha256: string;
    authority: "HCP_SOURCE_BACKED_EARLIER_APPOINTMENT_VERSION_NOT_CURRENT";
  }>;
  earlier_job_versions?: Array<{
    number?: string | null;
    source_location?: HcpCustomerSourceHistory["jobs"][number]["source_location"];
    source_id: string;
    source_customer_id: string;
    description: string | null;
    notes: Array<{ source_id?: string | null; content?: string | null }>;
    work_timestamps: {
      started_at?: string | null;
      completed_at?: string | null;
      on_my_way_at?: string | null;
    };
    status: string | null;
    schedule: {
      scheduled_start?: string | null;
      scheduled_end?: string | null;
      start_time?: string | null;
      end_time?: string | null;
    };
    assigned_employee_source_ids: string[];
    deleted_at: string | null;
    canceled_at: string | null;
    version_disposition: "EARLIER_PRIOR_ONLY" | "EARLIER_CHANGED_VERSION";
    source_cutoff: string;
    source_manifest_sha256: string;
    original_source_manifest_sha256: string;
    source_body_sha256: string;
    active_source_manifest_sha256: string;
    authority: "HCP_SOURCE_BACKED_EARLIER_JOB_VERSION_NOT_CURRENT";
  }>;
  held_earlier_job_versions?: Array<{
    source_id: string;
    source_customer_id: string;
    current_source_customer_id: string | null;
    disposition: "HELD_CUSTOMER_PARENT_CHANGED" | "HELD_DISPUTED_CURRENT_JOB";
    source_cutoff: string;
    source_manifest_sha256: string;
    original_source_manifest_sha256: string;
    source_body_sha256: string;
    active_source_manifest_sha256: string;
    authority: "HCP_SOURCE_BACKED_EARLIER_JOB_VERSION_NOT_CURRENT";
  }>;
  estimates: Array<{
    source_id: string;
    source_customer_id: string;
    number: string | null;
    status: string | null;
    created_at: string | null;
    updated_at: string | null;
    source_location_id: string | null;
    source_location: {
      source_id: string | null;
      address: string | null;
      address_line_2: string | null;
      city: string | null;
      state: string | null;
      postal_code: string | null;
      authority: "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY";
    } | null;
    options: Array<{
      status?: string | null;
      approval_status?: string | null;
      approval_status_updated_at?: string | null;
      source_id: string;
      name: string | null;
      amount_cents: number | null;
      notes?: Array<{
        source_id: string | null;
        content: string;
        authority: "HCP_SOURCE_BACKED_ESTIMATE_OPTION_NOTE";
      }>;
    }>;
    authority: "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY";
  }>;
  earlier_estimate_versions?: Array<{
    source_id: string;
    source_customer_id: string;
    source_cutoff: string;
    original_source_manifest_sha256: string;
    source_body_sha256: string;
    disposition: "EARLIER_CHANGED_VERSION" | "HELD_PARENT_CHANGED";
    estimate?: HcpCustomerSourceHistory["estimates"][number];
  }>;
  earlier_invoice_versions?: Array<{
    source_id: string;
    source_job_id: string;
    source_customer_id: string;
    source_cutoff: string;
    original_source_manifest_sha256: string;
    source_body_sha256: string;
    disposition: "EARLIER_CHANGED_VERSION" | "HELD_PARENT_CHANGED";
    invoice?: HcpCustomerSourceHistory["invoices"][number];
  }>;
  invoices: Array<{
    source_id: string;
    source_job_id: string;
    number: string | null;
    status: string | null;
    amount_cents: number | null;
    balance_cents: number | null;
    invoice_date: string | null;
    service_date: string | null;
    line_items: Array<{
      source_id: string | null;
      source_evidence_identity: string;
      source_invoice_id: string;
      source_job_id: string;
      description: string | null;
      source_amount_cents: number | null;
      invoiced_amount_cents: number | null;
      source_total_cents: number | null;
    }>;
    payments: HcpSourcePayment[];
    refunds: Array<{
      source_invoice_id?: string;
      source_job_id?: string;
      source_payment_id?: string | null;
      tip_cents?: number | null;
      surcharge_cents?: number | null;
      source_id: string | null;
      source_evidence_identity: string;
      status: string;
      amount_cents: number;
      date: string | null;
      payment_method: string | null;
      identity_disposition: "EXACT_PROVIDER_REFUND_ID" | "SOURCE_BACKED_UNLINKED_REFUND";
      aggregation_safe: false;
      authority: "HCP_SOURCE_BACKED_REFUND_EVIDENCE_NOT_ACCOUNTING_POSTING";
    }>;
    authority: "HCP_SOURCE_BACKED_OPERATIONAL_HISTORY";
  }>;
};

export type HcpEarlierCustomerSnapshot = {
  display_name: string;
  addresses: Array<{
    street?: string | null;
    address?: string | null;
    street_line_2?: string | null;
    city?: string | null;
    state?: string | null;
    zip?: string | null;
    postal_code?: string | null;
  }>;
  source_manifest_sha256: string;
  acquisition_cutoff: string;
  authority: "HCP_SOURCE_BACKED_EARLIER_CUSTOMER_SNAPSHOT";
};

export type HcpHistoricalCustomerSearch = {
  contract: "hcp-customer-source-search/v1";
  held_customer_count?: number;
  authority: "HCP_SOURCE_BACKED_HISTORICAL_CUSTOMER";
  mutation_authority: "none";
  query: string;
  location_query?: string;
  items: Array<{
    source_customer_id: string;
    native_customer_id?: string | null;
    native_link_status?: "linked" | "unlinked" | "ambiguous" | "unavailable";
    display_name: string;
    primary_location: string | null;
    customer_number?: string;
    matching_sites?: Array<{ id: string; address: string | null }>;
    matching_reference?: { kind: "job" | "location"; id: string; address: string | null };
    matching_tags?: string[];
    matching_channels?: string[];
    earlier_matching_channels?: string[];
    matching_locations?: Array<{ kind: "customer" | "earlier_snapshot" | "job"; label: string }>;
    authority: "HCP_SOURCE_BACKED_HISTORICAL_CUSTOMER";
    accepted_as_native: false;
    customer_evidence_disposition?: "EXACT_SOURCE_CUSTOMER_PAYLOAD" | "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE";
    earlier_customer_snapshot?: HcpEarlierCustomerSnapshot | null;
  }>;
  match_count: number;
  offset: number;
  limit: number;
  limited: boolean;
  source_manifest_sha256: string;
};
