import { useState } from "react";
import { useCustomerDetail } from "../../hooks/useCustomers";
import { serviceLocationLabel, type DuplicateMatch } from "../../types/customers";
import { Alert, Button } from "../../ui";
import { ArchivedActivity } from "./ArchivedCustomerRow";

function CurrentComparison({ id }: { id: string }) {
  const detail = useCustomerDetail(id);
  const customer = detail.data;
  if (detail.isError || (customer && (customer.id !== id || customer.archived_at))) {
    return <Alert variant="warning" action={<Button type="button" onClick={() => void detail.refetch()}>Retry comparison</Button>}>
      Customer details could not be verified. Check for duplicates again before continuing.
    </Alert>;
  }
  if (!customer) return <p role="status">Loading comparison…</p>;
  const sites = customer.properties.filter(row => row.customer_id === id);
  const contacts = customer.contacts.filter(row => row.customer_id === id);
  return <section aria-label="Matched customer details" className="space-y-2 break-words rounded-lg border border-stroke p-3 text-sm">
    <p>{customer.display_name} · {customer.customer_number} · {customer.status}</p>
    <p>{[customer.primary_phone, customer.secondary_phone, customer.email].filter(Boolean).join(" · ") || "Contact details unavailable"}</p>
    {(customer.withheld_children?.locations || customer.withheld_children?.contacts) &&
      <Alert variant="warning">Some contact or location records are unavailable for comparison.</Alert>}
    <p className="font-medium">Service locations</p>
    {sites.length ? <ul>{sites.map(site => <li key={site.id}>
      {serviceLocationLabel(site)}{site.active === false || site.archived_at ? " · Inactive" : ""}
    </li>)}</ul> : !customer.withheld_children?.locations && <p>No service locations listed.</p>}
    {contacts.length > 0 && <>
      <p className="font-medium">Contacts</p>
      <ul>{contacts.map(contact => <li key={contact.id}>
        {[contact.first_name, contact.last_name].filter(Boolean).join(" ")} · {[contact.phone, contact.office_phone, contact.email].filter(Boolean).join(" · ")}
        {contact.active === false || contact.archived_at ? " · Inactive" : ""}
      </li>)}</ul>
    </>}
  </section>;
}

export function DuplicateComparison({ match }: { match: DuplicateMatch }) {
  const [open, setOpen] = useState(false);
  return <div className="my-1">
    <Button type="button" variant="outline" aria-expanded={open} onClick={() => setOpen(!open)}>
      {open ? "Close comparison" : match.archived_at ? "Review archived activity" : "Compare customer details"}
    </Button>
    {open && (match.archived_at ? <ArchivedActivity id={match.id} /> : <CurrentComparison id={match.id} />)}
  </div>;
}
