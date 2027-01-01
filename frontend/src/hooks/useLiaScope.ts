import { useAuth } from "../auth";

// Scope in-memory turns and briefing queries to the active authorization.
export function useLiaScope() {
  const { user, activeCompany, permissionCodes } = useAuth();
  return JSON.stringify([
    user?.id, activeCompany?.id, activeCompany?.membership_id,
    activeCompany?.default_branch_id, activeCompany?.has_all_branch_access,
    activeCompany?.branches.map(branch => branch.id), permissionCodes,
  ]);
}
