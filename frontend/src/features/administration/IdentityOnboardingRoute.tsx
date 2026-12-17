import axios from "axios";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router";

import {
  getRealRosterOnboardingPreview,
  onboardRealRosterEmployee,
  listWorkforceEmployees,
  type RealRosterOnboardingPreview,
} from "../../api/workforce";
import { useAuth } from "../../auth";
import { Alert, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, Input, Spinner } from "../../ui";
import {
  getIdentityOnboardingDelivery,
  getCanonicalRoleSyncPlan,
  applyCanonicalRoleSync,
  initiateEmployeeBetaOnboarding,
  matchSimpleEmployee,
  onboardSimpleEmployee,
  listRoles,
  reissueIdentityOnboarding,
  revokeIdentityOnboarding,
  type CompanyRole,
  type CanonicalRoleSyncPlan,
  type IdentityOnboardingDeliveryView,
  type IdentityOnboardingView,
} from "./api";

const ONBOARDING_PERMISSION = "COMPANY_IDENTITY_ONBOARDING_MANAGE";
const OPERATING_PROFILES = [
  { label: "ADMIN", roleCodes: [["COMPANY_ADMINISTRATOR", "ADMIN"]] },
  { label: "OFFICE_MANAGER", roleCodes: [["OFFICE_MANAGER"]] },
  { label: "OFFICE_STAFF", roleCodes: [["SERVICE_CSR", "CSR"]] },
  {
    label: "FIELD_TECH",
    roleCodes: [["TECHNICIAN"], ["ACP_EMPLOYEE_MOBILE"]],
  },
  {
    label: "FIELD_MANAGER",
    roleCodes: [["FIELD_MANAGER"], ["TECHNICIAN"], ["ACP_EMPLOYEE_MOBILE"], ["DISPATCHER"]],
  },
  { label: "HELPER", roleCodes: [["TECHNICIAN"], ["ACP_EMPLOYEE_MOBILE"]] },
] as const;
const SALES_DEMO_COMPANY_ID = "c36895cf-8a6f-5c31-a2ed-474dee8d0fc4";

function profileDisplayName(profile: string): string {
  if (profile === "ADMIN") return "Company Administrator";
  if (profile === "FIELD_TECH") return "Technician";
  if (profile === "HELPER") return "Helper";
  return profile === "FIELD_MANAGER" ? "Field Manager" : profile.replaceAll("_", " ");
}

function accessProfileValue(profile: string): "ADMINISTRATOR" | "OFFICE_MANAGER" | "OFFICE_STAFF" | "FIELD_MANAGER" | "FIELD_TECHNICIAN" | "HELPER" | "SALES_DEMO" {
  if (profile === "ADMIN") return "ADMINISTRATOR";
  if (profile === "FIELD_TECH") return "FIELD_TECHNICIAN";
  return profile as "ADMINISTRATOR" | "OFFICE_MANAGER" | "OFFICE_STAFF" | "FIELD_MANAGER" | "FIELD_TECHNICIAN" | "HELPER" | "SALES_DEMO";
}

type OperatingProfile = { label: string; roles: CompanyRole[] };
type Preparation =
  | { state: "loading" }
  | { state: "ready"; profiles: OperatingProfile[] }
  | { state: "blocked"; message: string; reconciliation?: CanonicalRoleSyncPlan };

function submissionMessage(error: unknown): string {
  if (axios.isAxiosError(error) && error.response?.status === 403) return "You are not authorized to add employees.";
  if (axios.isAxiosError(error) && error.response?.status === 409) return "This employee conflicts with an existing Company identity. Review the existing Team record before retrying.";
  if (axios.isAxiosError(error) && error.response?.status === 422) {
    const detail = error.response.data?.detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) return detail.map((item) => typeof item?.msg === "string" ? item.msg : "Invalid employee details.").join(" ");
  }
  return "The employee could not be created. Please retry or review the existing Team record.";
}

