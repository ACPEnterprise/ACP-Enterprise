import { useAuth } from "../auth";

// Keep customer edits and cached reads inside the same authorization boundary.
export function useCustomerScope() {
  const { activeCompany, sessionId, permissionCodes } = useAuth();
  return JSON.stringify([
    sessionId,
    activeCompany?.id,
    activeCompany?.default_branch_id ?? activeCompany?.branches?.[0]?.id,
    activeCompany?.branches?.map(branch => branch.id).sort(),
    [...(permissionCodes ?? [])].sort(),
  ]);
}
