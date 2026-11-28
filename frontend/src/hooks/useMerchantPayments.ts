import { useMutation, useQuery } from "@tanstack/react-query";
import {
  createHostedCheckout,
  getMerchantReadiness,
} from "../api/payments";

export function useMerchantReadiness(enabled = true) {
  return useQuery({
    queryKey: ["payments", "merchant-readiness"],
    queryFn: getMerchantReadiness,
    enabled,
    staleTime: 60_000,
  });
}

export function useCreateHostedCheckout() {
  return useMutation({ mutationFn: createHostedCheckout });
}
