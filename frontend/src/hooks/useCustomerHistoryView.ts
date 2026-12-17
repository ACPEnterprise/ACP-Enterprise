import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useLocation } from "react-router";

import { useCustomerRosterState } from "./useCustomerRosterState";
import { useCustomerScope } from "./useCustomerScope";

// A browser Back restores this entry. A detail link can also return to the
// selected property through a fresh router entry. Never cache the result rows.
export function useCustomerHistoryView<T>(
  section: "location" | "appointments", customerId: string, locationId?: string,
) {
  const client = useQueryClient();
  const scope = useCustomerScope();
  const { key, hash } = useLocation();
  const previous = useCustomerRosterState();
  const prefix = JSON.stringify([scope, customerId, locationId, section]);
  const [initial] = useState(() => {
    const current = client.getQueryData<T | null>(["customer-history-view", prefix, key]);
    if (current !== undefined) return current;
    if (!previous?.historyKey || hash !== (locationId ? "#service-location-" + locationId : "")) return null;
    return client.getQueryData<T>(["customer-history-view", prefix, previous.historyKey]) ?? null;
  });
  useEffect(() => {
    if (initial) client.setQueryData(["customer-history-view", prefix, key], initial);
  }, [client, prefix, key, initial]);
  const save = (value: T | null) => client.setQueryData(["customer-history-view", prefix, key], value);
  return { initial, save, navigation: { ...previous, historyKey: key } };
}
