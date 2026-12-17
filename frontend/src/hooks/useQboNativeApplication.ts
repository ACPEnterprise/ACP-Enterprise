import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useAuth } from "../auth";
import {
  applyQboSafeMajority,
  decideQboReview,
  getQboApplicationLedger,
  getQboReviewQueue,
} from "../api/qboNativeApplication";

const key = (
  userId: string | undefined,
  companyId: string | undefined,
  resource: string,
) => [
  "qbo-native-application",
  userId ?? "signed-out",
  companyId ?? "unselected",
  resource,
] as const;

export const useQboApplicationLedger = (enabled = true) => {
  const { user, activeCompany } = useAuth();
  return useQuery({
    queryKey: key(user?.id, activeCompany?.id, "ledger"),
    queryFn: getQboApplicationLedger,
    enabled: enabled && Boolean(user?.id && activeCompany?.id),
  });
};

export const useQboReviewQueue = (enabled = true) => {
  const { user, activeCompany } = useAuth();
  return useQuery({
    queryKey: key(user?.id, activeCompany?.id, "review-queue"),
    queryFn: getQboReviewQueue,
    enabled: enabled && Boolean(user?.id && activeCompany?.id),
  });
};

export const useApplyQboSafeMajority = () => {
  const client = useQueryClient();
  const { user, activeCompany } = useAuth();
  return useMutation({
    mutationFn: applyQboSafeMajority,
    onSuccess: async () => {
      await Promise.all([
        client.invalidateQueries({
          queryKey: key(user?.id, activeCompany?.id, "ledger"),
        }),
        client.invalidateQueries({
          queryKey: key(user?.id, activeCompany?.id, "review-queue"),
        }),
      ]);
    },
  });
};

export const useDecideQboReview = () => {
  const client = useQueryClient();
  const { user, activeCompany } = useAuth();
  return useMutation({
    mutationFn: ({ reviewItemId, input }: { reviewItemId: string; input: Parameters<typeof decideQboReview>[1] }) =>
      decideQboReview(reviewItemId, input),
    onSuccess: async () => {
      await Promise.all([
        client.invalidateQueries({
          queryKey: key(user?.id, activeCompany?.id, "ledger"),
        }),
        client.invalidateQueries({
          queryKey: key(user?.id, activeCompany?.id, "review-queue"),
        }),
      ]);
    },
  });
};
