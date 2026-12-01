import { useQuery } from "@tanstack/react-query";

import { getRevenueTrend } from "../api/analytics";

export function useRevenueTrend(
  days = 7,
  basis: "native_business_events" | "historical_source_evidence" = "historical_source_evidence",
) {
  return useQuery({
    queryKey: ["revenue-trend", days, basis],
    queryFn: () => getRevenueTrend(days, basis),
    refetchInterval: 30000,
  });
}
