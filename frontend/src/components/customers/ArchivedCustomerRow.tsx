import { contactMatchText } from "./contactMatchText";
import { useState } from "react";
import { useNavigate } from "react-router";

import { useHasPermission } from "../../auth";
import { useCustomerMutations, useCustomerTimeline } from "../../hooks/useCustomers";
import { customerDetailPath } from "../../routing/paths";
import type { CustomerSummary } from "../../types/customers";
import { Alert, Button, ConfirmationDialog } from "../../ui";

export function ArchivedActivity({ id }: { id: string }) {
  const [page, setPage] = useState(1);
  const activity = useCustomerTimeline(id, page, 25);
  if (activity.isError) {
    return <Alert variant="warning" action={<Button onClick={() => void activity.refetch()}>Retry</Button>}>Customer activity unavailable.</Alert>;
  }
  if (!activity.data) return <p role="status">Loading activity…</p>;
  const { items, total_pages: pages, total_count: count } = activity.data;
  return (
    <section aria-label="Archived customer activity" className="mt-3 space-y-3 text-sm">
      <p>{count} activity records</p>
      <ol className="space-y-2">{items.map((event) => (
        <li key={event.id}><time dateTime={event.timestamp}>{new Date(event.timestamp).toLocaleString()}</time> · {event.summary}</li>
      ))}</ol>
      {pages > 1 && <div className="flex items-center gap-3">
        <Button disabled={page <= 1 || activity.isFetching} onClick={() => setPage(page - 1)}>Previous activity</Button>
        <span>Page {page} of {pages}</span>
        <Button disabled={page >= pages || activity.isFetching} onClick={() => setPage(page + 1)}>Next activity</Button>
      </div>}
    </section>
  );
}

export function ArchivedCustomerRow({ customer, rosterKey }: { customer: CustomerSummary; rosterKey: string }) {
  const navigate = useNavigate();
  const canManage = useHasPermission("COMPANY_CUSTOMER_MANAGE");
  const [open, setOpen] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const { restore } = useCustomerMutations(customer.id);
  const name = customer.display_name || customer.business_name || customer.customer_number || "Archived customer";
  return (
    <article className="p-ui-4" aria-label={name}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div><strong>{name}</strong><p className="text-sm text-content-muted">{customer.customer_number} · Archived</p></div>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Hide activity" : "View activity"}</Button>
          {canManage && <Button disabled={restore.isPending} onClick={() => setConfirm(true)}>Restore customer</Button>}
        </div>
      </div>
      {contactMatchText("customer", customer.matching_channels) && <p className="text-sm">
        Matched · {contactMatchText("customer", customer.matching_channels)}
      </p>}
      {customer.matching_contacts?.map(contact => {
        const fields = contactMatchText("contact", contact.matching_channels);
        return fields && <p key={contact.id} className="text-sm">
          Archived customer contact · {contact.first_name} {contact.last_name} · {fields}
        </p>;
      })}
      {open && <ArchivedActivity id={customer.id} />}
      {canManage && confirm && <ConfirmationDialog
        title="Restore this customer?"
        description="The customer will return to the current directory with their existing history."
        confirmLabel="Confirm restore"
        pending={restore.isPending}
        onCancel={() => setConfirm(false)}
        onConfirm={() => restore.mutate(undefined, {
          onSuccess: () => navigate(customerDetailPath(customer.id), { state: { rosterKey } }),
          onError: () => setConfirm(false),
        })}
      ><p>{name} · {customer.customer_number}</p></ConfirmationDialog>}
      {canManage && restore.isError && <Alert variant="danger">Restore could not be confirmed. Refresh the directory before retrying.</Alert>}
    </article>
  );
}
