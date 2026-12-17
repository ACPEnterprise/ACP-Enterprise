import { searchRows } from "../../api/searchRows";
import { apiClient } from "../../api/client";

export const statuses = ["draft", "scheduled", "confirmed", "completed", "cancelled", "no_show"];
export type Visit = {
  id: string; branch_id: string; customer_id: string; service_location_id: string | null;
  display_name: string; customer_number: string; address: string;
  appointment_number: string; status: string;
  arrival_window_start_at: string | null; arrival_window_end_at: string | null;
};
type Search = {
  term: string; customer_query?: string; location_query?: string; page: number; branch_id?: string; customer_id?: string;
  service_location_id?: string; status?: string;
};
type Page = { items: Visit[]; page: number; has_more: boolean };
const id = (value: unknown) => typeof value === "string" && /^[a-zA-Z0-9_-]+$/.test(value);
const present = (value: unknown) => typeof value === "string" && value.trim().length > 0;
const date = (value: unknown) => value === null || (typeof value === "string" && Number.isFinite(Date.parse(value)));

export async function searchAppointments(query: Search, signal: AbortSignal) {
  const { data } = await apiClient.post<Page>("/api/v1/customers/appointments/search", query, { signal });
  if (data.page !== query.page || !Array.isArray(data.items) || data.items.length > 20
    || typeof data.has_more !== "boolean") {
    throw new Error("Unexpected appointment results");
  }
  const checked = searchRows(data.items, row => !(
      !id(row.id) || !id(row.branch_id) || !id(row.customer_id)
      || (row.service_location_id !== null && !id(row.service_location_id))
      || (query.customer_id && row.customer_id !== query.customer_id)
      || (query.branch_id && row.branch_id !== query.branch_id)
      || (query.service_location_id && row.service_location_id !== query.service_location_id)
      || !present(row.appointment_number) || !present(row.display_name) || !present(row.customer_number)
      || typeof row.address !== "string" || (!row.service_location_id && row.address)
      || !date(row.arrival_window_start_at) || !date(row.arrival_window_end_at)
      || !statuses.includes(row.status)
      || (query.status === "unscheduled" ? row.arrival_window_start_at && row.arrival_window_end_at
        : query.status && query.status !== row.status)));
  return { ...checked, page: data.page, has_more: data.has_more };
}
