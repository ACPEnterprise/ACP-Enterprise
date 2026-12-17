import { serviceLocationLabel, type CustomerSummary } from "../../types/customers";
import { contactMatchText } from "./contactMatchText";

export function ArchivedCustomerIdentity({ customer }: { customer: CustomerSummary }) {
  const primary = customer.primary_location;
  const matches = (customer.matching_locations ?? []).filter(site => site.customer_id === customer.id);
  const sites = primary?.customer_id === customer.id && !matches.some(site => site.id === primary.id)
    ? [primary, ...matches] : matches;
  const archived = customer.archived_at && new Date(customer.archived_at);
  const channels = contactMatchText("customer", customer.matching_channels);
  return <div className="mt-2 space-y-1 break-words text-sm">
    <p className="text-content-muted">Archived {archived && Number.isFinite(archived.getTime())
      ? archived.toLocaleString() : "date unavailable"} · Customer ID {customer.id}</p>
    {[customer.primary_phone, customer.secondary_phone, customer.email].some(Boolean) &&
      <p>Directory contact · {[customer.primary_phone, customer.secondary_phone, customer.email].filter(Boolean).join(" · ")}</p>}
    {channels && <p>Matched · {channels}</p>}
    {customer.withheld_children && <p className="text-sm">Some contact or location records are unavailable pending review.</p>}
    {customer.preferred_contact_withheld && <p>Preferred contact unavailable pending review.</p>}
    {customer.matching_contacts?.map(contact => {
      if (contact.customer_id !== customer.id) return null;
      const details = [[contact.first_name, contact.last_name].filter(Boolean).join(" "), contact.title,
        contact.relationship_or_role, contactMatchText("contact", contact.matching_channels),
        contact.active === false && "Inactive"].filter(Boolean);
      return <p key={contact.id}>Archived customer contact · {details.join(" · ") || contact.id}</p>;
    })}
    {sites.map(site => <p key={site.id}>
      {site.active === false ? "Inactive location" : matches.some(match => match.id === site.id)
        ? "Matching location" : "Directory location"} · {serviceLocationLabel(site) || site.id}
    </p>)}
  </div>;
}
