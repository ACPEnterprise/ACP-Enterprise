import { serviceLocationLabel, serviceLocationsForWork, type CustomerSummary, type DuplicateMatch } from "../../types/customers";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router";

import { useAuth } from "../../auth";
import { useCustomerDetail, useCustomerSearch } from "../../hooks/useCustomers";
import { useCustomerScope } from "../../hooks/useCustomerScope";
import { useCreateServiceRequest } from "../../hooks/useOperations";
import { addCustomerProperty, checkCustomerDuplicates, createCustomer } from "../../api/customers";
import { appointmentDetailPath, jobDetailPath, schedulingReturnPath, withSchedulingReturn } from "../../routing/paths";
import type { JobPriority } from "../../types/jobs";
import type { ServiceRequestCreateInput } from "../../types/operations";
import { schedulingMutationRecovery } from "./schedulingRecovery";
import {
  Alert,
  Button,
  ConfirmationDialog,
  Field,
  Input,
  Select,
  Textarea,
} from "../../ui";

const localInput = (date: Date) => {
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
};
const nextOfficeSlot = (date: Date) => {
  const slot = new Date(date);
  slot.setSeconds(0, 0);
  slot.setMinutes(Math.ceil(slot.getMinutes() / 15) * 15);
  return slot;
};

type BookingRequest = { fingerprint: string; input: ServiceRequestCreateInput };
type BookingProps = { readonly onClose: () => void; readonly returnTo?: string };
const emptyIntake = { name: "", phone: "", email: "", address: "", city: "", state: "", postalCode: "" };

function customerLabel(item?: CustomerSummary) {
  if (!item) return "";
  const name = item.display_name || item.business_name || [item.first_name, item.last_name].filter(Boolean).join(" ");
  return [name, item.customer_number].filter(Boolean).join(" · ");
}

export function BookCustomerWorkPanel(props: BookingProps) {
  const scope = useCustomerScope();
  return <ScopedBooking key={scope} {...props} />;
}