export function IdentityOnboardingRoute() {
  const [searchParams] = useSearchParams();
  const rosterKey = searchParams.get("roster");
  const { activeCompany, permissionCodes = [] } = useAuth();
  const authorized = permissionCodes.includes(ONBOARDING_PERMISSION);
  const canReconcileProfiles = permissionCodes.includes("COMPANY_PERMISSION_MANAGE");
  const branches = useMemo(() => activeCompany?.branches ?? [], [activeCompany]);
  const requestedBranch = searchParams.get("branch");
  const defaultBranch = branches.find((branch) => branch.code === requestedBranch)?.id ?? activeCompany?.default_branch_id ?? branches.find((branch) => branch.code === "MAIN")?.id ?? branches[0]?.id ?? "";
  const authoritativeName = searchParams.get("name")?.trim() ?? "";
  const nameParts = authoritativeName.split(/\s+/).filter(Boolean);
  const [branchId, setBranchId] = useState(defaultBranch);
  const [firstName, setFirstName] = useState(nameParts.slice(0, -1).join(" "));
  const [lastName, setLastName] = useState(nameParts.at(-1) ?? "");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [temporaryPasswordInput, setTemporaryPasswordInput] = useState("");
  const [confirmTemporaryPassword, setConfirmTemporaryPassword] = useState("");
  const [sendInvitation, setSendInvitation] = useState(false);
  const [requirePasswordChange, setRequirePasswordChange] = useState(true);
  const [profileLabel, setProfileLabel] = useState(searchParams.get("profile") ?? "FIELD_TECH");
  const [requestKey, setRequestKey] = useState(() => `employee-admin-${crypto.randomUUID()}`);
  const [preparation, setPreparation] = useState<Preparation>({ state: "loading" });
  const [readinessAttempt, setReadinessAttempt] = useState(0);
  const [submitting, setSubmitting] = useState(false);
  const [reconciling, setReconciling] = useState(false);
  const [message, setMessage] = useState<{ kind: "success" | "error"; text: string } | null>(null);
  const [onboarding, setOnboarding] = useState<IdentityOnboardingView | null>(null);
  const [temporaryPassword, setTemporaryPassword] = useState<string | null>(null);
  const [createdEmployeeName, setCreatedEmployeeName] = useState<string | null>(null);
  const [teamRefresh, setTeamRefresh] = useState<"idle" | "loading" | "found" | "missing" | "failed">("idle");
  const [delivery, setDelivery] = useState<IdentityOnboardingDeliveryView | null>(null);
  const [rosterPreview, setRosterPreview] = useState<RealRosterOnboardingPreview | null>(null);
  const [rosterPreviewError, setRosterPreviewError] = useState(false);
  const [confirmAccessProfile, setConfirmAccessProfile] = useState(false);
  const [matchPlan, setMatchPlan] = useState<import("./api").SimpleEmployeeMatchResponse | null>(null);
  const matchRequestSequence = useRef(0);

  const refreshCreatedEmployee = async (employeeId: string, displayName: string) => {
    setTeamRefresh("loading");
    try {
      const employees = await listWorkforceEmployees();
      const found = employees.some((employee) => employee.employee_id === employeeId);
      setTeamRefresh(found ? "found" : "missing");
      setCreatedEmployeeName(displayName);
    } catch {
      setTeamRefresh("failed");
    }
  };

  const invalidateMatch = () => {
    matchRequestSequence.current += 1;
    setMatchPlan(null);
  };

  useEffect(() => {
    if (!authorized || !rosterKey) return;
    let current = true;
    void getRealRosterOnboardingPreview(rosterKey).then((preview) => {
      if (!current) return;
      setRosterPreviewError(false);
      setRosterPreview(preview);
      setFirstName(preview.first_name);
      setLastName(preview.last_name);
      setEmail(preview.proposed_login_email);
      setProfileLabel(preview.operating_role);
      setBranchId(preview.source_branch_id);
    }).catch(() => {
      if (current) setRosterPreviewError(true);
    });
    return () => { current = false; };
  }, [authorized, rosterKey]);

  useEffect(() => {
    if (!authorized) return;
    let current = true;
    void listRoles().then((roles) => {
      if (!current) return;
      const systemRoles = roles.filter((role) => role.status === "active" && role.is_system);
      const profileCatalog = activeCompany?.id === SALES_DEMO_COMPANY_ID
        ? [...OPERATING_PROFILES, { label: "SALES_DEMO", roleCodes: [["SALES_DEMO"]] as const }]
        : OPERATING_PROFILES;
      const profiles = profileCatalog.flatMap((profile) => {
        const resolved = profile.roleCodes.map((alternatives) =>
          systemRoles.find((candidate) => alternatives.some((code) => code === candidate.code)),
        );
        return resolved.every((role): role is CompanyRole => Boolean(role))
          ? [{ label: profile.label, roles: resolved }]
          : [];
      });
      if (profiles.length !== profileCatalog.length) {
        void getCanonicalRoleSyncPlan().then((reconciliation) => {
          if (!current) return;
          const unavailable = OPERATING_PROFILES
            .filter((profile) => !profiles.some((candidate) => candidate.label === profile.label))
            .map((profile) => profile.label.replaceAll("_", " "));
          setPreparation({
            state: "blocked",
            message: `Approved Employee operating profiles require canonical role reconciliation: ${unavailable.join(", ")}.`,
            reconciliation,
          });
        }).catch(() => {
          if (current) setPreparation({ state: "blocked", message: "Approved Employee operating profiles are unavailable and reconciliation readiness could not be verified." });
        });
        return;
      }
      setPreparation({ state: "ready", profiles });
    }).catch(() => {
      if (current) setPreparation({ state: "blocked", message: "Employee onboarding readiness could not be verified." });
    });
    return () => { current = false; };
  }, [activeCompany?.id, authorized, readinessAttempt]);

  if (!authorized) return <Alert variant="danger" announcement="assertive">You are not authorized to add employees.</Alert>;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const selectedProfile = preparation.state === "ready"
      ? preparation.profiles.find((profile) => profile.label === profileLabel)
      : undefined;
    const invitationMode = sendInvitation || Boolean(rosterPreview);
    if (!selectedProfile || !branchId || !email.trim() || !firstName.trim() || !lastName.trim() || (!invitationMode && (!temporaryPasswordInput || temporaryPasswordInput !== confirmTemporaryPassword))) return;
    setSubmitting(true);
    setMessage(null);
    try {
      if (rosterKey && rosterPreview) {
        const created = await onboardRealRosterEmployee(rosterKey, {
          confirmed_source_employee_id: rosterPreview.source_employee_id,
          confirmed_login_email: email.trim(),
          confirm_access_profile: confirmAccessProfile,
        });
        setOnboarding(created);
        if (created.status === "invited") {
          setDelivery(await getIdentityOnboardingDelivery(created.id));
          setMessage({ kind: "success", text: "Source Employee bound and invited. Delivery status is shown below." });
        } else {
          setDelivery(null);
          setMessage({ kind: "success", text: "Source Employee was bound to the existing active login. No duplicate invitation was sent." });
        }
        return;
      }
      if (sendInvitation) {
        const created = await initiateEmployeeBetaOnboarding({
          request_key: requestKey,
          branch_id: branchId,
          first_name: firstName.trim(),
          last_name: lastName.trim(),
          display_name: `${firstName.trim()} ${lastName.trim()}`,
          employee_type: "employee",
          employee_number_prefix: "EMP-",
          employee_number_width: 4,
          role_ids: selectedProfile.roles.map((role) => role.id),
          additional_permission_ids: [],
          login_email: email.trim(),
          require_password_change: false,
        });
        setOnboarding(created);
        setTemporaryPassword(null);
        setDelivery(await getIdentityOnboardingDelivery(created.id));
        setCreatedEmployeeName(`${firstName.trim()} ${lastName.trim()}`);
        setTeamRefresh("idle");
        setMessage({ kind: "success", text: "Employee created and invited. The employee must use the single-use activation link to create a password." });
        setFirstName(""); setLastName(""); setEmail(""); setPhone("");
        setRequestKey(`employee-admin-${crypto.randomUUID()}`);
        return;
      }
      const requestSequence = ++matchRequestSequence.current;
      setMatchPlan(null);
      const match = await matchSimpleEmployee({ branch_id: branchId, first_name: firstName.trim(), last_name: lastName.trim(), email: email.trim(), phone: phone.trim() || undefined });
      if (requestSequence !== matchRequestSequence.current) return;
      if (match.outcome !== "NONE") {
        setMatchPlan(match);
        setMessage(null);
        return;
      }
      const created = await onboardSimpleEmployee({
        request_key: requestKey,
        branch_id: branchId,
        first_name: firstName.trim(),
        last_name: lastName.trim(),
        email: email.trim(),
        phone: phone.trim() || undefined,
        access_profile: accessProfileValue(profileLabel),
        temporary_password: temporaryPasswordInput,
        confirm_temporary_password: confirmTemporaryPassword,
        require_password_change: requirePasswordChange,
      });
      const view: IdentityOnboardingView = { id: created.onboarding_request_id, employee_id: created.employee_id, membership_id: created.membership_id, branch_id: created.branch_id, masked_login: email.trim(), status: created.status };
      setOnboarding(view);
      setTemporaryPassword(created.temporary_password);
      setCreatedEmployeeName(`${firstName.trim()} ${lastName.trim()}`);
      setTeamRefresh("idle");
      setDelivery(null);
      setFirstName(""); setLastName(""); setEmail(""); setPhone("");
      setTemporaryPasswordInput(""); setConfirmTemporaryPassword("");
      setRequestKey(`employee-admin-${crypto.randomUUID()}`);
      setMessage({ kind: "success", text: "Employee created and activated. The temporary password is shown once below." });
      void refreshCreatedEmployee(created.employee_id, `${firstName.trim()} ${lastName.trim()}`);
    } catch (error) {
      setMessage({ kind: "error", text: submissionMessage(error) });
    } finally {
      setSubmitting(false);
    }
  };

  const confirmExistingHistory = async () => {
    if (!matchPlan || matchPlan.outcome !== "SINGLE" || !matchPlan.candidates[0] || !branchId || !firstName.trim() || !lastName.trim()) return;
    setSubmitting(true);
    try {
      const linked = await onboardSimpleEmployee({
        request_key: requestKey,
        branch_id: branchId,
        first_name: firstName.trim(),
        last_name: lastName.trim(),
        email: email.trim(),
        phone: phone.trim() || undefined,
        access_profile: accessProfileValue(profileLabel),
        temporary_password: temporaryPasswordInput,
        confirm_temporary_password: confirmTemporaryPassword,
        require_password_change: requirePasswordChange,
      });
      const view: IdentityOnboardingView = { id: linked.onboarding_request_id, employee_id: linked.employee_id, membership_id: linked.membership_id, branch_id: linked.branch_id, masked_login: email.trim(), status: linked.status };
      setOnboarding(view);
      setTemporaryPassword(linked.temporary_password);
      setCreatedEmployeeName(`${firstName.trim()} ${lastName.trim()}`);
      setTeamRefresh("idle");
      setDelivery(null);
      setMatchPlan(null);
      setMessage({ kind: "success", text: "Employee created and activated. The temporary password is shown once below." });
      void refreshCreatedEmployee(linked.employee_id, `${firstName.trim()} ${lastName.trim()}`);
    } catch (error) {
      setMessage({ kind: "error", text: submissionMessage(error) });
    } finally { setSubmitting(false); }
  };

  const reconcileProfiles = async () => {
    if (preparation.state !== "blocked" || !preparation.reconciliation?.safe_to_apply) return;
    setReconciling(true);
    setMessage(null);
    try {
      await applyCanonicalRoleSync(preparation.reconciliation.plan_digest);
      setPreparation({ state: "loading" });
      setReadinessAttempt((value) => value + 1);
      setMessage({ kind: "success", text: "Approved Employee operating profiles are ready." });
    } catch {
      setMessage({ kind: "error", text: "Operating-profile reconciliation was not applied. Review the protected role conflict in Administration." });
    } finally {
      setReconciling(false);
    }
  };

  const updateInvitation = async (operation: "reissue" | "revoke") => {
    if (!onboarding) return;
    setSubmitting(true);
    try {
      const updated = operation === "reissue" ? await reissueIdentityOnboarding(onboarding.id) : await revokeIdentityOnboarding(onboarding.id);
      setOnboarding(updated);
      setDelivery(await getIdentityOnboardingDelivery(updated.id));
    } catch (error) {
      setMessage({ kind: "error", text: submissionMessage(error) });
    } finally { setSubmitting(false); }
  };

  return <div className="mx-auto w-full max-w-2xl space-y-ui-5 pb-ui-8">
    <header><h1 className="text-heading-m">Workforce / Add Employee</h1><p className="mt-ui-2 text-body-s text-content-muted">Create and activate an employee inside TwelveHats. Email invitations are optional and never required.</p></header>
    {message && <Alert variant={message.kind === "success" ? "success" : "danger"} announcement={message.kind === "success" ? "polite" : "assertive"}>{message.text}</Alert>}
    {rosterPreviewError && <Alert variant="danger">The exact source Employee is not ready for onboarding. No Employee or invitation was created.</Alert>}
    {rosterKey && !rosterPreview && !rosterPreviewError && <Spinner label="Loading exact source Employee" />}
    {rosterPreview && <Alert variant="information"><strong>{rosterPreview.display_name}</strong> · HCP {rosterPreview.source_employee_id} · {rosterPreview.source_login_email} · {rosterPreview.source_branch_code}. This source identity is locked; ACP will activate the existing deterministic Employee instead of creating a duplicate.</Alert>}
    <Card><CardHeader><CardTitle>{rosterPreview ? "Activate Source Employee" : "Add Employee"}</CardTitle><CardDescription>{rosterPreview ? "The preserved source identity is read-only. Confirm the canonical access profile before issuing its single-use invitation." : "Standard role permissions and Company scope are applied automatically. The employee becomes active immediately with a one-time temporary credential. Duplicate identities fail safely."}</CardDescription></CardHeader><CardContent>
      {preparation.state === "loading" ? <Spinner label="Checking Employee onboarding readiness" /> : preparation.state === "blocked" ? <Alert variant="danger"><div className="space-y-ui-3"><p>{preparation.message}</p>{preparation.reconciliation && !preparation.reconciliation.safe_to_apply && <p>A protected role identity conflict requires review. No role will be replaced automatically.</p>}<div className="flex flex-wrap gap-ui-3">{preparation.reconciliation?.safe_to_apply && canReconcileProfiles && <Button loading={reconciling} loadingLabel="Preparing profiles" onClick={() => void reconcileProfiles()}>Prepare approved profiles</Button>}<Button variant="secondary" onClick={() => { setPreparation({ state: "loading" }); setReadinessAttempt((value) => value + 1); }}>Retry readiness</Button>{(!preparation.reconciliation?.safe_to_apply || !canReconcileProfiles) && <Link className="text-link" to="/administration">Review protected roles</Link>}</div></div></Alert> :
        <form className="space-y-ui-4" onSubmit={(event) => void submit(event)}>
          <div className="grid gap-ui-3 sm:grid-cols-2">
            <label className="block space-y-ui-2"><span className="text-body-s font-semibold">First name</span><Input value={firstName} onChange={(event) => { invalidateMatch(); setFirstName(event.target.value); }} readOnly={Boolean(rosterPreview)} required /></label>
            <label className="block space-y-ui-2"><span className="text-body-s font-semibold">Last name</span><Input value={lastName} onChange={(event) => { invalidateMatch(); setLastName(event.target.value); }} readOnly={Boolean(rosterPreview)} required /></label>
          </div>
          <div className="grid gap-ui-3 sm:grid-cols-2"><label className="block space-y-ui-2"><span className="text-body-s font-semibold">Email</span><Input aria-label="Email" type="email" autoComplete="off" value={email} onChange={(event) => { invalidateMatch(); setEmail(event.target.value); }} required /></label><label className="block space-y-ui-2"><span className="text-body-s font-semibold">Phone</span><Input aria-label="Phone" type="tel" autoComplete="tel" value={phone} onChange={(event) => { invalidateMatch(); setPhone(event.target.value); }} placeholder="(555) 555-5555" /></label></div>
          {!rosterPreview && <label className="flex items-start gap-ui-2 text-body-s"><input type="checkbox" checked={sendInvitation} onChange={(event) => { setSendInvitation(event.target.checked); setTemporaryPasswordInput(""); setConfirmTemporaryPassword(""); }} /><span>Send an activation invitation instead of setting a temporary password. The employee will create their own password.</span></label>}
          {!sendInvitation && !rosterPreview && <><div className="grid gap-ui-3 sm:grid-cols-2"><label className="block space-y-ui-2"><span className="text-body-s font-semibold">Temporary password</span><Input aria-label="Temporary password" type="password" autoComplete="new-password" minLength={12} value={temporaryPasswordInput} onChange={(event) => setTemporaryPasswordInput(event.target.value)} required /><span className="text-body-xs text-content-muted">At least 12 characters.</span></label><label className="block space-y-ui-2"><span className="text-body-s font-semibold">Confirm temporary password</span><Input aria-label="Confirm temporary password" type="password" autoComplete="new-password" minLength={12} value={confirmTemporaryPassword} onChange={(event) => setConfirmTemporaryPassword(event.target.value)} required aria-invalid={Boolean(confirmTemporaryPassword && temporaryPasswordInput !== confirmTemporaryPassword)} /></label></div><label className="flex items-center gap-ui-2 text-body-s"><input type="checkbox" checked={requirePasswordChange} onChange={(event) => setRequirePasswordChange(event.target.checked)} />Require password change on next login</label>{confirmTemporaryPassword && temporaryPasswordInput !== confirmTemporaryPassword && <p className="text-body-xs text-danger">Temporary passwords must match.</p>}</>}
          <label className="block space-y-ui-2"><span className="text-body-s font-semibold">Access profile</span><select aria-label="Access profile" className="min-h-11 w-full rounded-md border border-stroke bg-surface px-ui-3" value={profileLabel} onChange={(event) => { invalidateMatch(); setProfileLabel(event.target.value); }} disabled={Boolean(rosterPreview)} required>{preparation.profiles.map((profile) => <option key={profile.label} value={profile.label}>{profileDisplayName(profile.label)}</option>)}</select></label>
          <label className="block space-y-ui-2"><span className="text-body-s font-semibold">Branch</span><select className="min-h-11 w-full rounded-md border border-stroke bg-surface px-ui-3" value={branchId} onChange={(event) => { invalidateMatch(); setBranchId(event.target.value); }} disabled={Boolean(rosterPreview)} required><option value="" disabled>Select a Branch</option>{branches.map((branch) => <option key={branch.id} value={branch.id}>{branch.name}{branch.code === "MAIN" ? " (MAIN)" : ""}</option>)}</select></label>
          {rosterPreview && <label className="flex items-start gap-ui-3 rounded-lg border border-stroke p-ui-3 text-body-s"><input className="mt-1" type="checkbox" checked={confirmAccessProfile} onChange={(event) => setConfirmAccessProfile(event.target.checked)} /><span>I confirm the <strong>{rosterPreview.operating_role.replaceAll("_", " ")}</strong> access profile ({rosterPreview.required_role_codes.join(", ")}) for this exact source Employee.</span></label>}
          <Button type="submit" loading={submitting} loadingLabel="Creating employee" disabled={submitting || !branchId || !profileLabel || !firstName.trim() || !lastName.trim() || !email.trim() || ((!sendInvitation && !rosterPreview) && (!temporaryPasswordInput || temporaryPasswordInput !== confirmTemporaryPassword)) || (Boolean(rosterPreview) && !confirmAccessProfile)}>{rosterPreview ? "Confirm Source & Send Invite" : sendInvitation ? "Create Employee & Send Invite" : "Create Employee"}</Button>
        </form>}
    </CardContent></Card>
    {matchPlan && <Card className="border-action-primary"><CardHeader><CardTitle>{matchPlan.outcome === "SINGLE" ? "Existing employee history found" : "Multiple existing employee records found"}</CardTitle><CardDescription>{matchPlan.outcome === "SINGLE" ? "Would you like to link this employee to the existing history?" : "This employee needs a quick identity choice before an invitation can be sent."}</CardDescription></CardHeader><CardContent className="space-y-ui-3">{matchPlan.outcome === "AMBIGUOUS" && <ul className="list-disc pl-5 text-body-s">{matchPlan.candidates.map((candidate) => <li key={candidate.employee_id}>Existing Employee {candidate.employee_id}{candidate.source_employee_id ? ` · source ${candidate.source_employee_id}` : ""}</li>)}</ul>}<div className="flex gap-ui-3">{matchPlan.outcome === "SINGLE" && <Button loading={submitting} onClick={() => void confirmExistingHistory()}>Link &amp; Continue</Button>}<Button variant="secondary" disabled={submitting} onClick={() => setMatchPlan(null)}>Cancel</Button></div></CardContent></Card>}
    {onboarding && <Card><CardHeader><CardTitle>{onboarding.status === "invited" ? "Employee created and invited" : "Employee created and activated"}</CardTitle><CardDescription>{onboarding.status === "invited" ? "The employee must use the single-use activation link to create a password." : "The employee can sign in immediately. No invitation or email delivery is required."}</CardDescription></CardHeader><CardContent className="space-y-ui-3"><p><strong>Branch:</strong> {branches.find((branch) => branch.id === onboarding.branch_id)?.name ?? "Selected branch"}</p><p><strong>Access profile:</strong> {profileDisplayName(profileLabel)}</p>{teamRefresh === "loading" && <p role="status" className="text-body-s">Refreshing Employee list…</p>}{teamRefresh === "found" && <p role="status" className="text-body-s text-status-success"><strong>Employee list refreshed:</strong> {createdEmployeeName} is visible in Team.</p>}{teamRefresh === "missing" && <Alert variant="danger">The create transaction succeeded, but the Employee list did not return the new Employee. Do not retry; refresh Team and review the onboarding receipt.</Alert>}{teamRefresh === "failed" && <Alert variant="danger">The create transaction succeeded, but Team could not be refreshed. The Employee remains committed; review the onboarding receipt before retrying.</Alert>}{temporaryPassword && <div className="rounded-lg border border-action-primary bg-surface p-ui-3"><p className="font-semibold">Temporary password — shown once</p><p className="mt-ui-1 text-body-xs text-content-muted">Share this securely with the employee. It is not stored or sent by email. The employee can change it in Account / Security.</p><code className="mt-ui-2 block break-all text-heading-s">{temporaryPassword}</code></div>}<div className="flex flex-wrap gap-ui-3"><Link className="text-link" to={`/employees?employee=${onboarding.employee_id}`}>View Employee</Link><Button variant="secondary" onClick={() => { setOnboarding(null); setTemporaryPassword(null); setCreatedEmployeeName(null); setTeamRefresh("idle"); setDelivery(null); setMessage(null); setMatchPlan(null); setFirstName(""); setLastName(""); setEmail(""); setPhone(""); setSendInvitation(false); }}>Add Another Employee</Button></div></CardContent></Card>}
    {onboarding && delivery && <Card><CardHeader><CardTitle>Invitation status</CardTitle><CardDescription>Invitation and email delivery are tracked separately. Queued is not delivered.</CardDescription></CardHeader><CardContent className="space-y-ui-4"><dl className="grid gap-ui-3 text-body-s sm:grid-cols-2"><div><dt className="text-content-muted">Account</dt><dd className="font-semibold">{onboarding.status.replaceAll("_", " ")}</dd></div><div><dt className="text-content-muted">Invitation</dt><dd className="font-semibold">{delivery.invitation_status.replaceAll("_", " ")}</dd></div><div><dt className="text-content-muted">Email delivery</dt><dd className="font-semibold">{delivery.delivery_status.replaceAll("_", " ")}</dd></div><div><dt className="text-content-muted">Provider</dt><dd className="font-semibold">{delivery.provider_reference_present ? "Accepted" : "Not accepted"}</dd></div></dl>{delivery.last_error_code && <Alert variant="warning">Invitation delivery requires attention: {delivery.last_error_code.replaceAll("_", " ")}.</Alert>}<p className="text-body-xs text-content-muted">The employee receives an expiring, single-use activation link and creates their own password.</p><div className="flex gap-ui-3"><Button variant="secondary" loading={submitting} onClick={() => void updateInvitation("reissue")}>Reissue invitation</Button><Button variant="secondary" loading={submitting} onClick={() => void updateInvitation("revoke")}>Revoke invitation</Button></div></CardContent></Card>}
    <div className="flex gap-ui-4"><Link className="text-link" to="/employees">View Team</Link><Link className="text-link" to="/administration">Advanced Administration</Link></div>
  </div>;
}
