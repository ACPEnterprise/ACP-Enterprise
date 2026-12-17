import { useLocation } from "react-router";

// Forward only opaque navigation keys. Customer data stays in the scoped cache.
export function useCustomerRosterState() {
  const { state } = useLocation();
  const rosterKey = typeof state?.rosterKey === "string" ? state.rosterKey : undefined;
  const historyKey = typeof state?.historyKey === "string" ? state.historyKey : undefined;
  if (!rosterKey && !historyKey) return undefined;
  return { ...(rosterKey && { rosterKey }), ...(historyKey && { historyKey }) };
}
