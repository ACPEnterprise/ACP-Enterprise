import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import * as api from "../api/accountsPayable";
export const apKeys = { all: ["accounts-payable"] as const, vendors: ["accounts-payable", "vendors"] as const, mappings: ["accounts-payable", "mappings"] as const, bills: ["accounts-payable", "bills"] as const, aging: (asOf: string) => ["accounts-payable", "aging", asOf] as const };
export const useAPAging = (asOf: string, enabled = true) => useQuery({ queryKey: apKeys.aging(asOf), queryFn: () => api.getAPAging(asOf), enabled });
export const useAPVendors = (enabled = true) => useQuery({ queryKey: apKeys.vendors, queryFn: api.getAPVendors, enabled });
export const useAPMappings = (enabled = true) => useQuery({ queryKey: apKeys.mappings, queryFn: api.getAPMappings, enabled });
export const useAPBills = (enabled = true) => useQuery({ queryKey: apKeys.bills, queryFn: api.getAPBills, enabled });
export function useAPMutations() { const client = useQueryClient(); const refresh = () => void client.invalidateQueries({ queryKey: apKeys.all }); return { createVendor: useMutation({ mutationFn: api.createAccountingVendor, onSuccess: refresh }), createMapping: useMutation({ mutationFn: api.createAPMapping, onSuccess: refresh }), createBill: useMutation({ mutationFn: api.createAPBill, onSuccess: refresh }), submitBill: useMutation({ mutationFn: api.submitAPBill, onSuccess: refresh }), approveBill: useMutation({ mutationFn: api.approveAPBill, onSuccess: refresh }) }; }
