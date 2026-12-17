import { DuplicateComparison } from "./DuplicateComparison";
import { useState, type FormEvent } from "react";
import { Link } from "react-router";
import { customerReviewPath } from "../../routing/paths";
import { AlertTriangle, Search } from "lucide-react";

import { getOperatorApiError } from "../../api/errors";
import {
  normalizeCustomerSource,
  validCustomerEmail,
  validCustomerPhone,
  type CustomerDetail,
  type CustomerInput,
  type CustomerIntakeInput,
  type DuplicateMatch,
} from "../../types/customers";

const inputClass =
  "mt-1 min-h-11 w-full rounded-lg border border-stroke-strong bg-surface px-3 py-2 text-sm text-content outline-none focus:border-action-primary focus-visible:ring-2 focus-visible:ring-focus";
const labelClass = "text-sm font-medium text-content-secondary";

const emptyCustomer: CustomerInput = {
  customer_type: "individual",
  first_name: "",
  last_name: "",
  business_name: "",
  primary_phone: "",
  secondary_phone: "",
  email: "",
  preferred_contact_method: "phone",
  status: "active",
  source: "unknown",
  is_vip: false,
  internal_notes: "",
};

function editableCustomer(customer?: CustomerDetail): CustomerInput {
  if (!customer) return emptyCustomer;
  return {
    customer_type: customer.customer_type,
    first_name: customer.first_name ?? "",
    last_name: customer.last_name ?? "",
    business_name: customer.business_name ?? "",
    primary_phone: customer.primary_phone,
    secondary_phone: customer.secondary_phone ?? "",
    email: customer.email ?? "",
    preferred_contact_method: customer.preferred_contact_method,
    status: customer.status,
    source: normalizeCustomerSource(customer.source),
    is_vip: customer.is_vip,
    internal_notes: customer.internal_notes ?? "",
  };
}

function nullable(value: string | null): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

interface CustomerFormProps {
  rosterKey?: string;
  customer?: CustomerDetail;
  duplicateWarnings?: DuplicateMatch[];
  isSaving: boolean;
  saveDisabled?: boolean;
  isCheckingDuplicates?: boolean;
  error?: unknown;
  onIdentityChange?: () => void;
  onCheckDuplicates?: (input: CustomerIntakeInput) => void;
  onSubmit: (input: CustomerIntakeInput) => void;
  onCancel: () => void;
}

