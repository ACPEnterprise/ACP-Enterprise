import { useState, type FormEvent } from "react";

import type {
  CustomerProperty,
  CustomerPropertyInput,
} from "../../types/customers";

const inputClass =
  "mt-1 min-h-11 w-full rounded-lg border border-stroke-strong bg-surface px-3 py-2 text-sm text-content outline-none focus:border-action-primary";

interface PropertyFormProps {
  property?: CustomerProperty;
  isSaving: boolean;
  saveDisabled?: boolean;
  onSubmit: (input: CustomerPropertyInput) => void;
  onCancel: () => void;
}
export function PropertyForm({ property, isSaving, saveDisabled, onSubmit, onCancel }: PropertyFormProps) {
  const [form, setForm] = useState<CustomerPropertyInput>(() => ({
    nickname: property?.nickname ?? "",
    gate_code: property?.gate_code ?? "",
    address_line_1: property?.address_line_1 ?? "",
    address_line_2: property?.address_line_2 ?? "",
    city: property?.city ?? "",
    country: property ? property.country : "US",
    state: property?.state ?? "",
    postal_code: property?.postal_code ?? "",
    property_type: property?.property_type ?? "unknown",
    gate_access_instructions: property?.gate_access_instructions ?? "",
    water_shutoff_location: property?.water_shutoff_location ?? "",
    sewer_septic: property ? property.sewer_septic : "unknown",
    property_notes: property?.property_notes ?? "",
    active: property?.active ?? true,
    is_primary: property?.active !== false && Boolean(property?.is_primary),
  }));
  const update = <Key extends keyof CustomerPropertyInput>(
    key: Key,
    value: CustomerPropertyInput[Key],
  ) => setForm((current) => ({ ...current, [key]: value }));

  const needsAddress = !property || (property.active === false && form.active === true)
    || (!property.is_primary && form.is_primary);
  const required = (field: "address_line_1" | "city" | "state" | "postal_code" | "country") =>
    needsAddress || form[field] !== property?.[field];

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (saveDisabled || isSaving) return;
    const data = new FormData(event.currentTarget);
    const coordinate = (name: string, original?: number | null) => {
      const value = data.get(name);
      return value ? Number(value) : original === undefined ? undefined : null;
    };
    const text = (field: "nickname" | "gate_code" | "address_line_2" | "gate_access_instructions"
      | "water_shutoff_location" | "property_notes") => {
      const value = form[field];
      if (property && value === (property[field] ?? "")) return property[field] ?? null;
      return value?.trim() || null;
    };
    onSubmit({
      ...form,
      gps_latitude: coordinate("latitude", property?.gps_latitude),
      gps_longitude: coordinate("longitude", property?.gps_longitude),
      nickname: text("nickname"),
      gate_code: text("gate_code"),
      address_line_2: text("address_line_2"),
      gate_access_instructions: text("gate_access_instructions"),
      water_shutoff_location: text("water_shutoff_location"),
      property_notes: text("property_notes"),
    });
  };

  return (
    <form onSubmit={submit} className="mt-4 rounded-xl border border-stroke bg-surface-subtle p-4">
      <div className="grid gap-4 md:grid-cols-2">
        <label className="text-sm text-content-secondary md:col-span-2">
          Location nickname
          <input className={inputClass} maxLength={150} value={form.nickname ?? ""} onChange={event => update("nickname", event.target.value)} />
        </label>
        <label className="text-sm text-content-secondary md:col-span-2">
          Address line 1
          <input className={inputClass} required={required("address_line_1")} maxLength={200} value={form.address_line_1} onChange={(event) => update("address_line_1", event.target.value)} />
        </label>
        <label className="text-sm text-content-secondary md:col-span-2">
          Address line 2
          <input className={inputClass} maxLength={200} value={form.address_line_2 ?? ""} onChange={(event) => update("address_line_2", event.target.value)} />
        </label>
        <label className="text-sm text-content-secondary">City<input className={inputClass} required={required("city")} maxLength={100} value={form.city} onChange={(event) => update("city", event.target.value)} /></label>
        <div className="grid grid-cols-2 gap-3">
          <label className="text-sm text-content-secondary">State<input className={inputClass} required={required("state")} maxLength={100} value={form.state} onChange={(event) => update("state", event.target.value.toUpperCase())} /></label>
          <label className="text-sm text-content-secondary">ZIP<input className={inputClass} required={required("postal_code")} maxLength={20} value={form.postal_code} onChange={(event) => update("postal_code", event.target.value)} /></label>
        </div>
        <label className="text-sm text-content-secondary">Country code
          <input className={inputClass} required={required("country") && form.country !== undefined}
            pattern={required("country") ? "[A-Za-z]{2}" : undefined} maxLength={2}
            placeholder="US" value={form.country ?? ""} onChange={event => update("country", event.target.value.toUpperCase())} />
        </label>
        <div className="grid grid-cols-2 gap-3">
          <label className="text-sm text-content-secondary">Latitude
            <input className={inputClass} name="latitude" type="number" min={-90} max={90} step="0.000001"
              defaultValue={property?.gps_latitude ?? ""} />
          </label>
          <label className="text-sm text-content-secondary">Longitude
            <input className={inputClass} name="longitude" type="number" min={-180} max={180} step="0.000001"
              defaultValue={property?.gps_longitude ?? ""} />
          </label>
        </div>
        <label className="text-sm text-content-secondary">Property type
          <select className={inputClass} value={form.property_type} onChange={(event) => update("property_type", event.target.value as CustomerPropertyInput["property_type"])}>
            <option value="unknown">Unknown</option><option value="single_family">Single family</option><option value="multi_family">Multi-family</option><option value="commercial">Commercial</option><option value="condo">Condo</option><option value="townhome">Townhome</option><option value="mobile_home">Mobile home</option><option value="other">Other</option>
          </select>
        </label>
        <label className="text-sm text-content-secondary">Waste system
          <select className={inputClass} value={form.sewer_septic ?? ""} onChange={(event) => update("sewer_septic", event.target.value as CustomerPropertyInput["sewer_septic"])}>
            {form.sewer_septic == null && <option value="" disabled>Keep existing classification for review</option>}
            <option value="unknown">Unknown</option><option value="sewer">Sewer</option><option value="septic">Septic</option>
          </select>
        </label>
        <label className="text-sm text-content-secondary">Gate code
          <input className={inputClass} maxLength={200} autoComplete="off" value={form.gate_code ?? ""} onChange={event => update("gate_code", event.target.value)} />
        </label>
        <label className="text-sm text-content-secondary md:col-span-2">Gate or access instructions<textarea className={inputClass} value={form.gate_access_instructions ?? ""} onChange={(event) => update("gate_access_instructions", event.target.value)} /></label>
        <label className="text-sm text-content-secondary">Water shutoff location<textarea className={inputClass} value={form.water_shutoff_location ?? ""} onChange={(event) => update("water_shutoff_location", event.target.value)} /></label>
        <label className="text-sm text-content-secondary">Property notes<textarea className={inputClass} value={form.property_notes ?? ""} onChange={(event) => update("property_notes", event.target.value)} /></label>
      </div>
      {property && <label className="flex min-h-11 items-center gap-2 text-sm text-content-secondary">
        <input type="checkbox" checked={form.active !== false} onChange={(event) => {
          const active = event.target.checked;
          setForm((current) => ({ ...current, active, is_primary: active && current.is_primary }));
        }} /> Active service location
      </label>}
      <label className="mt-4 flex min-h-11 items-center gap-2 text-sm text-content-secondary"><input className="h-5 w-5" type="checkbox" disabled={form.active === false} checked={form.is_primary} onChange={(event) => update("is_primary", event.target.checked)} /> Primary property</label>
      <div className="mt-4 grid gap-3 sm:flex sm:justify-end"><button type="button" onClick={onCancel} className="min-h-11 rounded-lg border border-stroke-strong px-3 py-2 text-sm">Cancel</button><button disabled={saveDisabled || isSaving} className="min-h-11 rounded-lg bg-action-primary px-4 py-2 text-sm font-semibold text-content-inverse disabled:opacity-50">{isSaving ? "Saving…" : "Save property"}</button></div>
    </form>
  );
}
