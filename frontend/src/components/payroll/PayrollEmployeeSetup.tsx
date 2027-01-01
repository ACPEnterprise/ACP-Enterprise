import axios from "axios";
import { useState, type FormEvent } from "react";

import { useHasPermission } from "../../auth";
import { draftPayrollInput } from "../../api/payroll";
import { usePayrollEmployeeSetup } from "../../hooks/usePayroll";
import { Alert, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, Field, Input, Spinner } from "../../ui";

const savedLabel = (inputs: PayrollEmployeeSetup["inputs"], key: string) =>
  inputs.some((item) => item.key === key && item.lifecycle === "approved") ? "Saved" : "Not saved";

const compensationStatus = (lifecycle: string) => {
  switch (lifecycle) {
    case "approved": return "Approved";
    case "superseded": return "Superseded";
    case "retired": return "Retired";
    default: return "Draft";
  }
};

const compensationAmount = (compensation: Record<string, unknown>) => {
  const amount = compensation.compensation_type === "salaried"
    ? compensation.salary_amount
    : compensation.hourly_rate;
  if (amount === null || amount === undefined || amount === "") return "Amount not entered";
  const formatted = Number(amount).toLocaleString("en-US", { style: "currency", currency: "USD" });
  return compensation.compensation_type === "salaried"
    ? `${formatted} ${String(compensation.salary_frequency || "salary")}`
    : `${formatted} per hour`;
};

function ordinaryError(error: unknown, field: string) {
  if (axios.isAxiosError(error) && error.response?.status === 503) {
    return "Secure payroll storage is not available. Ask an administrator to enable secure payroll storage before saving this information.";
  }
  if (axios.isAxiosError(error) && error.response?.status === 403) {
    return `You do not have permission to save ${field}. Ask an authorized payroll administrator.`;
  }
  return `${field} was not saved. Check the highlighted entries and try again.`;
}

type PayrollEmployeeSetup = {
  inputs: Array<{ key: string; lifecycle: string }>;
};

const inputBody = (key: string, value: string, effectiveStart: string, reason: string) => ({
  domain: key.startsWith("deduction_") ? "deduction" as const : "tax" as const,
  authority_key: key,
  applicability: "required" as const,
  effective_start: effectiveStart,
  jurisdiction_reference: null,
  calculation_basis: null,
  priority: null,
  public_parameters: {},
  protected_values: { value },
  audit_reason: reason,
});