export function CustomerForm({
  rosterKey,
  customer,
  duplicateWarnings = [],
  isSaving,
  saveDisabled,
  isCheckingDuplicates = false,
  error,
  onIdentityChange,
  onCheckDuplicates,
  onSubmit,
  onCancel,
}: CustomerFormProps) {
  const [form, setForm] = useState<CustomerInput>(() =>
    editableCustomer(customer),
  );
  const [includeSite, setIncludeSite] = useState(false);
  const [site, setSite] = useState({ nickname: "", address: "", address_line_2: "", city: "", state: "", postal_code: "", country: "US" });
  const [validationError, setValidationError] = useState<string | null>(null);

  const update = <Key extends keyof CustomerInput>(
    key: Key,
    value: CustomerInput[Key],
  ) => {
    onIdentityChange?.();
    setForm((current) => ({ ...current, [key]: value }));
  };

  const residential = form.customer_type === "individual" || form.customer_type === "residential";
  const identityRequired = !customer || form.customer_type !== customer.customer_type;
  const changed = (key: keyof CustomerInput) => !customer || (form[key] ?? "") !== (customer[key] ?? "");
  const checkEmail = changed("email") || (changed("preferred_contact_method") && form.preferred_contact_method === "email");
  const checkPrimary = changed("primary_phone") || (changed("preferred_contact_method") && form.preferred_contact_method !== "email");
  const validate = () => {
    if (identityRequired && residential && (!form.first_name?.trim() || !form.last_name?.trim())) {
      return "Individual customers require first and last name.";
    }
    if (identityRequired && !residential && !form.business_name?.trim()) {
      return "Business customers require a business name.";
    }
    if (checkPrimary && !form.primary_phone.trim()) return "Primary phone is required.";
    if (checkPrimary && !validCustomerPhone(form.primary_phone)) return "Enter 7 to 15 digits for the primary phone.";
    if (changed("secondary_phone") && form.secondary_phone?.trim() && !validCustomerPhone(form.secondary_phone)) {
      return "Enter 7 to 15 digits for the secondary phone.";
    }
    if (checkEmail && form.preferred_contact_method === "email" && !form.email?.trim()) {
      return "Email is required when email is preferred.";
    }
    if (checkEmail && form.email?.trim() && !validCustomerEmail(form.email)) return "Enter a valid email address.";
    if (includeSite && (!site.address.trim() || !site.city.trim() || !site.state.trim()
      || !site.postal_code.trim() || !/^[a-z]{2}$/i.test(site.country))) {
      return "Enter a complete service address and two-letter country code.";
    }
    return null;
  };

  // Preserve untouched text exactly so a partial edit cannot become a repair
  // of a legacy value, or overwrite a concurrently corrected channel.
  const text = (key: "first_name" | "last_name" | "business_name" | "secondary_phone" | "email" | "internal_notes") =>
    customer && !changed(key) ? customer[key] : nullable(form[key]);
  const normalizedInput = (): CustomerIntakeInput => ({
    ...(includeSite ? { initial_location: {
      address: site.address.trim(), address_line_2: nullable(site.address_line_2),
      city: site.city.trim(), state: site.state.trim(), postal_code: site.postal_code.trim(),
      country: site.country.toUpperCase(), nickname: nullable(site.nickname),
    } } : {}),
    ...form,
    first_name: text("first_name"),
    last_name: text("last_name"),
    business_name: text("business_name"),
    secondary_phone: text("secondary_phone"),
    email: text("email"),
    internal_notes: text("internal_notes"),
    primary_phone: changed("primary_phone") ? form.primary_phone.trim() : form.primary_phone,
    source: normalizeCustomerSource(form.source),
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (saveDisabled || isSaving || isCheckingDuplicates) return;
    const message = validate();
    setValidationError(message);
    if (!message) onSubmit(normalizedInput());
  };

  return (
    <form noValidate={!checkEmail} onSubmit={submit}>
      <fieldset disabled={isSaving || isCheckingDuplicates} className="min-w-0 space-y-6">
      <div className="grid gap-4 md:grid-cols-2">
        <label className={labelClass}>
          Customer type
          <select
            className={inputClass}
            value={form.customer_type}
            onChange={(event) =>
              update("customer_type", event.target.value as CustomerInput["customer_type"])
            }
          >
            <option value="individual">Individual</option>
            <option value="business">Business</option>
            <option value="residential">Residential</option>
            <option value="commercial">Commercial</option>
            <option value="municipal">Municipal</option>
            <option value="hoa">HOA</option>
            <option value="property_management">Property management</option>
          </select>
        </label>
        <label className={labelClass}>
          Business name
          <input
            className={inputClass}
            value={form.business_name ?? ""}
            onChange={(event) => update("business_name", event.target.value)}
            required={identityRequired && !residential}
            maxLength={200}
          />
        </label>
        <label className={labelClass}>
          First name
          <input
            className={inputClass}
            value={form.first_name ?? ""}
            onChange={(event) => update("first_name", event.target.value)}
            required={identityRequired && residential}
            maxLength={100}
          />
        </label>
        <label className={labelClass}>
          Last name
          <input
            className={inputClass}
            value={form.last_name ?? ""}
            onChange={(event) => update("last_name", event.target.value)}
            required={identityRequired && residential}
            maxLength={100}
          />
        </label>
        <label className={labelClass}>
          Primary phone
          <input
            className={inputClass}
            type="tel"
            value={form.primary_phone}
            onChange={(event) => update("primary_phone", event.target.value)}
            required={checkPrimary}
            maxLength={30}
          />
        </label>
        <label className={labelClass}>
          Secondary phone
          <input
            className={inputClass}
            type="tel"
            value={form.secondary_phone ?? ""}
            onChange={(event) => update("secondary_phone", event.target.value)}
            maxLength={30}
          />
        </label>
        <label className={labelClass}>
          Email
          <input
            className={inputClass}
            type="email"
            value={form.email ?? ""}
            onChange={(event) => update("email", event.target.value)}
            required={checkEmail && form.preferred_contact_method === "email"}
            maxLength={320}
          />
        </label>
        <label className={labelClass}>
          Preferred contact
          <select
            className={inputClass}
            value={form.preferred_contact_method}
            onChange={(event) =>
              update(
                "preferred_contact_method",
                event.target.value as CustomerInput["preferred_contact_method"],
              )
            }
          >
            <option value="phone">Phone</option>
            <option value="sms">SMS</option>
            <option value="email">Email</option>
          </select>
        </label>
        <label className={labelClass}>
          Status
          <select
            className={inputClass}
            value={form.status}
            onChange={(event) =>
              update("status", event.target.value as CustomerInput["status"])
            }
          >
            <option value="prospect">Prospect</option>
            <option value="active">Active</option>
            <option value="inactive">Inactive</option>
          </select>
        </label>
      </div>

      <label className={`${labelClass} block`}>
        Notes for your team
        <textarea
          className={`${inputClass} min-h-24`}
          value={form.internal_notes ?? ""}
          onChange={(event) => update("internal_notes", event.target.value)}
          maxLength={4000}
        />
      </label>

      <label className="flex min-h-11 items-center gap-3 text-sm text-content-secondary">
        <input
          type="checkbox"
          checked={form.is_vip}
          onChange={(event) => update("is_vip", event.target.checked)}
          className="h-5 w-5 rounded border-stroke-strong"
        />
        VIP customer
      </label>

      {!customer && <div className="space-y-3">
        <label className="flex min-h-11 items-center gap-3 text-sm">
          <input type="checkbox" checked={includeSite} className="h-5 w-5"
            onChange={event => { onIdentityChange?.(); setIncludeSite(event.target.checked); }} />
          Add a primary service location
        </label>
        {includeSite && <fieldset className="grid gap-3 sm:grid-cols-2">
          {([
            ["nickname", "Location nickname", 150], ["address", "Service address", 200],
            ["address_line_2", "Unit or suite", 200], ["city", "City", 100],
            ["state", "State or province", 100], ["postal_code", "Postal code", 20], ["country", "Country code", 2],
          ] as const).map(([field, label, limit]) => <label className={labelClass} key={field}>
            {label}
            <input className={inputClass} maxLength={limit} required={field !== "nickname" && field !== "address_line_2"}
              value={site[field]} onChange={event => {
                onIdentityChange?.();
                setSite({ ...site, [field]: event.target.value });
              }} />
          </label>)}
        </fieldset>}
      </div>}

      {duplicateWarnings.length > 0 && (
        <div className="rounded-xl border border-amber-700 bg-amber-950/40 p-4">
          <div className="flex items-center gap-2 font-semibold text-amber-300">
            <AlertTriangle size={18} /> Possible duplicate customers
          </div>
          <ul className="mt-3 space-y-2 text-sm text-amber-100">
            {duplicateWarnings.map((match) => (
              <li key={match.id}>
                <Link state={rosterKey ? { rosterKey } : undefined} className="underline" to={customerReviewPath(match)}>{match.display_name || match.business_name || `${match.first_name ?? ""} ${match.last_name ?? ""}`.trim()}</Link> · {match.customer_number}{match.archived_at ? " · Archived" : ""} ({match.reasons.join(", ").replaceAll("_", " ")})
                <DuplicateComparison match={match} />
              </li>
            ))}
          </ul>
          <p className="mt-3 text-xs text-amber-300">
            Compare records here to keep your draft. Opening a customer link leaves this form. Restore archived customers from the directory.
          </p>
        </div>
      )}

      {(validationError || Boolean(error)) && (
        <div className="rounded-lg border border-red-900 bg-red-950/40 p-3 text-sm text-red-300">
          {validationError ?? getOperatorApiError(error, "Customer").message}
        </div>
      )}

      <div className="grid gap-3 sm:flex sm:flex-wrap sm:justify-end">
        <button
          type="button"
          onClick={onCancel}
          className="min-h-11 rounded-lg border border-stroke-strong px-4 py-2 text-sm text-content-secondary"
        >
          Cancel
        </button>
        {!customer && onCheckDuplicates && (
          <button
            type="button"
            disabled={isCheckingDuplicates}
            onClick={() => {
              const message = validate();
              setValidationError(message);
              if (!message) onCheckDuplicates(normalizedInput());
            }}
            className="flex min-h-11 items-center justify-center gap-2 rounded-lg border border-action-primary px-4 py-2 text-sm text-action-primary disabled:opacity-50"
          >
            <Search size={16} />
            {isCheckingDuplicates ? "Checking…" : "Check duplicates"}
          </button>
        )}
        <button
          type="submit"
          disabled={saveDisabled || isSaving}
          className="min-h-11 rounded-lg bg-action-primary px-5 py-2 text-sm font-semibold text-content-inverse disabled:opacity-50"
        >
          {isSaving ? "Saving…" : customer ? "Save customer" : duplicateWarnings.length ? "Create separate customer" : "Create customer"}
        </button>
      </div>
      </fieldset>
    </form>
  );
}
