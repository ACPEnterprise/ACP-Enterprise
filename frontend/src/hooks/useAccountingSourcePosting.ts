import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  approveSourcePosting,
  approveSourcePostingRule,
  createSourcePostingRule,
  finalizeSourcePosting,
  getSourcePostingJournal,
  getSourcePostingReceipt,
  listSourcePostingRules,
  prepareSourcePosting,
} from "../api/accountingSourcePosting";

export const useSourcePostingRules = () =>
  useQuery({
    queryKey: ["accounting", "source-posting-rules"],
    queryFn: listSourcePostingRules,
  });

export function useSourcePostingMutations() {
  const client = useQueryClient();
  const refresh = () => client.invalidateQueries({ queryKey: ["accounting"] });
  return {
    createRule: useMutation({ mutationFn: createSourcePostingRule, onSuccess: refresh }),
    approveRule: useMutation({ mutationFn: approveSourcePostingRule, onSuccess: refresh }),
    prepare: useMutation({ mutationFn: prepareSourcePosting, onSuccess: refresh }),
    approve: useMutation({ mutationFn: approveSourcePosting, onSuccess: refresh }),
    finalize: useMutation({ mutationFn: finalizeSourcePosting, onSuccess: refresh }),
    readJournal: useMutation({ mutationFn: getSourcePostingJournal }),
    readReceipt: useMutation({ mutationFn: getSourcePostingReceipt }),
  };
}
