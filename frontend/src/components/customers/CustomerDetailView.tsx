import axios from "axios";
import { CustomerLifecycleDialog } from "./CustomerLifecycleDialog";
import { DuplicateComparison } from "./DuplicateComparison";
import { LocationWorkHistory } from "./LocationWorkHistory";
import { useRef, useState, type FormEvent } from "react";
import { ArrowLeft, Edit3, MapPin, Plus, RotateCcw, Star, UserRound } from "lucide-react";
import { customerReviewPath, customerLocationPath, customerLocationFilesPath } from "../../routing/paths";
import { Link, useInRouterContext } from "react-router";

import { getApiErrorMessage, getOperatorApiError } from "../../api/errors";
import { useCustomerScope } from "../../hooks/useCustomerScope";
import { useHasPermission } from "../../auth";
import { useCustomerConsents, useCustomerDetail, useCustomerMutations, useCustomerTimeline } from "../../hooks/useCustomers";
import {
  formatCustomerSource,
  repeatedPhoneDigits,
  validCustomerEmail,
  validCustomerPhone,
  serviceLocationsForWork,
  type CustomerDetail,
  type CustomerInput,
  type CustomerContactInput,
  type CustomerPropertyInput,
  type CustomerContact,
  type CustomerProperty,
  type DuplicateMatch,
} from "../../types/customers";
import {
  Alert,
  Button,
  Card,
  ConfirmationDialog,
  Textarea,
} from "../../ui";
import { CustomerNoteHistory } from "./CustomerNoteHistory";
import { ContactForm } from "./ContactForm";
import { CustomerCommunicationHistory } from "./CustomerCommunicationHistory";
import { CustomerOperationsPanel } from "./CustomerOperationsPanel";
import { CustomerFiles } from "./CustomerFiles";
import { CustomerForm } from "./CustomerForm";
import { PropertyForm } from "./PropertyForm";

interface CustomerDetailViewProps {
  customerId: string;
  locationId?: string;
  contactId?: string;
  noteId?: string;
  focusContext?: boolean;
  fileId?: string;
  archivedFile?: boolean;
  filesLocationId?: string;
  routeKey?: string;
  rosterKey?: string;
  onBack: () => void;
}

function displayName(customer: {
  display_name?: string;
  first_name: string | null;
  last_name: string | null;
  business_name: string | null;
}) {
  return customer.display_name || customer.business_name || `${customer.first_name ?? ""} ${customer.last_name ?? ""}`.trim();
}

function changedFields<T extends object>(original: T, input: T): Partial<T> {
  const changes: Partial<T> = {};
  for (const key of Object.keys(input) as (keyof T)[]) {
    if (input[key] !== original[key]) changes[key] = input[key];
  }
  return changes;
}

export function CustomerDetailView(props: CustomerDetailViewProps) {
  const scope = useCustomerScope();
  const canManage = useHasPermission("COMPANY_CUSTOMER_MANAGE");
  return <CustomerRecord key={JSON.stringify([scope, props.customerId, canManage])} {...props} />;
}

function CopyRecordId({ kind, id }: { kind: "customer" | "location" | "contact"; id: string }) {
  const [result, setResult] = useState<"copied" | "manual">();
  async function copy() {
    try {
      await navigator.clipboard.writeText(id);
      setResult("copied");
    } catch {
      setResult("manual");
    }
  }
  return <div className="flex flex-wrap items-center gap-2 text-xs">
    <button type="button" className="min-h-10 text-action-primary underline" onClick={copy}>
      Copy {kind} ID
    </button>
    {result === "copied" && <span role="status">ID copied</span>}
    {result === "manual" && <label className="min-w-0 text-content-secondary">
      Select and copy the {kind} ID
      <input className="block w-full rounded border border-stroke bg-surface p-2" readOnly value={id}
        onFocus={event => event.currentTarget.select()} />
    </label>}
  </div>;
}

function focusRecord(element: HTMLElement | null) {
  if (!element) return;
  element.focus({ preventScroll: true });
  element.scrollIntoView?.({ block: "center" });
}

function CustomerRecord(props: CustomerDetailViewProps) {
  const { customerId, onBack } = props;
  const detail = useCustomerDetail(customerId);
  // Only retain the exact response already shown in this mounted authorization scope.
  // A fresh mount, terminal error or ownership failure must never revive cached data.
  const [verified, setVerified] = useState<CustomerDetail>();
  const status = axios.isAxiosError(detail.error) ? detail.error.response?.status : undefined;
  const transient = axios.isAxiosError(detail.error) && (
    !detail.error.response || status === 408 || status === 429 || (status !== undefined && status >= 500 && status < 600)
  );
  const stale = detail.isRefetchError && transient && !!verified && verified === detail.data;
  const visible = !detail.isLoading && (!detail.isError || stale) && detail.data?.id === customerId
    ? detail.data : undefined;
  if (visible !== verified) setVerified(visible);

  if (detail.isLoading) {
    return <Card className="p-ui-5 text-content-muted">Loading customer…</Card>;
  }
  if ((detail.isError && !stale) || !detail.data) {
    const error = getOperatorApiError(detail.error, "customer");
    return (
      <Alert
        variant="danger"
        title={error.title}
        action={error.retryable ? <Button type="button" variant="outline" onClick={() => void detail.refetch()}>Retry</Button> : undefined}
      >
        {error.message}
        {(detail.error as { response?: { status?: number } })?.response?.status === 404 &&
          /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(customerId) &&
          <Link className="mt-3 block underline" to={`/customers?reviewCustomer=${encodeURIComponent(customerId)}`}>
            Check current and archived customers for this ID
          </Link>}
        <Button type="button" variant="ghost" onClick={onBack} className="mt-ui-4">Return to customer list</Button>
      </Alert>
    );
  }

  const customer = detail.data;
  if (customer.id !== customerId) {
    return <Alert variant="danger">The returned record does not match the requested customer.</Alert>;
  }
  return <CustomerWorkspace {...props} customer={customer} stale={stale} detail={detail} />;
}

