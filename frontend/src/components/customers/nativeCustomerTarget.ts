export type NativeBinding = {
  customer_evidence_disposition?: string;
  native_customer_id?: string | null;
  native_link_status?: "linked" | "unlinked" | "ambiguous" | "unavailable";
};

export function nativeCustomerTarget(match: NativeBinding) {
  const id = match.native_customer_id;
  if (match.native_link_status !== undefined && match.native_link_status !== "linked") return null;
  return typeof id === "string" && /^[a-zA-Z0-9_-]+$/.test(id) ? id : null;
}

export function nativeLinkNotice(match: NativeBinding) {
  if (match.native_link_status === "ambiguous") return "Customer link withheld for reconciliation.";
  if (match.native_link_status === "unlinked") return "No linked customer in this branch.";
  return "Customer link unavailable. Run the search again to retry.";
}
