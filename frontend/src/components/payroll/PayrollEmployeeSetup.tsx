import { useState, type FormEvent } from "react";
import { useHasPermission } from "../../auth";
import { usePayPeriods } from "../../hooks/useWorkdayTime";
import { usePayrollEmployeeSetup } from "../../hooks/usePayroll";
import { draftPayrollInput } from "../../api/payroll";
import { approveTimeEntry, recordManualTime, submitTimeEntry } from "../../api/timekeeping";
import { Alert, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, Spinner } from "../../ui";

const label = (value: string) => value.replaceAll("_", " ").replaceAll(":", " · ");
const lifecycleLabel = (value: string) => value === "draft" ? "Awaiting approval" : value === "approved" ? "Approved" : label(value);
const taxKeys = ["w4_filing_status", "w4_step_2", "w4_step_3", "w4_step_4a", "w4_step_4b", "w4_step_4c", "work_jurisdiction", "residence_jurisdiction", "state_local_withholding_configuration", "unemployment_workforce_jurisdiction", "social_security_applicability", "social_security_wages_ytd", "social_security_tax_ytd", "medicare_applicability", "medicare_wages_ytd", "medicare_tax_ytd", "additional_medicare_prerequisites", "federal_withholding_ytd", "prior_payroll_coverage", "federal_tax_table", "state_local_tax_table", "tax_table_source_version", "tax_table_effective_date"];
const deductionKeys = ["deduction_configuration", "deduction_tax_treatment", "deduction_effective_date", "deduction_limits"];
const openingYtdKeys = ["social_security_wages_ytd", "social_security_tax_ytd", "medicare_wages_ytd", "medicare_tax_ytd", "federal_withholding_ytd"];
const friendlyInput = (key: string) => ({
  w4_filing_status: "W-4 filing status", w4_step_2: "W-4 multiple jobs or spouse works", w4_step_3: "W-4 dependents and credits", w4_step_4a: "W-4 other income", w4_step_4b: "W-4 deductions", w4_step_4c: "W-4 extra withholding",
  work_jurisdiction: "Work location", residence_jurisdiction: "Home location", state_local_withholding_configuration: "State and local withholding", unemployment_workforce_jurisdiction: "Unemployment work location", social_security_applicability: "Social Security coverage", social_security_wages_ytd: "Social Security wages to date", social_security_tax_ytd: "Social Security tax to date", medicare_applicability: "Medicare coverage", medicare_wages_ytd: "Medicare wages to date", medicare_tax_ytd: "Medicare tax to date", additional_medicare_prerequisites: "Additional Medicare information", federal_withholding_ytd: "Federal withholding to date", prior_payroll_coverage: "Prior payroll coverage", federal_tax_table: "Federal withholding rules", state_local_tax_table: "State and local withholding rules", tax_table_source_version: "Withholding rules version", tax_table_effective_date: "Withholding rules effective date",
  deduction_configuration: "Deductions", deduction_tax_treatment: "Deduction tax treatment", deduction_effective_date: "Deduction effective date", deduction_limits: "Deduction limits",
}[key] ?? key.replaceAll("_", " "));
const friendlyBlocker = (key: string) => ({ TIME_EVIDENCE_MISSING: "Approved time is missing", MISSING_CONFIGURATION: "Payroll information is missing", MISSING_CONFIGURATION_OR_CALCULATION: "Withholding information is missing", GROSS_PAY_NOT_CALCULATED: "Payroll has not been calculated yet", WITHHOLDING_NOT_READY: "Withholding information needs attention", PAY_RATE_MISSING: "Pay rate is missing", COMPENSATION_MISSING: "Pay details are missing", OPENING_YTD_MISSING: "Verified opening YTD balance is missing" }[key] ?? (key.toLowerCase().includes("w4_filing_status") ? "W-4 filing status is missing" : key.replaceAll("_", " ").replaceAll(":", " · ")));
const formatCompensation = (item: Record<string, unknown>) => { const type = String(item.compensation_type ?? "pay"); if (type === "hourly" && item.hourly_rate != null) return `Hourly · $${String(item.hourly_rate)} per hour`; if (type === "salaried" && item.salary_amount != null) return `Salary · $${String(item.salary_amount)} · ${String(item.salary_frequency ?? "pay period")}`; if (type === "commission_only") return "Commission only"; return label(type); };