function CustomerWorkspace({ customerId, locationId, contactId, noteId, focusContext, fileId, archivedFile, filesLocationId, routeKey = "", rosterKey, onBack,
  customer, stale, detail }: CustomerDetailViewProps & {
    customer: CustomerDetail;
    stale: boolean;
    detail: ReturnType<typeof useCustomerDetail>;
  }) {
  const canManage = useHasPermission("COMPANY_CUSTOMER_MANAGE");
  const routed = useInRouterContext();
  const canReadJobs = useHasPermission("COMPANY_JOB_READ");
  const canManageJobs = useHasPermission("COMPANY_JOB_MANAGE");
  const canManageEstimates = useHasPermission("COMPANY_ESTIMATE_MANAGE");
  const mutations = useCustomerMutations(customerId);
  const consents = useCustomerConsents(customerId);
  const [timelinePage, setTimelinePage] = useState(1);
  const [timelineFilter, setTimelineFilter] = useState("");
  const record = useRef<HTMLDivElement>(null);
  function showActivity(filter: string) {
    setTimelineFilter(filter);
    setTimelinePage(1);
    focusRecord(record.current?.querySelector<HTMLElement>("[data-customer-activity]") ?? null);
  }
  const timeline = useCustomerTimeline(customerId, timelinePage, 25, timelineFilter);
  const canReadCommunications = useHasPermission("COMPANY_COMMUNICATIONS_READ");
  const [editingCustomer, setEditingCustomer] = useState<typeof detail.data>();
  const [review, setReview] = useState<{
    label: string;
    fields: { name: string; current: string; proposed: string }[];
    apply: () => void;
  }>();
  const [editingProperty, setEditingProperty] = useState<CustomerProperty | "new" | null>(null);
  const [editingContact, setEditingContact] = useState<CustomerContact | "new" | null>(null);
  const [noteBody, setNoteBody] = useState("");
  const [savedNote, setSavedNote] = useState<{ route: string; id: string }>();
  const selectedNote = savedNote?.route === routeKey ? savedNote.id : noteId;
  const [actionError, setActionError] = useState<unknown>(null);
  const [visibilityAction, setVisibilityAction] = useState<"archive" | "restore">();
  const [consentChannel, setConsentChannel] = useState<"sms" | "email">("sms");
  const [comparison, setComparison] = useState<{
    record: typeof detail.data;
    matches: DuplicateMatch[];
  } | null>(null);

  if (stale && review) setReview(undefined);
  if (stale && visibilityAction) setVisibilityAction(undefined);

  const contactTarget = contactId && customer.contacts.find(row =>
    row.id === contactId && row.customer_id === customer.id);
  const target = locationId && customer.properties.find(site =>
    site.id === locationId && site.customer_id === customer.id);
  const archived = Boolean(customer.archived_at);
  const duplicateMatches = comparison?.record === customer ? comparison.matches : null;
  const locations = serviceLocationsForWork(customer, customerId);
  const workLocations = new Set(locations);
  const invalidPrimary = !!customer.primary_phone && !validCustomerPhone(customer.primary_phone);
  const invalidSecondary = !!customer.secondary_phone && !validCustomerPhone(customer.secondary_phone);
  const invalidEmail = !!customer.email && !validCustomerEmail(customer.email);
  const excludedChannels = [
    invalidPrimary && "primary phone", invalidSecondary && "secondary phone", invalidEmail && "email",
  ].filter(Boolean);
  const readiness = (channel: "sms" | "email", recipient: string | null) => {
    if (stale) return "Refresh customer to verify the recipient";
    if (consents.isLoading || consents.isRefetching) return "Loading preference…";
    if (consents.isError || mutations.recordConsent.isError) return "Preference unavailable";
    if (mutations.recordConsent.isPending) return "Updating preference…";
    const latest = (consents.latest ?? consents.data ?? []).find(row => row.channel === channel);
    if (latest?.decision === "withdrawn") return "Consent withdrawn";
    if (!recipient) return "Missing recipient";
    if (channel === "email" ? invalidEmail : invalidPrimary) return "Recipient needs correction";
    if (channel === "sms" && repeatedPhoneDigits(recipient)) return "Confirm the repeated-digit phone number before use.";
    if (!latest) return "Preference not established";
    return latest.decision === "granted" ? "Recipient and recorded preference available" : "Consent withdrawn";
  };

  function editError(error: unknown) {
    setActionError(error);
    if ((error as { response?: { status?: number } })?.response?.status === 409) void detail.refetch();
  }

  function saveEdit<T extends object>(
    label: string, original: T & { updated_at: string }, latest: T & { updated_at: string },
    input: T, save: (changes: Partial<T> & { expected_updated_at?: string }) => void, close: () => void,
  ) {
    const changes = changedFields<T>(original, input);
    const keys = (Object.keys(changes) as (keyof T)[]).filter(key => changes[key] !== latest[key]);
    if (!keys.length) {
      close();
      return;
    }
    const apply = () => {
      setReview(undefined);
      setActionError(null);
      save({ ...changes, ...(latest.updated_at && { expected_updated_at: latest.updated_at }) });
    };
    if (original.updated_at === latest.updated_at) {
      apply();
      return;
    }
    const show = (value: unknown) => value == null || value === "" ? "Empty" : String(value);
    setReview({ label, apply, fields: keys.map(key => ({
      name: String(key).replaceAll("_", " "), current: show(latest[key]), proposed: show(changes[key]),
    })) });
  }

  function saveCustomer(input: CustomerInput) {
    if (!editingCustomer) return;
    const close = () => setEditingCustomer(undefined);
    saveEdit<CustomerInput>("Customer", editingCustomer, customer, input, changes => {
      // Derive the complete display identity using the latest untouched names.
      if ("first_name" in changes || "last_name" in changes || "business_name" in changes) {
        const merged = { ...customer, ...changes };
        changes.first_name = merged.first_name;
        changes.last_name = merged.last_name;
        changes.business_name = merged.business_name;
      }
      mutations.update.mutate(changes, { onSuccess: close, onError: editError });
    }, close);
  }

  const latestProperty = editingProperty && editingProperty !== "new" && customer.properties.find(row =>
    row.id === editingProperty.id && row.customer_id === customer.id && !row.archived_at);
  function saveProperty(input: CustomerPropertyInput) {
    setActionError(null);
    const close = () => setEditingProperty(null);
    if (!editingProperty) return;
    if (editingProperty === "new") {
      mutations.addProperty.mutate(input, { onSuccess: close, onError: setActionError });
      return;
    }
    if (!latestProperty) return;
    saveEdit<CustomerPropertyInput>("Service location", editingProperty, latestProperty, input,
      changes => mutations.updateProperty.mutate({ propertyId: latestProperty.id, input: changes }, { onSuccess: close, onError: editError }), close);
  }

  const latestContact = editingContact && editingContact !== "new" && customer.contacts.find(row =>
    row.id === editingContact.id && row.customer_id === customer.id && !row.archived_at);
  function saveContact(input: CustomerContactInput) {
    setActionError(null);
    const close = () => setEditingContact(null);
    if (!editingContact) return;
    if (editingContact === "new") {
      mutations.addContact.mutate(input, { onSuccess: close, onError: setActionError });
      return;
    }
    if (!latestContact) return;
    saveEdit<CustomerContactInput>("Contact", editingContact, latestContact, input,
      changes => mutations.updateContact.mutate({ contactId: latestContact.id, input: changes }, { onSuccess: close, onError: editError }), close);
  }

  const addNote = (event: FormEvent) => {
    event.preventDefault();
    if (stale || !canManage || archived || mutations.addNote.isPending || !noteBody.trim()) return;
    setActionError(null);
    mutations.addNote.mutate(noteBody.trim(), {
      onSuccess: note => {
        setNoteBody(current => current === noteBody ? "" : current);
        setSavedNote({ route: routeKey, id: note.id });
        setTimelinePage(1);
      },
    });
  };

  return (
    <div ref={record} className="space-y-6">
      {stale && <Alert variant="warning" title="Customer refresh failed"
        action={<Button type="button" variant="outline" disabled={detail.isFetching}
          onClick={() => void detail.refetch()}>{detail.isFetching ? "Refreshing…" : "Retry refresh"}</Button>}>
        You’re viewing the last loaded record. You can keep editing drafts. Refresh before saving customer changes.
      </Alert>}
      <Button type="button" variant="ghost" onClick={onBack} leadingIcon={<ArrowLeft size={17} />}>Back to customers</Button>

      <Card className="p-ui-4 sm:p-ui-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <div className="flex min-w-0 flex-wrap items-center gap-2">
              <h2 className="min-w-0 break-words text-2xl font-bold text-content">{displayName(customer)}</h2>
              {customer.is_vip && <Star size={19} className="fill-amber-400 text-amber-400" aria-label="VIP customer" />}
            </div>
            <div className="mt-2 break-words text-sm text-content-muted">
              {customer.primary_phone && <p>Primary phone · {customer.primary_phone}</p>}
              {customer.secondary_phone && <p>Secondary phone · {customer.secondary_phone}</p>}
              {customer.email && <p className="break-words">{customer.email}</p>}
              <p>Preferred contact · {customer.preferred_contact_method}</p>
            </div>
            <div className="mt-3 flex flex-wrap gap-2 text-xs">
              <span className="rounded-full bg-slate-800 px-3 py-1 text-content-secondary">{customer.customer_type}</span>
              <span className={`rounded-full px-3 py-1 ${archived ? "bg-red-950 text-red-300" : "bg-emerald-950 text-emerald-300"}`}>{archived ? "archived" : customer.status.replaceAll("_", " ")}</span>
              <span className="rounded-full bg-blue-950 px-3 py-1 text-blue-300">Customer record</span>
            </div>
            <p className="mt-3 text-xs text-content-muted">{customer.customer_number || "Customer number unavailable"} · Record created {customer.created_at ? new Date(customer.created_at).toLocaleString() : "date unavailable"} · updated {customer.updated_at ? new Date(customer.updated_at).toLocaleString() : "date unavailable"}</p>
            <CopyRecordId kind="customer" id={customer.id} />
            <p className="mt-1 text-xs text-content-muted">Marketing source: {formatCustomerSource(customer.source)}.</p>
            {customer.source_lineage.length > 0 && <details className="mt-3 rounded-lg border border-stroke p-3"><summary className="cursor-pointer text-xs font-semibold uppercase tracking-wide text-content-muted">Audit &amp; evidence</summary><p className="mt-2 text-xs text-content-muted">Source provenance is available for review and does not change the customer workflow.</p><ul className="mt-2 space-y-1 text-sm">{customer.source_lineage.map((identity) => <li key={`${identity.source_system}:${identity.source_customer_id}`}><span className="font-medium">{formatCustomerSource(identity.source_system)}</span> · provider Customer {identity.source_customer_id} · bound {identity.bound_at ? new Date(identity.bound_at).toLocaleString() : "date unavailable"}</li>)}</ul></details>}
          </div>
          {canManage && (!archived ? (
            <div className="grid w-full gap-3 sm:flex sm:w-auto">
              <Button type="button" variant="outline" disabled={!!editingCustomer} onClick={() => setEditingCustomer(customer)} leadingIcon={<Edit3 size={16} />}>Edit</Button>
              <Button
                type="button"
                variant="destructive"
                disabled={stale || mutations.archive.isPending}
                onClick={() => { setActionError(null); setVisibilityAction("archive"); }}
              >Archive</Button>
            </div>
          ) : (
            <Button
              type="button"
              variant="outline"
              disabled={stale || mutations.restore.isPending}
              onClick={() => { setActionError(null); setVisibilityAction("restore"); }}
              leadingIcon={<RotateCcw size={16} />}
            >Restore customer</Button>
          ))}
        </div>
        {focusContext && !customer.internal_notes && <p role="status">The selected internal context is unavailable.</p>}
        {customer.internal_notes && <div id="internal-context" tabIndex={-1} ref={focusContext ? focusRecord : undefined} className="mt-5 whitespace-pre-wrap break-words rounded-xl border border-slate-800 bg-slate-950/60 p-4 text-sm text-content-secondary"><p className="mb-1 text-xs font-semibold uppercase tracking-wide text-content-muted">Internal context</p>{customer.internal_notes}</div>}
        {canManage && !archived && editingCustomer && (
          <div className="mt-6 border-t border-slate-800 pt-6">
            <CustomerForm
              key={editingCustomer.updated_at}
              customer={editingCustomer}
              isSaving={mutations.update.isPending}
              saveDisabled={stale}
              error={mutations.update.error}
              onCancel={() => setEditingCustomer(undefined)}
              onSubmit={saveCustomer}
            />
          </div>
        )}
      </Card>

      {contactId && !contactTarget && (
        <Alert variant="warning" title="Contact unavailable">
          This contact is missing from the current record. Check the customer’s other contacts.
        </Alert>
      )}
      {locationId && !target && (
        <Alert variant="warning" title="Service location unavailable">
          This location is missing from the current record. Check the address before choosing another site.
        </Alert>
      )}
      {customer.withheld_children && <Alert variant="warning" title="Some records are unavailable"
        action={<Button type="button" variant="outline" onClick={() => void detail.refetch()}>Refresh customer</Button>}>
        Pending review · {[
          customer.withheld_children.contacts && `Contacts (${customer.withheld_children.contacts})`,
          customer.withheld_children.locations && `Service locations (${customer.withheld_children.locations})`,
          customer.withheld_children.notes && `Internal notes (${customer.withheld_children.notes})`,
        ].filter(Boolean).join(" · ")}. Check for existing records before adding replacements.
      </Alert>}
      <Alert variant="information" title="History completeness">
        This workspace combines migrated and TwelveHats records in one customer view. Missing or unavailable history is never treated as none or zero.
      </Alert>

      {!archived && <CustomerFiles onActivity={id => showActivity("customer_file:" + id)} canReadJobs={canReadJobs} customerId={customerId} canManage={canManage}
        sites={customer.properties.filter(site => site.customer_id === customerId)}
        initialFile={fileId} initialArchived={archivedFile} initialSite={filesLocationId ?? locationId}
        requireKnownSite siteRouteKey={filesLocationId ? routeKey : undefined} />}
      <CustomerOperationsPanel
        customerId={customerId}
        locations={customer.properties}
        partialLocations={Boolean(customer.withheld_children?.locations)}
        timelineFilter={timelineFilter}
        onTimelineFilter={value => { setTimelineFilter(value); setTimelinePage(1); }}
        timelineUnavailable={timeline.isError}
        timelineEntries={timeline.isError ? [] : timeline.data?.items ?? []}
        timelinePage={timeline.data?.page ?? timelinePage}
        timelineTotalCount={timeline.data?.total_count}
        timelineTotalPages={timeline.data?.total_pages}
        timelineLoading={timeline.isLoading}
        timelineFetching={timeline.isFetching}
        onRetryTimeline={() => void timeline.refetch()}
        onPreviousTimelinePage={() => setTimelinePage((value) => Math.max(1, value - 1))}
        onNextTimelinePage={() => setTimelinePage((value) => value + 1)}
      />
      {canReadCommunications && <CustomerCommunicationHistory customerId={customerId} />}

      <Card className="p-ui-4 sm:p-ui-6">
        <p className="text-sm text-action-primary">Identity quality</p>
        <h3 className="mt-1 text-xl font-semibold">Duplicate review</h3>
        {!!excludedChannels.length && <p className="text-sm text-status-warning">
          Excluded from comparison until corrected · {excludedChannels.join(", ")}
        </p>}
        <p className="mt-2 text-sm text-content-muted">Compare normalized identity evidence. A match is a review candidate, never an automatic merge.</p>
        <Button
          type="button"
          variant="outline"
          className="mt-4"
          disabled={stale || mutations.duplicateCheck.isPending}
          onClick={() => {
            const primaryProperty = locations.find((item) => item.is_primary) ?? locations[0];
            setComparison(null);
            mutations.duplicateCheck.mutate({
              include_archived: true,
              first_name: customer.first_name,
              last_name: customer.last_name,
              business_name: customer.business_name,
              phone: invalidPrimary ? null : customer.primary_phone || null,
              secondary_phone: invalidSecondary ? null : customer.secondary_phone,
              email: invalidEmail ? null : customer.email,
              address_line_1: primaryProperty?.address_line_1,
              address_line_2: primaryProperty?.address_line_2,
              city: primaryProperty?.city,
              state: primaryProperty?.state,
              postal_code: primaryProperty?.postal_code,
            }, {
              onSuccess: (matches) => setComparison({
                record: customer, matches: matches.filter((match) => match.id !== customer.id),
              }),
            });
          }}
        >{mutations.duplicateCheck.isPending ? "Checking…" : "Check for possible duplicates"}</Button>
        {mutations.duplicateCheck.isError && <Alert variant="danger" title="Duplicate check failed">
          {getOperatorApiError(mutations.duplicateCheck.error, "Customer").message}
        </Alert>}
        {duplicateMatches !== null && duplicateMatches.length === 0 && <p className="mt-4 text-sm text-content-muted">No other candidate records matched the accepted comparison evidence.</p>}
        <div className="mt-4 space-y-3">
          {(duplicateMatches ?? []).map((match) => (
            <article key={match.id} className="rounded-xl border border-status-warning/40 bg-status-warning/5 p-4">
              <p className="font-medium">
                {match.id ? (
                  <Link className="underline" to={customerReviewPath(match)}>
                    {displayName(match)} · {match.customer_number || "Open customer"}{match.archived_at ? " · Archived" : ""}
                  </Link>
                ) : displayName(match)}
              </p>
              <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-content-muted">
                {match.reasons.map((reason) => <li key={reason}>{reason.replaceAll("_", " ")}</li>)}
              </ul>
              <DuplicateComparison match={match} />
              <p className="mt-3 text-xs font-medium text-status-warning">Customer consolidation authority is not available; review only.</p>
            </article>
          ))}
        </div>
      </Card>

      {timeline.isError && <Alert variant="warning" title="Some customer activity is unavailable" action={<Button type="button" variant="outline" onClick={() => void timeline.refetch()}>Retry activity</Button>}>{getApiErrorMessage(timeline.error)}</Alert>}

      <Card className="p-ui-4 sm:p-ui-6">
        <p className="text-sm text-action-primary">Communication consent</p>
        <h3 className="mt-1 text-xl font-semibold">Consent-safe history</h3>
        <div className="mt-4 grid gap-3 md:grid-cols-2" aria-label="Communication readiness">
          <div className="rounded-xl border border-stroke p-4">
            <p className="font-medium">Email readiness</p>
            <p className="mt-1 text-sm text-content-muted">{readiness("email", customer.email)}</p>
          </div>
          <div className="rounded-xl border border-stroke p-4">
            <p className="font-medium">SMS readiness</p>
            <p className="mt-1 text-sm text-content-muted">{readiness("sms", customer.primary_phone)}</p>
          </div>
        </div>
        {canManage && !archived && (
          <div className="mt-4 grid gap-3 sm:grid-cols-[1fr_auto_auto]">
            <select className="min-h-11 rounded-lg border border-stroke-strong bg-surface px-3" value={consentChannel} onChange={(event) => setConsentChannel(event.target.value as "sms" | "email")} aria-label="Consent channel">
              <option value="sms">SMS</option><option value="email">Email</option>
            </select>
            <Button type="button" disabled={stale || mutations.recordConsent.isPending} onClick={() => mutations.recordConsent.mutate({ channel: consentChannel, decision: "granted", source: "staff_confirmed", reason: null })}>Record consent</Button>
            <Button type="button" variant="outline" disabled={stale || mutations.recordConsent.isPending} onClick={() => mutations.recordConsent.mutate({ channel: consentChannel, decision: "withdrawn", source: "customer_request", reason: null })}>Record withdrawal</Button>
          </div>
        )}
        {mutations.recordConsent.isError && <Alert variant="danger" title="Consent update could not be confirmed">
          Check the latest decision before recording it again.
          <Button type="button" onClick={() => { mutations.recordConsent.reset(); void consents.refetch(); }}>Refresh decisions</Button>
        </Alert>}
        {consents.isError && <Alert variant="danger" title="Consent history unavailable"
          action={<Button type="button" onClick={() => void consents.refetch()}>Retry consent history</Button>}>{getOperatorApiError(consents.error, "Customer consent").message}</Alert>}
        <div className="mt-4 space-y-2">
          {!consents.isError && (consents.data ?? []).map((consent) => <div key={consent.id} className="rounded-lg border border-stroke p-3 text-sm"><span className="font-medium uppercase">{consent.channel}</span> · {consent.decision.replaceAll("_", " ")}<p className="mt-1 text-xs text-content-muted">{new Date(consent.recorded_at).toLocaleString()} · {consent.source.replaceAll("_", " ")}</p></div>)}
          {!consents.isError && consents.hasNextPage && (
            <Button type="button" variant="outline" disabled={consents.isFetching}
              onClick={() => void consents.fetchNextPage()}>Older consent decisions</Button>
          )}
          {consents.isSuccess && consents.data?.length === 0 && <p className="text-sm text-content-muted">No consent decisions have been recorded.</p>}
        </div>
      </Card>

      {!visibilityAction && Boolean(actionError) && <Alert variant="danger" title="Customer update failed">{getOperatorApiError(actionError, "Customer").message}</Alert>}

      <Card className="p-ui-4 sm:p-ui-6">
        <div className="flex flex-col items-stretch gap-3 sm:flex-row sm:items-center sm:justify-between"><div><p className="text-sm text-action-primary">Service locations</p><h3 className="mt-1 text-xl font-semibold">Where we do the work</h3></div>{canManage && !archived && <Button type="button" disabled={!!editingProperty} onClick={() => setEditingProperty("new")} leadingIcon={<Plus size={16} />}>Add service location</Button>}</div>
        {customer.properties.length === 0 && !customer.withheld_children?.locations && editingProperty === null && <p className="mt-5 rounded-xl border border-dashed border-stroke p-5 text-sm text-content-muted">Add the address where service will take place before creating an estimate or job.</p>}
        <div className="mt-5 grid gap-3 md:grid-cols-2">
          {customer.properties.map((property) => (
            <article id={`service-location-${property.id}`} key={property.id}
              ref={target === property ? focusRecord : undefined}
              tabIndex={-1} aria-label={property.nickname || property.address_line_1}
              className="min-w-0 scroll-mt-24 rounded-xl border border-stroke bg-surface-subtle p-4 focus:outline focus:outline-2 focus:outline-focus">
              {!!property.review_fields?.length && <p className="mb-2 text-sm text-status-warning">
                Location needs review · {property.review_fields.map(field => field.replaceAll("_", " ")).join(", ")}
              </p>}
              {property.nickname && <p className="mb-2 break-words font-semibold">{property.nickname}</p>}
              <div className="flex min-w-0 flex-wrap justify-between gap-3"><div className="flex min-w-0 gap-3"><MapPin size={18} className="mt-0.5 shrink-0 text-action-primary" /><div className="min-w-0 break-words"><p className="font-medium">{property.address_line_1}</p>{property.address_line_2 && <p className="text-sm text-content-muted">{property.address_line_2}</p>}<p className="text-sm text-content-muted">{property.city}, {property.state} {property.postal_code}{property.country && property.country !== "US" && ` · ${property.country}`}</p></div></div>{property.active !== false && !property.archived_at && property.is_primary && <span className="h-fit rounded-full bg-status-information/15 px-2 py-1 text-xs text-status-information">Primary</span>}</div>
              <p className="mt-3 text-xs text-content-muted">{property.property_type.replaceAll("_", " ")} · {property.sewer_septic ?? "waste system unknown"}</p>
              {property.customer_id === customerId && <CopyRecordId kind="location" id={property.id} />}
              {(property.gps_latitude != null || property.gps_longitude != null) && (
                <p className="mt-2 text-sm text-content-muted">
                  Latitude {property.gps_latitude ?? "unknown"} · Longitude {property.gps_longitude ?? "unknown"}
                </p>
              )}
              {(property.gate_code || property.gate_access_instructions || property.water_shutoff_location || property.property_notes) && (
                <details className="mt-3 text-sm">
                  <summary className="cursor-pointer font-medium">Access and property details</summary>
                  <dl className="mt-2 space-y-2 whitespace-pre-wrap break-words">
                    {property.gate_code && <div><dt className="font-medium">Gate code</dt><dd>{property.gate_code}</dd></div>}
                    {property.gate_access_instructions && <div><dt className="font-medium">Access instructions</dt><dd>{property.gate_access_instructions}</dd></div>}
                    {property.water_shutoff_location && <div><dt className="font-medium">Water shutoff location</dt><dd>{property.water_shutoff_location}</dd></div>}
                    {property.property_notes && <div><dt className="font-medium">Property notes</dt><dd>{property.property_notes}</dd></div>}
                  </dl>
                </details>
              )}
              {(property.active === false || property.archived_at) && <p>Inactive service location</p>}
              {canManage && !archived && !property.archived_at && <button type="button" disabled={!!editingProperty} onClick={() => setEditingProperty(property)} className="mt-3 text-sm text-action-primary">Edit property</button>}
              {routed && !archived && property.customer_id === customerId &&
                <Link className="mt-3 ml-4 inline-block text-sm font-semibold text-action-primary"
                  state={rosterKey ? { rosterKey } : undefined} to={customerLocationFilesPath(customerId, property.id)}>
                  View photos and documents for this location
                </Link>}
              {canReadJobs && <Link className="mt-3 ml-4 inline-block text-sm font-semibold text-action-primary" state={rosterKey ? { rosterKey } : undefined} to={`/jobs?customerId=${encodeURIComponent(customer.id)}&locationId=${encodeURIComponent(property.id)}`}>View Jobs for this Location</Link>}
              {!stale && canManageEstimates && workLocations.has(property) && <Link className="mt-3 ml-4 inline-block text-sm text-action-primary" state={rosterKey ? { rosterKey } : undefined} to={`/estimates?customerId=${encodeURIComponent(customer.id)}&locationId=${encodeURIComponent(property.id)}&returnTo=${encodeURIComponent(customerLocationPath(customer.id, property.id))}`}>Create Estimate for this Location</Link>}
              {!stale && canManageJobs && customer.status === "active" && workLocations.has(property) && <Link className="mt-3 ml-4 inline-block text-sm text-action-primary" state={rosterKey ? { rosterKey } : undefined} to={`/jobs?create=1&customerId=${encodeURIComponent(customer.id)}&locationId=${encodeURIComponent(property.id)}`}>Create Job for this Location</Link>}
              {property.customer_id === customerId && <LocationWorkHistory customerId={customerId} locationId={property.id} />}
            </article>
          ))}
        </div>
        {canManage && !archived && editingProperty && editingProperty !== "new" && !latestProperty &&
          <Alert variant="warning" title="Draft cannot be saved">This service location is no longer available. Copy any needed text before cancelling.</Alert>}
        {canManage && !archived && editingProperty && <PropertyForm key={editingProperty === "new" ? "new" : editingProperty.id} property={editingProperty === "new" ? undefined : editingProperty} saveDisabled={stale} isSaving={mutations.addProperty.isPending || mutations.updateProperty.isPending} onCancel={() => setEditingProperty(null)} onSubmit={saveProperty} />}
      </Card>

      <Card className="p-ui-4 sm:p-ui-6">
        <div className="flex flex-col items-stretch gap-3 sm:flex-row sm:items-center sm:justify-between"><div><p className="text-sm text-action-primary">Customer relationships</p><h3 className="mt-1 text-xl font-semibold">Contacts</h3></div>{canManage && !archived && <Button type="button" disabled={!!editingContact} onClick={() => setEditingContact("new")} leadingIcon={<Plus size={16} />}>Add contact</Button>}</div>
        {customer.contacts.length === 0 && !customer.withheld_children?.contacts && editingContact === null && <p className="mt-5 rounded-xl border border-dashed border-stroke p-5 text-sm text-content-muted">No additional Contacts are linked to this Customer. The Customer's own optional contact fields remain separate.</p>}
        <div className="mt-5 grid gap-3 md:grid-cols-2">
          {customer.contacts.map((contact) => (
            <article id={`contact-${contact.id}`} key={contact.id} tabIndex={-1}
              ref={contactTarget === contact ? focusRecord : undefined}
              aria-label={[contact.first_name, contact.last_name].filter(Boolean).join(" ")}
              className="min-w-0 scroll-mt-24 rounded-xl border border-stroke bg-surface-subtle p-4 focus:outline focus:outline-2 focus:outline-focus">
              {contact.customer_id === customerId && <CopyRecordId kind="contact" id={contact.id} />}
              {!!contact.review_fields?.length && <p className="mb-2 text-sm text-status-warning">
                Contact needs review · {contact.review_fields.map(field => field.replaceAll("_", " ")).join(", ")}
              </p>}
              <div className="flex min-w-0 gap-3"><UserRound size={18} className="mt-0.5 shrink-0 text-action-primary" /><div className="min-w-0 break-words"><p className="font-medium">{contact.first_name} {contact.last_name ?? ""}</p><p className="text-sm text-content-muted">{[contact.title, contact.relationship_or_role].filter(Boolean).join(" · ") || "Contact"}</p><p className="mt-2 break-all text-sm text-content-secondary">{contact.phone && <span className="block">Mobile {contact.phone}</span>}{contact.office_phone && <span className="block">Office {contact.office_phone}</span>}{contact.email && <span className="block">{contact.email}</span>}{!contact.phone && !contact.office_phone && !contact.email && "No phone or email"}</p></div></div>
              {contact.customer_id === customer.id && <Button type="button" variant="ghost"
                onClick={() => showActivity("contact:" + contact.id)}>View contact activity</Button>}
              {contact.notes && <p className="mt-2 whitespace-pre-wrap break-words text-sm">{contact.notes}</p>}
              <div className="mt-3 flex flex-wrap gap-2 text-xs">{(contact.active === false || contact.archived_at) && <span>Inactive contact</span>}{contact.active !== false && !contact.archived_at && !contact.review_fields?.length && contact.is_preferred && <span className="rounded-full bg-blue-950 px-2 py-1 text-blue-300">Preferred</span>}{contact.active !== false && !contact.archived_at && !contact.review_fields?.length && contact.can_approve_work && <span className="rounded-full bg-emerald-950 px-2 py-1 text-emerald-300">May approve work</span>}</div>
              {canManage && !archived && !contact.archived_at && <button type="button" disabled={!!editingContact} onClick={() => setEditingContact(contact)} className="mt-3 text-sm text-action-primary">Edit contact</button>}
            </article>
          ))}
        </div>
        {canManage && !archived && editingContact && editingContact !== "new" && !latestContact &&
          <Alert variant="warning" title="Draft cannot be saved">This contact is no longer available. Copy any needed text before cancelling.</Alert>}
        {canManage && !archived && editingContact && <ContactForm key={editingContact === "new" ? "new" : editingContact.id} contact={editingContact === "new" ? undefined : editingContact} saveDisabled={stale} isSaving={mutations.addContact.isPending || mutations.updateContact.isPending} onCancel={() => setEditingContact(null)} onSubmit={saveContact} />}
      </Card>

      <Card className="p-ui-4 sm:p-ui-6">
        <p className="text-sm text-action-primary">Internal history</p><h3 className="mt-1 text-xl font-semibold">Notes</h3>
        {canManage && !archived && <form onSubmit={addNote} className="mt-5"><Textarea aria-label="Internal customer note" value={noteBody} onChange={(event) => setNoteBody(event.target.value)} required maxLength={4000} placeholder="Add operational context for internal staff…" /><div className="mt-2"><Button type="submit" fullWidth disabled={stale || mutations.addNote.isPending || !noteBody.trim()} loading={mutations.addNote.isPending}>{mutations.addNote.isPending ? "Adding…" : "Add note"}</Button></div></form>}
        {mutations.addNote.isError && <Alert variant="warning" title="Note save unconfirmed">
          Check the notes below. Retry with the same text to avoid saving it twice.
        </Alert>}
        <CustomerNoteHistory key={JSON.stringify([routeKey, selectedNote])} customerId={customer.id}
          onActivity={id => showActivity("customer_note:" + id)} notes={customer.notes} partial={Boolean(customer.withheld_children?.notes)} selectedId={selectedNote} focusSelection={savedNote?.route !== routeKey} />
      </Card>
      {canManage && !archived && review && <ConfirmationDialog
        title={review.label + " changed while you were editing"}
        description="Review your edits against the latest saved values. Other fields will keep their current values."
        confirmLabel="Apply reviewed changes" cancelLabel="Keep editing"
        onCancel={() => setReview(undefined)} onConfirm={review.apply}>
        <dl className="max-h-64 space-y-3 overflow-auto break-words">
          {review.fields.map(field => <div key={field.name}>
            <dt className="font-semibold capitalize">{field.name}</dt>
            <dd className="whitespace-pre-wrap">Current · {field.current}</dd>
            <dd className="whitespace-pre-wrap">Your edit · {field.proposed}</dd>
          </div>)}
        </dl>
      </ConfirmationDialog>}
      {canManage && visibilityAction && <CustomerLifecycleDialog customer={customer}
        restoring={visibilityAction === "restore"} mutation={mutations[visibilityAction]}
        close={() => setVisibilityAction(undefined)}
        confirmed={() => {
          setVisibilityAction(undefined);
          if (visibilityAction === "archive") onBack();
        }} />}
    </div>
  );
}
