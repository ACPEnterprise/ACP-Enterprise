import { apiClient } from "./client";
import type { APBill, APAgingItem, AccountingVendor, CreateVendorInput } from "../types/accountsPayable";
const root = "/api/v1/accounts-payable";
export const getAPAging = async (asOf: string): Promise<APAgingItem[]> => (await apiClient.get<APAgingItem[]>(`${root}/aging`, { params: { as_of: asOf } })).data;
export const createAccountingVendor = async (input: CreateVendorInput): Promise<AccountingVendor> => (await apiClient.post<AccountingVendor>(`${root}/vendors`, input)).data;
export const getAccountingVendors = async (): Promise<AccountingVendor[]> => (await apiClient.get<AccountingVendor[]>(`${root}/vendors`)).data;
export const getAPBills = async (): Promise<APBill[]> => (await apiClient.get<APBill[]>(`${root}/bills`)).data;
export const submitAPBill = async (bill: APBill): Promise<APBill> => (await apiClient.post<APBill>(`${root}/bills/${bill.id}/submit`, { expected_version: bill.version })).data;
export const approveAPBill = async (bill: APBill): Promise<APBill> => (await apiClient.post<APBill>(`${root}/bills/${bill.id}/approve`, { expected_version: bill.version })).data;