function ScopedBooking({ onClose, returnTo }: BookingProps) {
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  const { activeCompany } = useAuth();
  const create = useCreateServiceRequest();
  const [customerSearch, setCustomerSearch] = useState("");
  const [customerMode, setCustomerMode] = useState<"existing" | "new">("existing");
  const [customerId, setCustomerId] = useState("");
  const customer = useCustomerDetail(customerId || null);
  const [page, setPage] = useState(1);
  const customers = useCustomerSearch({
    query: customerSearch.trim() || undefined, status: "active", record_state: "current",
    sort_by: "display_name", sort_direction: "asc", page, page_size: 25,
  }, customerMode === "existing");
  const [branchId, setBranchId] = useState(
    activeCompany?.default_branch_id ?? activeCompany?.branches[0]?.id ?? "",
  );
  const [locationId, setLocationId] = useState("");
  const [startAt, setStartAt] = useState(() => localInput(nextOfficeSlot(new Date(Date.now() + 60 * 60 * 1000))));
  const [endAt, setEndAt] = useState(() => localInput(nextOfficeSlot(new Date(Date.now() + 3 * 60 * 60 * 1000))));
  const [duration, setDuration] = useState(120);
  const [priority, setPriority] = useState<JobPriority>("normal");
  const [problem, setProblem] = useState("");
  const [confirmation, setConfirmation] = useState<BookingRequest | null>(null);
  const [pendingRequest, setPendingRequest] = useState<BookingRequest | null>(null);
  const [newCustomer, setNewCustomer] = useState(emptyIntake);
  const [intakePending, setIntakePending] = useState(false);
  const [intakeError, setIntakeError] = useState<string | null>(null);
  const [reviewed, setReviewed] = useState<DuplicateMatch[]>([]);
  const [createdCustomer, setCreatedCustomer] = useState<{ id: string; displayName: string } | null>(null);
  const [recentIntake, setRecentIntake] = useState<{ customerId: string; customerName: string; locationId: string; locationLabel: string } | null>(null);
  const confirmIntake = async () => {
    setIntakePending(true);
    setIntakeError(null);
    try {
      const [firstName, ...last] = newCustomer.name.trim().split(/\s+/);
      if (!createdCustomer) {
        const matches = await checkCustomerDuplicates({
          first_name: firstName, last_name: last.join(" "), phone: newCustomer.phone.trim(),
          email: newCustomer.email.trim() || null, address_line_1: newCustomer.address.trim(),
          city: newCustomer.city.trim(), state: newCustomer.state.trim(), postal_code: newCustomer.postalCode.trim(),
        });
        if (!mounted.current) return;
        setReviewed(matches);
        if (matches.some((match) => !reviewed.some((row) => row.id === match.id))) return;
      }
      const created = createdCustomer ? null : await createCustomer({
        reviewed_duplicate_ids: reviewed.map((match) => match.id),
        customer_type: "residential",
        first_name: firstName || null,
        last_name: last.join(" ") || null,
        business_name: null,
        primary_phone: newCustomer.phone.trim(),
        secondary_phone: null,
        email: newCustomer.email.trim() || null,
        preferred_contact_method: newCustomer.email.trim() ? "email" : "phone",
        status: "active",
        source: "csr_dispatch_intake",
        is_vip: false,
        internal_notes: null,
      });
      if (!mounted.current) return;
      const resolvedCustomer = created
        ? { id: created.customer.id, displayName: created.customer.display_name ?? newCustomer.name }
        : createdCustomer;
      if (!resolvedCustomer) throw new Error("Customer identity was not preserved.");
      if (created) {
        setCreatedCustomer(resolvedCustomer);
        setReviewed([]);
      }
      const location = await addCustomerProperty(resolvedCustomer.id, {
        address_line_1: newCustomer.address.trim(),
        address_line_2: null,
        city: newCustomer.city.trim(),
        state: newCustomer.state.trim(),
        postal_code: newCustomer.postalCode.trim(),
        property_type: "unknown",
        gate_access_instructions: null,
        water_shutoff_location: null,
        sewer_septic: "unknown",
        property_notes: null,
        is_primary: true,
      });
      if (!mounted.current) return;
      if (location.customer_id !== resolvedCustomer.id || location.active === false || location.archived_at) {
        throw new Error("Location ownership or availability could not be confirmed.");
      }
      setCustomerId(resolvedCustomer.id);
      setPage(1);
      setCustomerSearch(resolvedCustomer.displayName);
      setLocationId(location.id);
      setRecentIntake({
        customerId: resolvedCustomer.id,
        customerName: resolvedCustomer.displayName,
        locationId: location.id,
        locationLabel: serviceLocationLabel(location) || `${newCustomer.address.trim()}, ${newCustomer.city.trim()}`,
      });
      setCreatedCustomer(null);
      setNewCustomer(emptyIntake);
      setCustomerMode("existing");
    } catch (error) {
      setIntakeError(error instanceof Error ? error.message : "Customer intake failed.");
    } finally {
      setIntakePending(false);
    }
  };

  const selectedCustomer = customers.data?.items.find((item) => item.id === customerId);
  const selectedLabel = customerLabel(customer.data?.id === customerId ? customer.data : undefined)
    || customerLabel(selectedCustomer) || (recentIntake?.customerId === customerId && recentIntake.customerName) || customerId;
  const locations = customer.data?.status === "active" ? serviceLocationsForWork(customer.data, customerId) : [];
  const freshLocation = recentIntake?.customerId === customerId
    && !customer.isError && !customer.data?.archived_at
    && (!customer.data || (customer.data.id === customerId && customer.data.status === "active"))
    && !customer.data?.properties.some((item) => item.id === recentIntake.locationId)
    ? recentIntake : null;
  const selectedLocation = locations.find((item) => item.id === locationId);
  const start = new Date(startAt);
  const end = new Date(endAt);
  const validWindow = !Number.isNaN(start.getTime()) && !Number.isNaN(end.getTime()) && end > start;
  const officeSlotValid = [start, end].every(
    (value) => !Number.isNaN(value.getTime()) && value.getMinutes() % 15 === 0,
  ) && duration >= 15 && duration % 15 === 0;
  const ready = Boolean(
    customerMode === "existing" && !intakePending && !customer.isError && branchId && customerId
    && locationId && (selectedLocation || freshLocation?.locationId === locationId)
    && startAt && endAt && validWindow && officeSlotValid,
  );
  const error = create.error ? schedulingMutationRecovery(create.error, "booking") : null;

  const intent = ready ? {
    branch_id: branchId,
    customer_id: customerId,
    service_location_id: locationId,
    arrival_window_start_at: start.toISOString(),
    arrival_window_end_at: end.toISOString(),
    expected_duration_minutes: duration,
    capacity_units: "1.00",
    job_type_code: null,
    priority,
    customer_reported_problem: problem.trim() || null,
    internal_description: null,
  } satisfies Omit<ServiceRequestCreateInput, "request_id"> : null;
  const fingerprint = JSON.stringify(intent);
  const currentRequest = intent && pendingRequest?.fingerprint === fingerprint ? pendingRequest : null;
  const changedAfterUncertainSave = error?.state === "UNKNOWN_REQUIRES_REFRESH" && pendingRequest && !currentRequest;
  const review = (event: FormEvent) => {
    event.preventDefault();
    if (!intent || create.isPending) return;
    setConfirmation(currentRequest ?? { fingerprint, input: { ...intent, request_id: crypto.randomUUID() } });
  };
  const confirm = () => {
    if (!intent || !confirmation || confirmation.fingerprint !== fingerprint || create.isPending) return;
    setPendingRequest(confirmation);
    create.mutate(confirmation.input, {
      onSuccess: () => { setConfirmation(null); setPendingRequest(null); },
      onError: () => setConfirmation(null),
    });
  };

  return (
    <section className="rounded-xl border border-stroke bg-surface p-4 sm:p-6" aria-labelledby="book-customer-work-heading">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-sm text-action-primary">CSR scheduling</p>
          <h2 id="book-customer-work-heading" className="text-xl font-semibold">Book customer work</h2>
          <p className="mt-1 text-sm text-content-muted">Choose a customer, service location, and arrival window. The appointment and related draft job will be created together.</p>
        </div>
        <Button variant="ghost" onClick={onClose}>Close</Button>
      </div>
      {error && <Alert className="mt-4" variant="danger" title={error.title} action={error.retryLabel && currentRequest ? <Button variant="outline" onClick={() => setConfirmation(currentRequest)} disabled={create.isPending}>{error.retryLabel}</Button> : undefined}><strong>{error.state.replaceAll("_", " ")}</strong> — {error.message}</Alert>}
      {changedAfterUncertainSave && <p className="mt-2 text-sm">
        <Link className="underline" to={`/customers/${encodeURIComponent(pendingRequest.input.customer_id)}`}>
          Check the previous customer’s activity
        </Link> before sending a different request.
      </p>}
      {create.data && (
        <Alert className="mt-4" variant="success" title="Work booked">
          Appointment {create.data.appointment.appointment_number} and draft job {create.data.job.job_number} were saved. Choose Assign in Dispatch when you are ready to select a technician.
          <div className="mt-3 flex flex-wrap gap-3">
            <Link className="font-semibold text-action-primary underline" to={returnTo ? withSchedulingReturn(appointmentDetailPath(create.data.appointment.id), returnTo) : appointmentDetailPath(create.data.appointment.id)}>Open Appointment</Link>
            <Link className="font-semibold text-action-primary underline" to={returnTo ? withSchedulingReturn(jobDetailPath(create.data.job.id), returnTo) : jobDetailPath(create.data.job.id)}>Open Job</Link>
            <Link className="font-semibold text-action-primary underline" to="/dispatch">Assign in Dispatch</Link>
            {returnTo ? <Link className="font-semibold text-action-primary underline" to={schedulingReturnPath(returnTo)}>Return to prior Schedule view</Link> : null}
          </div>
        </Alert>
      )}
      <form className="mt-5 grid gap-4 md:grid-cols-2" onSubmit={review}>
        <div className="flex gap-2 md:col-span-2" aria-label="Customer resolution state">
          <Button type="button" disabled={intakePending || create.isPending} variant={customerMode === "existing" ? "primary" : "outline"} onClick={() => setCustomerMode("existing")}>Existing Customer</Button>
          <Button type="button" disabled={intakePending || create.isPending} variant={customerMode === "new" ? "primary" : "outline"} onClick={() => setCustomerMode("new")}>New Customer intake</Button>
        </div>
        {customerMode === "new" && (
          <section className="grid gap-4 rounded-lg border border-stroke bg-surface-subtle p-4 md:col-span-2 md:grid-cols-2" aria-label="Compact Customer intake">
            <Alert className="md:col-span-2" title="Confirmation required">No Customer or Location is created until you select Confirm Customer and Location.</Alert>
            <fieldset disabled={intakePending || Boolean(createdCustomer)} className="contents" onChange={() => setReviewed([])}>
            <Field label="Customer name" required><Input value={newCustomer.name} onChange={(event) => setNewCustomer((value) => ({ ...value, name: event.target.value }))} /></Field>
            <Field label="Phone" required><Input type="tel" value={newCustomer.phone} onChange={(event) => setNewCustomer((value) => ({ ...value, phone: event.target.value }))} /></Field>
            <Field label="Email"><Input type="email" value={newCustomer.email} onChange={(event) => setNewCustomer((value) => ({ ...value, email: event.target.value }))} /></Field>
            </fieldset>
            <fieldset disabled={intakePending} className="contents" onChange={() => setReviewed([])}>
            <Field label="Service address" required><Input value={newCustomer.address} onChange={(event) => setNewCustomer((value) => ({ ...value, address: event.target.value }))} /></Field>
            <Field label="City" required><Input value={newCustomer.city} onChange={(event) => setNewCustomer((value) => ({ ...value, city: event.target.value }))} /></Field>
            <Field label="State" required><Input value={newCustomer.state} onChange={(event) => setNewCustomer((value) => ({ ...value, state: event.target.value }))} /></Field>
            <Field label="Postal code" required><Input value={newCustomer.postalCode} onChange={(event) => setNewCustomer((value) => ({ ...value, postalCode: event.target.value }))} /></Field>
            </fieldset>
            <div className="flex items-end"><Button type="button" disabled={intakePending || !newCustomer.name.trim() || !newCustomer.phone.trim() || !newCustomer.address.trim() || !newCustomer.city.trim() || !newCustomer.state.trim() || !newCustomer.postalCode.trim()} onClick={() => void confirmIntake()}>{createdCustomer ? "Retry Location" : reviewed.length ? "Create separate Customer and Location" : "Confirm Customer and Location"}</Button></div>
            {intakeError && <Alert className="md:col-span-2" variant="danger" title="Customer intake not saved">{intakeError}</Alert>}
            {reviewed.length > 0 && <Alert className="md:col-span-2" variant="warning" title="Possible duplicate customers">
              {reviewed.map((match) => <p key={match.id}>
                <Link className="underline" to={`/customers/${encodeURIComponent(match.id)}`}>{match.display_name || match.customer_number}</Link> · {match.reasons.join(", ")}
                {match.status === "active" && !match.archived_at && <Button type="button" variant="outline" disabled={intakePending}
                  onClick={() => {
                    setPage(1);
                    setCustomerSearch(match.customer_number || match.display_name || "");
                    setCustomerId(match.id);
                    setLocationId("");
                    setCustomerMode("existing");
                  }}>Use existing customer</Button>}
              </p>)}
              Review these matches before creating a separate customer.
            </Alert>}
          </section>
        )}
        {customerMode === "existing" && <>
        <div>
          <Field label="Find Customer" helperText={customers.isError ? "Customer search is unavailable." : customers.data
            ? `${customers.data.total_count} active customers · page ${page} of ${customers.data.total_pages || 1}` : "Searching…"}>
            <Input value={customerSearch} maxLength={300} placeholder="Name, number, phone, email or address"
              onKeyDown={event => { if (event.key === "Enter") event.preventDefault(); }}
              onChange={event => {
                setPage(1);
                setCustomerSearch(event.target.value);
                setCustomerId("");
                setLocationId("");
              }} />
          </Field>
          <div className="mt-2 flex gap-2">
            <Button type="button" variant="ghost" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous customers</Button>
            <Button type="button" variant="ghost" disabled={!customers.data || page >= customers.data.total_pages}
              onClick={() => setPage(page + 1)}>Next customers</Button>
            {customers.isError && <Button type="button" variant="outline" onClick={() => void customers.refetch()}>Retry search</Button>}
          </div>
        </div>
        <Field label="Customer" required>
          <Select value={customerId} onChange={(event) => { setCustomerId(event.target.value); setLocationId(""); }} required>
            <option value="">Select Customer</option>
            {customerId && !selectedCustomer && <option value={customerId}>{selectedLabel}</option>}
            {customers.data?.items.map(item => <option value={item.id} key={item.id}>{customerLabel(item) || item.id}</option>)}
          </Select>
        </Field>
        <Field label="Service Location" required helperText={customerId && customer.data && !freshLocation && locations.length === 0 ? "This Customer has no authorized Service Locations." : undefined}>
          <Select value={locationId} onChange={(event) => setLocationId(event.target.value)} disabled={!customerId || customer.isLoading} required>
            <option value="">Select Service Location</option>
            {locations.map((item) => <option value={item.id} key={item.id}>{serviceLocationLabel(item)}</option>)}
            {freshLocation && <option value={freshLocation.locationId}>{freshLocation.locationLabel}</option>}
          </Select>
        </Field>
        </>}
        <Field label="Branch" required>
          <Select value={branchId} onChange={(event) => setBranchId(event.target.value)} required>
            <option value="">Select Branch</option>
            {(activeCompany?.branches ?? []).map((item) => <option value={item.id} key={item.id}>{item.name}</option>)}
          </Select>
        </Field>
        <Field label="Arrival window starts" required helperText="Choose a 15-minute office slot."><Input type="datetime-local" step={900} value={startAt} onChange={(event) => setStartAt(event.target.value)} required /></Field>
        <Field label="Arrival window ends" required helperText={startAt && endAt && !validWindow ? "Arrival window must end after it starts." : "Customer-facing arrival window in 15-minute increments; this is separate from expected work duration."}><Input type="datetime-local" step={900} value={endAt} onChange={(event) => setEndAt(event.target.value)} min={startAt || undefined} required /></Field>
        <Field label="Expected duration (minutes)" required><Input type="number" min={15} max={1440} step={15} value={duration} onChange={(event) => setDuration(Number(event.target.value))} required /></Field>
        {!officeSlotValid ? <p className="text-sm text-status-danger md:col-span-2">Choose :00, :15, :30, or :45 and use a 15-minute duration increment.</p> : null}
        <Field label="Priority"><Select value={priority} onChange={(event) => setPriority(event.target.value as JobPriority)}>{["low", "normal", "high", "urgent", "emergency"].map((value) => <option value={value} key={value}>{value}</option>)}</Select></Field>
        <Field label="Customer-reported problem" className="md:col-span-2"><Textarea value={problem} onChange={(event) => setProblem(event.target.value)} /></Field>
        <div className="flex flex-wrap justify-end gap-2 md:col-span-2">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button type="submit" disabled={!ready || create.isPending}>Review booking</Button>
        </div>
      </form>
      {confirmation && confirmation.fingerprint === fingerprint && (
        <ConfirmationDialog
          title="Book this customer work?"
          description={`${changedAfterUncertainSave ? "This is a different request. Check whether the previous appointment was saved to avoid a duplicate. " : ""}${selectedLabel} · ${selectedLocation ? serviceLocationLabel(selectedLocation) : freshLocation?.locationLabel} · ${start.toLocaleString()}–${end.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}. No technician will be assigned automatically.`}
          confirmLabel="Confirm booking"
          pending={create.isPending}
          onConfirm={confirm}
          onCancel={() => setConfirmation(null)}
        />
      )}
    </section>
  );
}
