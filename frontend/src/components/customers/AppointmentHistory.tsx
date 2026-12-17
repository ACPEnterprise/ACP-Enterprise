import { appointmentKeys } from "../../hooks/useScheduling";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { useCustomerRosterState } from "../../hooks/useCustomerRosterState";
import { useCustomerScope } from "../../hooks/useCustomerScope";
import { appointmentDetailPath, customerDetailPath, customerLocationPath } from "../../routing/paths";
import { Alert, Button, Input, Spinner } from "../../ui";
import { searchAppointments, statuses, type Visit } from "./appointmentSearch";

type Target = { customerId: string; locationId?: string };

export function AppointmentMatch({ visit, roster, directory, fromCustomer }: {
  visit: Visit; roster?: { rosterKey: string }; directory?: boolean; fromCustomer?: boolean;
}) {
  const customer = customerDetailPath(visit.customer_id);
  const site = visit.service_location_id && customerLocationPath(visit.customer_id, visit.service_location_id);
  const destination = site || customer;
  const when = visit.arrival_window_start_at && visit.arrival_window_end_at
    ? new Date(visit.arrival_window_start_at).toLocaleString() : "Unscheduled";
  return <div className="flex flex-wrap gap-3 break-words">
    <Link className="underline" state={roster} to={destination}>
      {directory && visit.display_name + " · " + visit.customer_number + " · "}
      {site ? visit.address || "View location" : "Location unavailable · View customer"}
    </Link>
    <Link className="underline" state={roster} to={appointmentDetailPath(visit.id) + "?returnTo=" + encodeURIComponent(fromCustomer ? customer : destination)}>
      {visit.appointment_number}
    </Link>
    <span>{when} · {visit.status.replaceAll("_", " ")}</span>
  </div>;
}

export function AppointmentHistory(props: Target) {
  const [open, setOpen] = useState(false);
  return <div className="my-3 space-y-3">
    <Button variant="outline" aria-expanded={open} onClick={() => setOpen(!open)}>
      {open ? "Close all appointment dates" : "Browse all appointment dates"}
    </Button>
    {open && <AppointmentList key={JSON.stringify(props)} {...props} />}
  </div>;
}

function AppointmentList({ customerId, locationId }: Target) {
  const roster = useCustomerRosterState();
  const scope = useCustomerScope();
  const [draft, setDraft] = useState("");
  const [filters, setFilters] = useState({ term: "", page: 1, status: "" });
  const request = { ...filters, customer_id: customerId, service_location_id: locationId, status: filters.status || undefined };
  const result = useQuery({
    queryKey: [...appointmentKeys.lists(), "customer-appointments", scope, request],
    queryFn: ({ signal }) => searchAppointments(request, signal),
    retry: false, gcTime: 0,
  });
  return <section aria-label="All appointment dates" className="space-y-3 rounded border border-stroke p-3">
    <form className="flex flex-wrap gap-2" onSubmit={event => {
      event.preventDefault();
      setFilters({ ...filters, page: 1, term: draft.trim() });
    }}>
      <Input type="search" aria-label="Appointment number or address" placeholder="Appointment number or address"
        value={draft} maxLength={200} onChange={event => setDraft(event.target.value)} />
      <select aria-label="Appointment status" className="rounded border border-stroke bg-surface p-2"
        value={filters.status} onChange={event => setFilters({ page: 1, status: event.target.value, term: draft.trim() })}>
        <option value="">All statuses</option>
        {[...statuses, "unscheduled"].map(status => <option key={status} value={status}>
          {status.charAt(0).toUpperCase() + status.slice(1).replaceAll("_", " ")}
        </option>)}
      </select>
      <Button type="submit">Search appointments</Button>
    </form>
    <p>All dates · Page {filters.page}{filters.term && " · Matching “" + filters.term + "”"}</p>
    {result.isFetching ? <Spinner label="Searching appointments" />
      : result.isError || !result.data ? <Alert variant="warning" title="Appointment search unavailable"
        action={<Button onClick={() => void result.refetch()}>Retry appointment search</Button>}>Try again or use the date controls below.</Alert>
      : result.data.items.length ? <ul>{result.data.items.map(visit => <li className="border-t border-stroke py-2" key={visit.id}>
        <AppointmentMatch visit={visit} roster={roster} fromCustomer={!locationId} />
      </li>)}</ul> : <p>No matching appointments on this page.</p>}
    {filters.page > 1 && <Button onClick={() => setFilters({ ...filters, page: filters.page - 1 })}>Previous appointments across all dates</Button>}
    {!result.isError && result.data?.has_more && <Button onClick={() => setFilters({ ...filters, page: filters.page + 1 })}>More appointments across all dates</Button>}
  </section>;
}