function PayrollInputForm({ keys, canManage, title, onSubmit, busy }: { keys: string[]; canManage: boolean; title: string; onSubmit: (event: FormEvent<HTMLFormElement>) => void; busy: boolean }) {
  if (!canManage || !keys.length) return null;
  return <form className="grid gap-3 rounded-lg border border-stroke p-4 md:grid-cols-2" onSubmit={onSubmit}><h4 className="font-semibold md:col-span-2">{title}</h4><label>Information to update<select name="authority_key" className="block w-full" required>{keys.map((key) => <option key={key} value={key}>{friendlyInput(key)}</option>)}</select></label><label>Information status<select name="applicability" className="block w-full"><option value="required">Provided</option><option value="not_applicable">Approved not applicable</option></select></label><label>Effective date<input name="effective_start" type="date" className="block w-full" required /></label><label>State or local jurisdiction<input name="jurisdiction_reference" className="block w-full" placeholder="Use the approved jurisdiction on file" /></label><label className="md:col-span-2">Protected value<input name="protected_value" type="password" autoComplete="off" className="block w-full" /><span className="text-xs text-content-muted">This value is protected and is never displayed after saving.</span></label><label>Why was this added or corrected?<input name="audit_reason" className="block w-full" required /></label><Button disabled={busy} type="submit">Save payroll information</Button></form>;
}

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
  const canManualTime = useHasPermission("COMPANY_TIMEKEEPING_MANUAL_ENTRY");
  const canApproveTime = useHasPermission("COMPANY_TIMEKEEPING_APPROVE");
  const setup = usePayrollEmployeeSetup(employeeId, payPeriodId, canRead);
  const payPeriods = usePayPeriods(Boolean(payPeriodId));
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [timeMessage, setTimeMessage] = useState("");
  if (!canRead) return <Alert variant="warning">Employee payroll setup is not available for this account.</Alert>;
  if (setup.query.isPending) return <Spinner label="Loading employee payroll setup" />;
  if (setup.query.isError || !setup.query.data) return <Alert variant="danger">Employee payroll setup is unavailable. No value was changed.</Alert>;
  const value = setup.query.data;
  const source = setup.sourceEvidence.data;
  const taxInputs = value.inputs.filter((item) => item.domain === "tax" && !openingYtdKeys.includes(item.key));
  const ytdInputs = value.inputs.filter((item) => openingYtdKeys.includes(item.key));
  const deductionInputs = value.inputs.filter((item) => item.domain === "deduction");
  const inputList = (items: typeof value.inputs, empty: string) => items.length ? <ul className="space-y-1">{items.map((item) => <li key={item.id}>{friendlyInput(item.key)} · {lifecycleLabel(item.lifecycle)}{item.lifecycle === "draft" && canApproveInput ? <Button className="ml-2" type="button" onClick={() => setup.approveInput.mutate(item.id)}>Approve information</Button> : null}</li>)}</ul> : <p className="text-content-muted">{empty}</p>;
  const submitCompensation = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault(); setMessage(""); const form = event.currentTarget; const data = new FormData(form); const type = String(data.get("compensation_type")) as "hourly" | "salaried";
    try { await setup.draftCompensation.mutateAsync({ effective_start: String(data.get("effective_start")), compensation_type: type, additional_earning_types: [data.get("commission") === "on" ? "commission" : null, data.get("bonus") === "on" ? "bonus" : null].filter((item): item is "commission" | "bonus" => item !== null), hourly_rate: type === "hourly" ? String(data.get("amount")) : null, salary_amount: type === "salaried" ? String(data.get("amount")) : null, salary_frequency: type === "salaried" ? String(data.get("salary_frequency")) : null, worker_class_reference: null, audit_reason: String(data.get("audit_reason")) }); setMessage("Compensation saved for approval. A separate authorized approver must approve the change."); form.reset(); } catch { setMessage("Compensation was not saved. Check the effective date, amount, permissions, and existing pay history."); }
  };
  const submitInput = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault(); setMessage(""); const data = new FormData(event.currentTarget); const key = String(data.get("authority_key")); const domain = deductionKeys.includes(key) ? "deduction" : "tax"; setBusy(true);
    try { await draftPayrollInput(employeeId, { domain, authority_key: key, applicability: String(data.get("applicability")) as "required" | "not_applicable", effective_start: String(data.get("effective_start")), jurisdiction_reference: String(data.get("jurisdiction_reference") || "") || null, calculation_basis: null, priority: null, public_parameters: {}, protected_values: data.get("protected_value") ? { value: String(data.get("protected_value")) } : null, audit_reason: String(data.get("audit_reason")) }); await setup.query.refetch(); setMessage("Payroll information saved for approval. A separate authorized approver must approve the change."); event.currentTarget.reset(); } catch { setMessage("The information was not saved. Check the value, effective date, permissions, and existing employee records."); } finally { setBusy(false); }
  };
  const submitW4 = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault(); setMessage(""); setBusy(true);
    const data = new FormData(event.currentTarget);
    const effectiveStart = String(data.get("w4_effective_start"));
    const fields = [
      ["w4_filing_status", data.get("w4_filing_status")],
      ["w4_step_2", data.get("w4_step_2")],
      ["w4_step_3", data.get("w4_step_3")],
      ["w4_step_4a", data.get("w4_step_4a")],
      ["w4_step_4b", data.get("w4_step_4b")],
      ["w4_step_4c", data.get("w4_step_4c")],
    ].filter(([, value]) => String(value ?? "").trim());
    try {
      for (const [key, value] of fields) {
        await draftPayrollInput(employeeId, { domain: "tax", authority_key: String(key), applicability: "required", effective_start: effectiveStart, jurisdiction_reference: null, calculation_basis: null, priority: null, public_parameters: {}, protected_values: { value: String(value) }, audit_reason: "Employee W-4 setup" });
      }
      await setup.query.refetch();
      setMessage("W-4 information saved for review. An authorized reviewer must approve it before payroll calculation.");
      event.currentTarget.reset();
    } catch { setMessage("W-4 information was not saved. Check the effective date, permissions, and entries."); }
    finally { setBusy(false); }
  };
  const submitHours = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault(); setTimeMessage("");
    const period = payPeriods.data?.find((item) => item.id === payPeriodId);
    if (!period) { setTimeMessage("Select a pay period before entering hours."); return; }
    const data = new FormData(event.currentTarget);
    const regular = Number(data.get("regular_hours") || 0);
    const overtime = Number(data.get("overtime_hours") || 0);
    if (!Number.isFinite(regular) || !Number.isFinite(overtime) || regular < 0 || overtime < 0 || regular + overtime <= 0) { setTimeMessage("Enter approved regular and overtime hours."); return; }
    try {
      const entry = await recordManualTime({ employee_id: employeeId, work_date: period.period_end, timezone: period.timezone, approved_duration_minutes: Math.round((regular + overtime) * 60), reason: String(data.get("hours_reason") || "Approved payroll hours") });
      const submitted = await submitTimeEntry(entry.revision_id);
      if (canApproveTime) await approveTimeEntry(submitted.revision_id);
      setTimeMessage(canApproveTime ? "Hours saved and approved for this pay period." : "Hours saved and submitted for time approval.");
      event.currentTarget.reset();
      await setup.readiness.refetch();
    } catch { setTimeMessage("Hours were not saved. Check permissions, the pay period, and the approval state."); }
  };
  return <Card className="!border-2 !border-[#C01529]" id={`payroll-employee-${employeeId}`}><CardHeader><CardTitle>Employee payroll setup · {value.employee_name}</CardTitle><CardDescription>{value.employee_number} · Update only information that is missing or needs correction.</CardDescription></CardHeader><CardContent className="space-y-6">
    <section><h3 className="font-semibold">Employee information</h3><p className="text-sm text-content-muted">{value.employee_name} · Employee number {value.employee_number}. Identity and company association remain managed through Employee Administration.</p></section>
    <section className="rounded-lg border border-stroke bg-surface-subtle p-4" aria-label="QuickBooks source information">
      <h3 className="font-semibold">Information already found in QuickBooks</h3>
      {setup.sourceEvidence.isPending && <Spinner label="Loading QuickBooks employee information" />}
      {source?.source_status === "unavailable" && <p className="mt-2 text-sm text-content-muted">No unique QuickBooks employee record was found. Enter only information supported by another approved source.</p>}
      {source?.source_status === "matched" && source.evidence && <div className="mt-2 space-y-2 text-sm">
        <p><strong>Source record:</strong> {source.evidence.source_name} · as of {source.source_as_of ?? "date unavailable"}</p>
        <p><strong>Pay:</strong> {source.evidence.compensation_type === "hourly" ? `$${source.evidence.hourly_rate ?? "not reported"} per hour` : source.evidence.compensation_type === "salaried" ? `$${source.evidence.salary_amount ?? "not reported"} ${source.evidence.salary_frequency ?? "salary"}` : source.evidence.compensation_type === "commission_only" ? "Commission only" : "Not reported"}</p>
        <p><strong>Federal W-4:</strong> {source.evidence.w4_filing_status ?? "Not reported"}{source.evidence.w4_dependents_amount ? ` · dependents/credits $${source.evidence.w4_dependents_amount}` : ""}{source.evidence.w4_extra_withholding ? ` · extra withholding $${source.evidence.w4_extra_withholding}` : ""}</p>
        {source.evidence.reported_deduction && <p><strong>Reported deduction:</strong> {source.evidence.reported_deduction}</p>}
        <p className="text-content-muted">These values are suggestions for review, not approved payroll settings. Saving them still requires the normal approval step.</p>
      </div>}
      {source && source.missing_fields.length > 0 && <div className="mt-3"><p className="font-medium">Still needed from an authorized person:</p><ul className="list-disc pl-5 text-sm">{source.missing_fields.map((item) => <li key={item}>{item}</li>)}</ul></div>}
    </section>
    {!payPeriodId && <Alert variant="warning">Select a pay period to check this employee&apos;s payroll readiness.</Alert>}{payPeriodId && setup.readiness.isPending && <Spinner label="Checking employee payroll readiness" />}{payPeriodId && setup.readiness.isError && <Alert variant="danger">Employee readiness is unavailable. No value was inferred or changed.</Alert>}{setup.readiness.data && <Alert variant={setup.readiness.data.status === "READY_FOR_PAYROLL" ? "success" : "warning"} title={setup.readiness.data.status === "READY_FOR_PAYROLL" ? "Ready for payroll" : "Information needed"}>{setup.readiness.data.exact_blockers.length ? <ul className="list-disc pl-5">{setup.readiness.data.exact_blockers.map((item) => <li key={item}>{friendlyBlocker(item)}</li>)}</ul> : "This employee has the information needed for the selected pay period. No payroll was executed."}</Alert>}<Alert variant={value.readiness === "READY_FOR_PAYROLL" ? "success" : "warning"} title={value.readiness === "READY_FOR_PAYROLL" ? "Ready for payroll" : "Information needed"}>{value.blockers.length ? <ul className="list-disc pl-5">{value.blockers.map((item) => <li key={item}>{friendlyBlocker(item)}</li>)}</ul> : "All current employee payroll information is ready."}</Alert>{!value.protected_input_configuration_ready && <Alert variant="warning" title="Confidential payroll details are temporarily unavailable">No confidential value was changed. Try again after payroll setup is available.</Alert>}{message && <Alert variant="information">{message}</Alert>}
    <section><h3 className="font-semibold">Compensation</h3>{value.compensations.length ? <ul>{value.compensations.map((item) => <li key={item.id}>{formatCompensation(item)} · {lifecycleLabel(item.lifecycle)} · effective {String(item.effective_start)}{item.lifecycle === "draft" && canApproveCompensation ? <Button className="ml-2" type="button" onClick={() => setup.approveCompensation.mutate(item.id)}>Approve compensation</Button> : null}</li>)}</ul> : <p className="text-content-muted">Compensation is missing. Enter the employee&apos;s hourly rate or salary; nothing is assumed.</p>}</section>
    {canComp && <form className="grid gap-3 rounded-lg border border-stroke p-4 md:grid-cols-2" onSubmit={submitCompensation}><h4 className="font-semibold md:col-span-2">Add or correct compensation</h4><label>Pay type<select name="compensation_type" className="block w-full" required><option value="hourly">Hourly</option><option value="salaried">Salary</option></select></label><label>Hourly rate or salary amount<input name="amount" type="number" min="0.0001" step="0.0001" className="block w-full" required /></label><label className="flex items-center gap-2"><input name="commission" type="checkbox" /> Commission earnings</label><label className="flex items-center gap-2"><input name="bonus" type="checkbox" /> Bonus earnings</label><label>Effective date<input name="effective_start" type="date" className="block w-full" required /></label><label>Salary frequency<select name="salary_frequency" className="block w-full"><option value="weekly">Weekly</option><option value="annual">Annual</option></select></label><label>Why was this added or corrected?<input name="audit_reason" className="block w-full" required /></label><Button type="submit">Save compensation</Button></form>}
    <section><h3 className="font-semibold">Federal and state withholding</h3>{inputList(taxInputs, "No federal or state withholding information is configured yet.")}</section>
    {canTax && <form className="grid gap-3 rounded-lg border border-stroke p-4 md:grid-cols-2" onSubmit={submitW4}><h4 className="font-semibold md:col-span-2">Employee Form W-4</h4><label>Effective date<input name="w4_effective_start" type="date" className="block w-full" required /></label><label>Federal filing status<select name="w4_filing_status" className="block w-full" required><option value="">Select one</option><option>Single or Married Filing Separately</option><option>Married Filing Jointly</option><option>Head of Household</option></select></label><label>Step 2 · multiple jobs or spouse works<select name="w4_step_2" className="block w-full"><option value="">Not provided</option><option value="yes">Yes</option><option value="no">No</option></select></label><label>Step 3 · dependents and credits<input name="w4_step_3" inputMode="decimal" className="block w-full" placeholder="Dollar amount" /></label><label>Step 4(a) · other income<input name="w4_step_4a" inputMode="decimal" className="block w-full" placeholder="Dollar amount" /></label><label>Step 4(b) · deductions<input name="w4_step_4b" inputMode="decimal" className="block w-full" placeholder="Dollar amount" /></label><label>Step 4(c) · extra withholding<input name="w4_step_4c" inputMode="decimal" className="block w-full" placeholder="Dollar amount per pay period" /></label><Button disabled={busy} type="submit">Save W-4</Button></form>}
    <PayrollInputForm keys={taxKeys.filter((key) => !openingYtdKeys.includes(key) && !key.startsWith("w4_"))} canManage={canTax} title="Add or correct other withholding information" onSubmit={submitInput} busy={busy} />
    {canManualTime && payPeriodId && <form className="grid gap-3 rounded-lg border border-stroke p-4 md:grid-cols-2" onSubmit={submitHours}><h4 className="font-semibold md:col-span-2">Hours for this pay period</h4><label>Regular hours<input name="regular_hours" type="number" min="0" step="0.01" className="block w-full" required /></label><label>Overtime hours<input name="overtime_hours" type="number" min="0" step="0.01" className="block w-full" required /></label><label className="md:col-span-2">Why are these hours being entered?<input name="hours_reason" className="block w-full" required placeholder="Approved payroll hours" /></label><p className="text-sm text-content-muted md:col-span-2">The saved total is checked against the approved company overtime policy before calculation.</p><Button type="submit">Save hours</Button>{timeMessage && <Alert variant="information" className="md:col-span-2">{timeMessage}</Alert>}</form>}
    <section><h3 className="font-semibold">Deductions and benefits</h3>{inputList(deductionInputs, "No deductions or benefits are configured yet.")}</section><PayrollInputForm keys={deductionKeys} canManage={canDeduction} title="Add or correct deductions or benefits" onSubmit={submitInput} busy={busy} />
    <section><h3 className="font-semibold">Opening YTD balances</h3><p className="text-sm text-content-muted">Enter only verified employee-level balances from protected payroll records. Missing values remain held; they are never treated as zero.</p>{inputList(ytdInputs, "No opening YTD balances are configured yet.")}</section><PayrollInputForm keys={openingYtdKeys} canManage={canTax} title="Add or correct opening YTD balances" onSubmit={submitInput} busy={busy} />
    <section><h3 className="font-semibold">Payment method</h3><p className="text-sm text-content-muted">Paper-check payroll is supported after the required payroll approval. Direct deposit enrollment is not required for preparation or paper-check recording.</p></section><p className="text-xs text-content-muted">Saving setup updates employee payroll information only. It does not calculate, pay, file, transfer money, or change a prior period.</p>
  </CardContent></Card>;
}
