import { CustomerLifecycleDialog } from "./CustomerLifecycleDialog";
import { ArchivedCustomerIdentity } from "./ArchivedCustomerIdentity";
import { useState } from "react";
import { useNavigate } from "react-router";

import { useHasPermission } from "../../auth";
import { useCustomerMutations, useCustomerTimeline } from "../../hooks/useCustomers";
import { customerDetailPath } from "../../routing/paths";
import type { CustomerSummary } from "../../types/customers";
import { Alert, Button } from "../../ui";

export function ArchivedActivity({ id }: { id: string }) {
  const [page, setPage] = useState(1);
  const [filter, setFilter] = useState("");
  const activity = useCustomerTimeline(id, page, 25, filter);
  const data = activity.data;
  return <section aria-label="Archived customer activity" className="mt-3 space-y-3 text-sm">
    <label>Archived activity type
      <select value={filter} className="ml-2 min-h-11 rounded border border-stroke bg-surface p-2"
        onChange={event => { setFilter(event.target.value); setPage(1); }}>
        <option value="">All activity</option>
        <option value="customer">Customer record changes</option>
        <option value="contact">Contact changes</option>
        <option value="service_location">Location changes</option>
        <option value="customer_note">Internal notes</option>
        <option value="customer_file">Photos and documents</option>
      </select>
    </label>
    {filter === "customer_file" && <p>File activity starts when tracking was enabled. Downloads require an active customer.</p>}
    {activity.isError ? <Alert variant="warning" action={<Button onClick={() => void activity.refetch()}>Retry</Button>}>
      Customer activity unavailable.
    </Alert> : !data ? <p role="status">Loading activity…</p> : <>
      <p>{data.total_count} activity records</p>
      <ol className="space-y-2">{data.items.map(event => (
        <li key={event.id}><time dateTime={event.timestamp}>{new Date(event.timestamp).toLocaleString()}</time> · {event.summary}
          {event.actor?.display_name && <> · {event.actor.display_name}</>}
        </li>
      ))}</ol>
      {(data.total_pages > 1 || page > 1) && <div className="flex items-center gap-3">
        <Button disabled={page <= 1 || activity.isFetching} onClick={() => setPage(page - 1)}>Previous activity</Button>
        <span>{page > data.total_pages ? "Activity changed. Return to an earlier page." : `Page ${page} of ${data.total_pages}`}</span>
        <Button disabled={page >= data.total_pages || activity.isFetching} onClick={() => setPage(page + 1)}>Next activity</Button>
      </div>}
    </>}
  </section>;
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
      <ArchivedCustomerIdentity customer={customer} />
      {open && <ArchivedActivity id={customer.id} />}
      {canManage && confirm && <CustomerLifecycleDialog customer={customer} mutation={restore} restoring
        close={() => setConfirm(false)}
        confirmed={() => navigate(customerDetailPath(customer.id), { state: { rosterKey } })} />}
    </article>
  );
}
