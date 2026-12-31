import { useMutation, useQuery } from "@tanstack/react-query";
import * as liaApi from "../api/lia";
import { shouldRetryApiQuery } from "../api/errors";

export function useLiaReadiness(enabled = true) {
  return useQuery({ queryKey: ["lia", "readiness"], queryFn: liaApi.getLiaReadiness, retry: shouldRetryApiQuery, enabled });
}

export function useLiaFoundationReadiness(enabled = true) {
  return useQuery({ queryKey: ["lia", "foundation-readiness"], queryFn: liaApi.getLiaFoundationReadiness, retry: shouldRetryApiQuery, enabled });
}

export function useOwnerBriefing(enabled = true) {
  return useQuery({ queryKey: ["lia", "briefing"], queryFn: liaApi.getOwnerBriefing, retry: shouldRetryApiQuery, enabled });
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
