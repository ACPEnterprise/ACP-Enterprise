import { useLocation } from "react-router";

// Forward only the opaque key. Search text and customer data stay in the scoped cache.
export function useCustomerRosterState() {
  const key = useLocation().state?.rosterKey;
  return typeof key === "string" ? { rosterKey: key } : undefined;
}