export function PayrollEmployeeSetup({ employeeId, payPeriodId }: { employeeId: string; payPeriodId: string | null }) {
  const canReadCompensation = useHasPermission("COMPANY_PAYROLL_COMPENSATION_READ");
  const canReadTax = useHasPermission("COMPANY_PAYROLL_TAX_AUTHORITY_READ");
  const canReadDeduction = useHasPermission("COMPANY_PAYROLL_DEDUCTION_AUTHORITY_READ");
  const canRead = canReadCompensation || canReadTax || canReadDeduction;
  const canComp = useHasPermission("COMPANY_PAYROLL_COMPENSATION_MANAGE");
  const canTax = useHasPermission("COMPANY_PAYROLL_TAX_AUTHORITY_MANAGE");
  const canDeduction = useHasPermission("COMPANY_PAYROLL_DEDUCTION_AUTHORITY_MANAGE");
  const canApproveCompensation = useHasPermission("COMPANY_PAYROLL_COMPENSATION_APPROVE");
  const canApproveInput = useHasPermission("COMPANY_PAYROLL_TAX_AUTHORITY_APPROVE") || useHasPermission("COMPANY_PAYROLL_DEDUCTION_AUTHORITY_APPROVE");
  const setup = usePayrollEmployeeSetup(employeeId, payPeriodId, canRead);
  const [message, setMessage] = useState("");
  const [messageKind, setMessageKind] = useState<"information" | "danger" | "success">("information");
  const [saving, setSaving] = useState(false);

  if (!canRead) return <Alert variant="warning">Payroll settings are not available for this employee.</Alert>;
  if (setup.query.isPending) return <Spinner label="Loading payroll settings" />;
  if (setup.query.isError || !setup.query.data) return <Alert variant="danger">Payroll settings could not be loaded. No information was changed.</Alert>;
  const value = setup.query.data;
  const inputs = value.inputs as PayrollEmployeeSetup["inputs"];
  const sourceEvidence = setup.sourceEvidence?.data?.evidence;
  const sourceDate = setup.sourceEvidence?.data?.source_as_of;
  const currentCompensation = [...value.compensations].sort((left, right) => right.version - left.version)[0];
  const sourceCompensationType = currentCompensation?.compensation_type === "salaried" || sourceEvidence?.compensation_type === "salaried"
    ? "salaried"
    : currentCompensation?.compensation_type === "commission_only" || sourceEvidence?.compensation_type === "commission_only"
      ? "commission_only"
      : "hourly";
  const sourceAmount = currentCompensation
    ? (currentCompensation.compensation_type === "salaried" ? currentCompensation.salary_amount : currentCompensation.hourly_rate)
    : (sourceEvidence?.compensation_type === "salaried" ? sourceEvidence.salary_amount : sourceEvidence?.hourly_rate);
  const sourceSalaryFrequency = currentCompensation?.salary_frequency ?? sourceEvidence?.salary_frequency;
  const exactSourceFilingStatus = sourceEvidence?.w4_filing_status === "Head of Household"
    ? "head_of_household"
    : sourceEvidence?.w4_filing_status === "Married Filing Jointly or Qualifying Surviving Spouse"
      ? "married_filing_jointly"
      : sourceEvidence?.w4_filing_status === "Single"
        ? "single_or_married_filing_separately"
        : undefined;
  const saveInput = async (key: string, inputValue: string, effectiveStart: string, field: string) => {
    setMessage(""); setSaving(true);
    try {
      await draftPayrollInput(employeeId, inputBody(key, inputValue, effectiveStart, `Saved from Payroll Settings: ${field}`));
      await setup.query.refetch();
      setMessage(`${field} saved. It will be reused for payroll after the required approval.`);
      setMessageKind("success");
    } catch (error) {
      setMessage(ordinaryError(error, field));
      setMessageKind("danger");
    } finally { setSaving(false); }
  };
  const saveInputs = async (values: Array<[string, string]>, effectiveStart: string, field: string) => {
    setMessage(""); setSaving(true);
    try {
      for (const [key, inputValue] of values) {
        await draftPayrollInput(employeeId, inputBody(key, inputValue, effectiveStart, `Saved from Payroll Settings: ${field}`));
      }
      await setup.query.refetch();
      setMessage(`${field} saved. It will be reused for payroll after the required approval.`);
      setMessageKind("success");
    } catch (error) {
      setMessage(ordinaryError(error, field));
      setMessageKind("danger");
    } finally { setSaving(false); }
  };
  const saveW4 = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const effectiveStart = String(data.get("effective_start"));
    const fields = [
      ["w4_filing_status", String(data.get("filing_status"))],
      ["w4_step_2", data.get("step_2") === "on" ? "true" : "false"],
      ["w4_step_3", String(data.get("step_3") || "0")],
      ["w4_step_4a", String(data.get("step_4a") || "0")],
      ["w4_step_4b", String(data.get("step_4b") || "0")],
      ["w4_step_4c", String(data.get("step_4c") || "0")],
    ];
    setMessage(""); setSaving(true);
    try {
      for (const [key, inputValue] of fields) {
        await draftPayrollInput(employeeId, inputBody(key, inputValue, effectiveStart, "Saved federal W-4 election"));
      }
      await setup.query.refetch();
      setMessage("Federal W-4 saved. It will be reused for payroll after the required approval.");
      setMessageKind("success");
    } catch (error) {
      setMessage(ordinaryError(error, "Federal W-4"));
      setMessageKind("danger");
    } finally { setSaving(false); }
  };
  const saveCompensation = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault(); setMessage("");
    const data = new FormData(event.currentTarget);
    const submitter = (event.nativeEvent as SubmitEvent).submitter as HTMLButtonElement | null;
    const saveAndApprove = submitter?.value === "save-and-approve";
    try {
      const draft = await setup.draftCompensation.mutateAsync({
        effective_start: String(data.get("effective_start")),
        compensation_type: String(data.get("compensation_type")) as "hourly" | "salaried",
        additional_earning_types: data.get("commission") === "on" ? ["commission"] : [],
        hourly_rate: data.get("compensation_type") === "hourly" ? String(data.get("amount")) : null,
        salary_amount: data.get("compensation_type") === "salaried" ? String(data.get("amount")) : null,
        salary_frequency: data.get("compensation_type") === "salaried" ? String(data.get("salary_frequency")) : null,
        audit_reason: String(data.get("audit_reason")),
      });
      if (saveAndApprove && canApproveCompensation) {
        const draftId = String((draft as { id?: string }).id || "");
        if (!draftId) throw new Error("The saved compensation draft did not return an approval identifier.");
        await setup.approveCompensation.mutateAsync(draftId);
        setMessage("Compensation saved and approved. It is available to payroll calculation from the effective date.");
      } else {
        setMessage("Compensation saved as a draft. Review it below and approve it before calculation.");
      }
      setMessageKind("success");
    } catch (error) { setMessage(ordinaryError(error, "Compensation")); setMessageKind("danger"); }
  };
  const approveCompensation = async (authorityId: string) => {
    setMessage("");
    try {
      await setup.approveCompensation.mutateAsync(authorityId);
      setMessage("Compensation approved. It is available to payroll calculation from the effective date.");
      setMessageKind("success");
    } catch (error) {
      setMessage(axios.isAxiosError(error) && error.response?.status === 403
        ? "This compensation could not be approved by the current user. Use a different authorized approver or update the company approval policy."
        : "Compensation could not be approved. Review the effective date and any overlapping approved pay settings.");
      setMessageKind("danger");
    }
  };
  const latest = (key: string) => inputs.find((item) => item.key === key);
  return <Card id={`payroll-settings-${employeeId}`} className="primary-work-panel">
    <CardHeader><CardTitle>{value.employee_name}</CardTitle><CardDescription>{value.employee_number} · settings are retained and reused until changed</CardDescription></CardHeader>
    <CardContent className="space-y-6">
      {message && <Alert variant={messageKind}>{message}</Alert>}
      {payPeriodId && setup.readiness.data && <Alert variant={setup.readiness.data.status === "READY_FOR_PAYROLL" ? "success" : "warning"} title="Payroll readiness for selected week">
        {setup.readiness.data.exact_blockers.length ? "Some information still needs attention before calculation." : "This employee has the required approved information for the selected week."}
      </Alert>}
      {sourceEvidence && <div className="rounded-lg border border-stroke bg-surface-subtle p-4" aria-label="QuickBooks source information">
        <h3 className="font-semibold">QuickBooks information found for review</h3>
        <p className="mt-1 text-sm text-content-muted">Reported as of {sourceDate ?? "the source export date"}. This information is prefilled for review only and is not approved payroll authority.</p>
        <div className="mt-3 grid gap-2 text-sm sm:grid-cols-2">
          <p><strong>Reported pay:</strong> {sourceEvidence.hourly_rate ? `${sourceEvidence.hourly_rate} per hour` : sourceEvidence.salary_amount ? `${sourceEvidence.salary_amount} ${sourceEvidence.salary_frequency ?? "salary"}` : "Not reported"}</p>
          <p><strong>Reported W-4:</strong> {sourceEvidence.w4_filing_status ?? "Not reported"}</p>
          <p><strong>Reported deduction:</strong> {sourceEvidence.reported_deduction ?? "None reported"}</p>
          <p><strong>Reported credits:</strong> {sourceEvidence.w4_dependents_amount ?? "Not reported"}</p>
        </div>
        {setup.sourceEvidence?.data?.missing_fields?.length ? <p className="mt-3 text-sm text-content-muted">Still needed: {setup.sourceEvidence.data.missing_fields.join("; ")}.</p> : null}
      </div>}
      {canComp && <form key={`compensation-${sourceDate ?? "none"}-${value.compensations.length}`} className="grid gap-3 rounded-lg border border-stroke p-4 md:grid-cols-2" onSubmit={saveCompensation}>
        <h3 className="md:col-span-2 font-semibold">Pay and earnings</h3>
        <Field label="Pay basis"><select name="compensation_type" defaultValue={sourceCompensationType} className="w-full rounded-lg border border-stroke bg-surface p-3"><option value="hourly">Hourly</option><option value="salaried">Salary</option><option value="commission_only">Commission only</option></select></Field>
        <Field label="Hourly rate or salary"><Input name="amount" type="number" min="0.01" step="0.01" defaultValue={sourceAmount == null ? undefined : String(sourceAmount)} required /></Field>
        <label className="flex items-center gap-2"><input name="commission" type="checkbox" /> Commission is part of this employee’s pay</label>
        <Field label="Effective date"><Input name="effective_start" type="date" required /></Field>
        <Field label="Salary frequency"><select name="salary_frequency" defaultValue={sourceSalaryFrequency == null ? "weekly" : String(sourceSalaryFrequency)} className="w-full rounded-lg border border-stroke bg-surface p-3"><option value="weekly">Weekly</option><option value="annual">Annual</option></select></Field>
        <Field label="Why are you changing this?"><Input name="audit_reason" required /></Field>
        <div className="flex flex-wrap gap-2 md:col-span-2">
          <Button type="submit" name="compensation_action" value="save" disabled={setup.draftCompensation.isPending || setup.approveCompensation.isPending}>Save pay settings</Button>
          {canApproveCompensation && <Button type="submit" name="compensation_action" value="save-and-approve" disabled={setup.draftCompensation.isPending || setup.approveCompensation.isPending}>Save and approve</Button>}
        </div>
      </form>}
      {value.compensations.length ? <div className="space-y-2" aria-label="Compensation history">
        <h3 className="font-semibold">Compensation history</h3>
        {value.compensations.map((compensation) => {
          const lifecycle = String(compensation.lifecycle || "draft");
          const effectiveStart = String(compensation.effective_start || "");
          const effectiveEnd = compensation.effective_end ? ` through ${String(compensation.effective_end)}` : " onward";
          return <div key={compensation.id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-stroke p-3">
            <div>
              <p className="font-medium">{compensationStatus(lifecycle)} · {compensationAmount(compensation)}</p>
              <p className="text-sm text-content-muted">Effective {effectiveStart}{effectiveEnd} · Version {String(compensation.version || "1")}</p>
            </div>
            {lifecycle === "draft" && canApproveCompensation && <Button type="button" onClick={() => void approveCompensation(compensation.id)} disabled={setup.approveCompensation.isPending}>Approve compensation</Button>}
          </div>;
        })}
      </div> : <p className="text-sm text-content-muted">No verified pay settings are present. Enter them once above; missing pay is never treated as zero.</p>}
      {canTax && <form key={`w4-${sourceDate ?? "none"}`} className="grid gap-3 rounded-lg border border-stroke p-4 md:grid-cols-2" onSubmit={saveW4}>
        <h3 className="md:col-span-2 font-semibold">Federal W-4</h3>
        <p className="md:col-span-2 text-sm text-content-muted">Enter the employee’s current W-4. Historical withholding does not determine these elections.</p>
        <Field label="Filing status"><select name="filing_status" className="w-full rounded-lg border border-stroke bg-surface p-3" defaultValue={exactSourceFilingStatus}><option value="">Choose the employee’s exact W-4 status</option><option value="single_or_married_filing_separately">Single or married filing separately</option><option value="married_filing_jointly">Married filing jointly</option><option value="head_of_household">Head of household</option></select></Field>
        <Field label="Effective date"><Input name="effective_start" type="date" required /></Field>
        <label className="flex items-center gap-2 md:col-span-2"><input name="step_2" type="checkbox" /> Multiple jobs or spouse works (W-4 Step 2)</label>
        <Field label="Step 3 dependents and credits"><Input name="step_3" type="number" min="0" step="0.01" defaultValue="0" /></Field>
        <Field label="Step 4(a) other income"><Input name="step_4a" type="number" min="0" step="0.01" defaultValue="0" /></Field>
        <Field label="Step 4(b) deductions"><Input name="step_4b" type="number" min="0" step="0.01" defaultValue="0" /></Field>
        <Field label="Step 4(c) extra withholding"><Input name="step_4c" type="number" min="0" step="0.01" defaultValue="0" /></Field>
        <Button type="submit" disabled={saving}>Save W-4</Button>
        <p className="text-sm text-content-muted md:col-span-2">{savedLabel(inputs, "w4_filing_status")} · {latest("w4_filing_status") ? "A saved W-4 election exists and can be replaced with a new effective date." : "No saved W-4 election is present."}</p>
      </form>}
      {canTax && <form className="grid gap-3 rounded-lg border border-stroke p-4 md:grid-cols-2" onSubmit={(event) => { event.preventDefault(); const data = new FormData(event.currentTarget); void saveInputs([["work_jurisdiction", String(data.get("work_jurisdiction"))], ["residence_jurisdiction", String(data.get("residence_jurisdiction"))]], String(data.get("effective_start")), "State and local tax locations"); }}>
        <h3 className="md:col-span-2 font-semibold">State and local withholding</h3>
        <Field label="Work location"><Input name="work_jurisdiction" placeholder="State or local jurisdiction" required /></Field>
        <Field label="Residence location"><Input name="residence_jurisdiction" placeholder="State or local jurisdiction" required /></Field>
        <Field label="Effective date"><Input name="effective_start" type="date" required /></Field>
        <Button type="submit" disabled={saving}>Save tax locations</Button>
      </form>}
      {canDeduction && <form className="grid gap-3 rounded-lg border border-stroke p-4 md:grid-cols-2" onSubmit={(event) => { event.preventDefault(); const data = new FormData(event.currentTarget); void saveInput("deduction_configuration", String(data.get("deduction")), String(data.get("effective_start")), "Recurring deductions"); }}>
        <h3 className="md:col-span-2 font-semibold">Recurring deductions</h3>
        <Field label="Deduction details"><Input name="deduction" placeholder="Description and amount or approved none" required /></Field>
        <Field label="Effective date"><Input name="effective_start" type="date" required /></Field>
        <Button type="submit" disabled={saving}>Save deductions</Button>
      </form>}
      {canTax && <form className="grid gap-3 rounded-lg border border-stroke p-4 md:grid-cols-2" onSubmit={(event) => { event.preventDefault(); const data = new FormData(event.currentTarget); void saveInput("prior_payroll_coverage", String(data.get("ytd")), String(data.get("effective_start")), "Opening year-to-date information"); }}>
        <h3 className="md:col-span-2 font-semibold">Opening year-to-date information</h3>
        <Field label="Verified opening YTD details"><Input name="ytd" placeholder="Enter verified amounts or approved source reference" required /></Field>
        <Field label="Effective date"><Input name="effective_start" type="date" required /></Field>
        <Button type="submit" disabled={saving}>Save opening YTD</Button>
      </form>}
      {canApproveCompensation || canApproveInput ? <p className="text-sm text-content-muted">Draft changes remain subject to the required payroll approval. Saving does not calculate, pay, file, remit, or post accounting.</p> : null}
    </CardContent>
  </Card>;
}
