import { useState, type FormEvent } from "react";

import { validCustomerEmail, validCustomerPhone, type CustomerContact, type CustomerContactInput } from "../../types/customers";

const inputClass = "mt-1 min-h-11 w-full rounded-lg border border-stroke-strong bg-surface px-3 py-2 text-sm text-content outline-none focus:border-action-primary";

interface ContactFormProps {
  contact?: CustomerContact;
  isSaving: boolean;
  saveDisabled?: boolean;
  onSubmit: (input: CustomerContactInput) => void;
  onCancel: () => void;
}
export function ContactForm({ contact, isSaving, saveDisabled, onSubmit, onCancel }: ContactFormProps) {
  const [form, setForm] = useState<CustomerContactInput>(() => ({
    first_name: contact?.first_name ?? "",
    last_name: contact?.last_name ?? "",
    title: contact?.title ?? "",
    notes: contact?.notes ?? "",
    relationship_or_role: contact?.relationship_or_role ?? "",
    office_phone: contact?.office_phone ?? "",
    phone: contact?.phone ?? "",
    email: contact?.email ?? "",
    active: contact?.active ?? true,
    is_preferred: contact?.active !== false && Boolean(contact?.is_preferred),
    can_approve_work: contact?.can_approve_work ?? false,
  }));
  const [error, setError] = useState<string | null>(null);
  const update = <Key extends keyof CustomerContactInput>(key: Key, value: CustomerContactInput[Key]) => setForm((current) => ({ ...current, [key]: value }));
  const validateAll = !contact || (contact.active === false && form.active === true)
    || (!contact.is_preferred && form.is_preferred) || (!contact.can_approve_work && form.can_approve_work);
  const changed = (key: keyof CustomerContactInput) => (form[key] ?? "") !== (contact?.[key] ?? "");
  const validate = (key: keyof CustomerContactInput) => validateAll || changed(key);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (saveDisabled || isSaving) return;
    if ((validate("first_name") && !form.first_name.trim()) || (validate("last_name") && !form.last_name?.trim())) {
      setError("Enter the contact’s first and last name.");
      return;
    }
    if (form.active && (validateAll || changed("phone") || changed("office_phone") || changed("email"))
      && !form.phone?.trim() && !form.office_phone?.trim() && !form.email?.trim()) {
      setError("A contact requires a phone number or email address.");
      return;
    }
    for (const field of ["phone", "office_phone"] as const) {
      const phone = form[field];
      if (validate(field) && phone?.trim() && !validCustomerPhone(phone)) {
        setError("Enter 7 to 15 digits for each phone number.");
        return;
      }
    }
    if (validate("email") && form.email?.trim() && !validCustomerEmail(form.email)) {
      setError("Enter a valid email address.");
      return;
    }
    setError(null);
    const text = (field: "title" | "notes" | "last_name" | "office_phone" | "relationship_or_role" | "phone" | "email") =>
      contact && !changed(field) ? contact[field] ?? null : form[field]?.trim() || null;
    onSubmit({
      ...form, first_name: changed("first_name") ? form.first_name.trim() : form.first_name,
      last_name: text("last_name"), title: text("title"), notes: text("notes"),
      office_phone: text("office_phone"), relationship_or_role: text("relationship_or_role"),
      phone: text("phone"), email: text("email"),
    });
  };
  return (
    <form noValidate={!validate("email")} onSubmit={submit} className="mt-4 rounded-xl border border-stroke bg-surface-subtle p-4">
      <div className="grid gap-4 md:grid-cols-2">
        <label className="text-sm text-content-secondary">First name<input maxLength={100} className={inputClass} required={validate("first_name")} value={form.first_name} onChange={(event) => update("first_name", event.target.value)} /></label>
        <label className="text-sm text-content-secondary">Last name<input maxLength={100} className={inputClass} required={validate("last_name")} value={form.last_name ?? ""} onChange={(event) => update("last_name", event.target.value)} /></label>
        <label className="text-sm text-content-secondary">Job title<input className={inputClass} maxLength={150} value={form.title ?? ""} onChange={event => update("title", event.target.value)} /></label>
        <label className="text-sm text-content-secondary">Relationship or role<input maxLength={100} className={inputClass} value={form.relationship_or_role ?? ""} onChange={(event) => update("relationship_or_role", event.target.value)} /></label>
        <label className="text-sm text-content-secondary">Office phone<input maxLength={30} className={inputClass} type="tel" value={form.office_phone ?? ""} onChange={(event) => update("office_phone", event.target.value)} /></label>
        <label className="text-sm text-content-secondary">Mobile phone<input maxLength={30} className={inputClass} type="tel" value={form.phone ?? ""} onChange={(event) => update("phone", event.target.value)} /></label>
        <label className="text-sm text-content-secondary md:col-span-2">Email<input maxLength={320} className={inputClass} type="email" value={form.email ?? ""} onChange={(event) => update("email", event.target.value)} /></label>
        <label className="text-sm text-content-secondary md:col-span-2">Contact notes<textarea className={inputClass} maxLength={4000} rows={3} value={form.notes ?? ""} onChange={event => update("notes", event.target.value)} /></label>
      </div>
      <div className="mt-4 grid gap-2 text-sm text-content-secondary sm:grid-cols-2">
      {contact && <label className="flex min-h-11 items-center gap-2 text-sm text-content-secondary">
        <input type="checkbox" checked={form.active !== false} onChange={(event) => {
          const active = event.target.checked;
          setForm((current) => ({ ...current, active, is_preferred: active && current.is_preferred }));
        }} /> Active contact
      </label>}
        <label className="flex min-h-11 items-center gap-2"><input className="h-5 w-5" type="checkbox" disabled={form.active === false} checked={form.is_preferred} onChange={(event) => update("is_preferred", event.target.checked)} /> Preferred contact</label>
        <label className="flex min-h-11 items-center gap-2"><input className="h-5 w-5" type="checkbox" checked={form.can_approve_work} onChange={(event) => update("can_approve_work", event.target.checked)} /> Authorized to approve work</label>
      </div>
      {error && <p role="alert" className="mt-3 text-sm text-red-300">{error}</p>}
      <div className="mt-4 grid gap-3 sm:flex sm:justify-end"><button type="button" onClick={onCancel} className="min-h-11 rounded-lg border border-stroke-strong px-3 py-2 text-sm">Cancel</button><button disabled={saveDisabled || isSaving} className="min-h-11 rounded-lg bg-action-primary px-4 py-2 text-sm font-semibold text-content-inverse disabled:opacity-50">{isSaving ? "Saving…" : "Save contact"}</button></div>
    </form>
  );
}
