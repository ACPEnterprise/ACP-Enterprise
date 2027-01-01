import { useMutation, useQuery } from "@tanstack/react-query";
import * as liaApi from "../api/lia";
import { shouldRetryApiQuery } from "../api/errors";

export function useLiaReadiness(scope?: string) {
  return useQuery({ queryKey: ["lia", "readiness", scope], queryFn: liaApi.getLiaReadiness, retry: shouldRetryApiQuery });
}

export function useLiaFoundationReadiness(scope?: string) {
  return useQuery({ queryKey: ["lia", "foundation-readiness", scope], queryFn: liaApi.getLiaFoundationReadiness, retry: shouldRetryApiQuery });
}

export function useOwnerBriefing(enabled = true, scope?: string) {
  return useQuery({ queryKey: ["lia", "briefing", scope], queryFn: liaApi.getOwnerBriefing, retry: shouldRetryApiQuery, enabled });
}

export function useAskLia() {
  return useMutation({ mutationFn: liaApi.askLia });
}

export function useEstimateLia() {
  return useMutation({ mutationFn: liaApi.askEstimateLia });
}

export function useLiaFeedback() {
  return useMutation({ mutationFn: liaApi.submitLiaFeedback });
}
