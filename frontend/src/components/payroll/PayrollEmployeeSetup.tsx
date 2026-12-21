import { useState, type FormEvent } from "react";
import { useHasPermission } from "../../auth";
import { usePayrollEmployeeSetup } from "../../hooks/usePayroll";
import { draftPayrollInput } from "../../api/payroll";
import { Alert, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, Spinner } from "../../ui";

const label = (value: string) => value.replaceAll("_", " ").replaceAll(":", " · ");
const lifecycleLabel = (value: string) => value === "draft" ? "Awaiting approval" : value === "approved" ? "Approved" : label(value);
const taxKeys = ["w4_filing_status","w4_step_2","w4_step_3","w4_step_4a","w4_step_4b","w4_step_4c","work_jurisdiction","residence_jurisdiction","state_local_withholding_configuration","unemployment_workforce_jurisdiction","social_security_applicability","social_security_wages_ytd","social_security_tax_ytd","medicare_applicability","medicare_wages_ytd","medicare_tax_ytd","additional_medicare_prerequisites","federal_withholding_ytd","prior_payroll_coverage","federal_tax_table","state_local_tax_table","tax_table_source_version","tax_table_effective_date"];
const deductionKeys = ["deduction_configuration","deduction_tax_treatment","deduction_effective_date","deduction_limits"];
const friendlyInput = (key: string) => ({
  w4_filing_status: "W-4 filing status", w4_step_2: "W-4 multiple jobs or spouse works", w4_step_3: "W-4 dependents and credits", w4_step_4a: "W-4 other income", w4_step_4b: "W-4 deductions", w4_step_4c: "W-4 extra withholding",
  work_jurisdiction: "Work location", residence_jurisdiction: "Home location", state_local_withholding_configuration: "State and local withholding", unemployment_workforce_jurisdiction: "Unemployment work location", social_security_applicability: "Social Security coverage", social_security_wages_ytd: "Social Security wages to date", social_security_tax_ytd: "Social Security tax to date", medicare_applicability: "Medicare coverage", medicare_wages_ytd: "Medicare wages to date", medicare_tax_ytd: "Medicare tax to date", additional_medicare_prerequisites: "Additional Medicare information", federal_withholding_ytd: "Federal withholding to date", prior_payroll_coverage: "Prior payroll coverage", federal_tax_table: "Federal withholding rules", state_local_tax_table: "State and local withholding rules", tax_table_source_version: "Withholding rules version", tax_table_effective_date: "Withholding rules effective date",
  deduction_configuration: "Deductions", deduction_tax_treatment: "Deduction tax treatment", deduction_effective_date: "Deduction effective date", deduction_limits: "Deduction limits",
}[key] ?? key.replaceAll("_", " "));
const friendlyBlocker = (key: string) => ({
  TIME_EVIDENCE_MISSING: "Approved time is missing",
  MISSING_CONFIGURATION: "Payroll information is missing",
  MISSING_CONFIGURATION_OR_CALCULATION: "Withholding information is missing",
  GROSS_PAY_NOT_CALCULATED: "Payroll has not been calculated yet",
  WITHHOLDING_NOT_READY: "Withholding information needs attention",
  PAY_RATE_MISSING: "Pay rate is missing",
  COMPENSATION_MISSING: "Pay details are missing",
  OPENING_YTD_MISSING: "Verified opening YTD balance is missing",
}[key] ?? (key.toLowerCase().includes("w4_filing_status") ? "W-4 filing status is missing" : key.replaceAll("_", " ").replaceAll(":", " · ")));

export function PayrollEmployeeSetup({ employeeId, payPeriodId }: { employeeId: string; payPeriodId: string | null }) {
  const canReadCompensation = useHasPermission("COMPANY_PAYROLL_COMPENSATION_READ");
  const canReadTax = useHasPermission("COMPANY_PAYROLL_TAX_AUTHORITY_READ");
  const canReadDeduction = useHasPermission("COMPANY_PAYROLL_DEDUCTION_AUTHORITY_READ");
  const canRead = canReadCompensation || canReadTax || canReadDeduction;
  const canComp = useHasPermission("COMPANY_PAYROLL_COMPENSATION_MANAGE");
  const canTax = useHasPermission("COMPANY_PAYROLL_TAX_AUTHORITY_MANAGE");
  const canDeduction = useHasPermission("COMPANY_PAYROLL_DEDUCTION_AUTHORITY_MANAGE");
  const canApproveCompensation = useHasPermission("COMPANY_PAYROLL_COMPENSATION_APPROVE");
  const canApproveTax = useHasPermission("COMPANY_PAYROLL_TAX_AUTHORITY_APPROVE");
  const canApproveDeduction = useHasPermission("COMPANY_PAYROLL_DEDUCTION_AUTHORITY_APPROVE");
  const canApproveInput = canApproveTax || canApproveDeduction;
  const setup = usePayrollEmployeeSetup(employeeId, payPeriodId, canRead);
  const [message, setMessage] = useState("");
  if (!canRead) return <Alert variant="warning">Employee pay setup is not available for this account.</Alert>;
  if (setup.query.isPending) return <Spinner label="Loading employee pay setup" />;
  if (setup.query.isError || !setup.query.data) return <Alert variant="danger">Employee pay setup is unavailable. No value was changed.</Alert>;
  const value = setup.query.data;
  const submitCompensation = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault(); setMessage(""); const form = event.currentTarget; const data = new FormData(form);
    const type = String(data.get("compensation_type")) as "hourly" | "salaried";
    try {
      await setup.draftCompensation.mutateAsync({ effective_start: String(data.get("effective_start")), compensation_type: type, additional_earning_types: data.get("commission") === "on" ? ["commission"] : [], hourly_rate: type === "hourly" ? String(data.get("amount")) : null, salary_amount: type === "salaried" ? String(data.get("amount")) : null, salary_frequency: type === "salaried" ? String(data.get("salary_frequency")) : null, worker_class_reference: String(data.get("worker_class_reference") || "") || null, audit_reason: String(data.get("audit_reason")) });
      setMessage("Pay details saved for approval. A separate authorized approver must approve the change."); form.reset();
    } catch { setMessage("Pay details were not saved. Check the effective date, amount, permissions, and existing pay history."); }
  };
  const submitInput = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault(); setMessage(""); const data = new FormData(event.currentTarget);
    const key = String(data.get("authority_key")); const domain = deductionKeys.includes(key) ? "deduction" : "tax";
    const protectedValue = String(data.get("protected_value") || "");
    try {
      await draftPayrollInput(employeeId, { domain, authority_key: key, applicability: String(data.get("applicability")) as "required" | "not_applicable", effective_start: String(data.get("effective_start")), jurisdiction_reference: String(data.get("jurisdiction_reference") || "") || null, calculation_basis: String(data.get("calculation_basis") || "") || null, priority: domain === "deduction" ? Number(data.get("priority") || 0) : null, public_parameters: {}, protected_values: protectedValue ? { value: protectedValue } : null, audit_reason: String(data.get("audit_reason")) });
      await setup.query.refetch();
      setMessage("Withholding or deduction information saved for approval. A separate authorized approver must approve the change."); event.currentTarget.reset();
    } catch { setMessage("The information was not saved. Check the value, effective date, permissions, and existing employee records."); }
  };
  return <Card className="border-2 border-[#C01529]">
    <CardHeader><CardTitle>Employee pay &amp; tax setup · {value.employee_name}</CardTitle><CardDescription>{value.employee_number} · Enter only information that is missing or needs correction.</CardDescription></CardHeader>
    <CardContent className="space-y-6">
      {!payPeriodId && <Alert variant="warning">Select a pay period to check this employee&apos;s payroll readiness.</Alert>}
      {payPeriodId && setup.readiness.isPending && <Spinner label="Checking employee payroll readiness" />}
      {payPeriodId && setup.readiness.isError && <Alert variant="danger">Employee readiness is unavailable. No value was inferred or changed.</Alert>}
      {setup.readiness.data && <Alert variant={setup.readiness.data.status === "READY_FOR_PAYROLL" ? "success" : "warning"} title={setup.readiness.data.status === "READY_FOR_PAYROLL" ? "Ready for payroll" : "Information needed"}>
        {setup.readiness.data.exact_blockers.length ? <ul className="list-disc pl-5">{setup.readiness.data.exact_blockers.map((item) => <li key={item}>{friendlyBlocker(item)}</li>)}</ul> : "This employee has the information needed for the selected pay period. No payroll was executed."}
      </Alert>}
      <Alert variant={value.readiness === "READY_FOR_PAYROLL" ? "success" : "warning"} title={value.readiness === "READY_FOR_PAYROLL" ? "Ready for payroll" : "Information needed"}>
        {value.blockers.length ? <ul className="list-disc pl-5">{value.blockers.map((item) => <li key={item}>{friendlyBlocker(item)}</li>)}</ul> : "All current employee payroll information is ready."}
      </Alert>
      {message && <Alert variant="information">{message}</Alert>}
      {!value.protected_input_configuration_ready && <Alert variant="warning" title="Confidential payroll details are temporarily unavailable">No confidential value was changed. Try again after payroll setup is available.</Alert>}
      <section><h3 className="font-semibold">Current pay</h3>{value.compensations.length ? <ul>{value.compensations.map((item) => <li key={item.id}>Pay details · {lifecycleLabel(item.lifecycle)} · effective {String(item.effective_start)} · {label(String(item.compensation_type))}{item.lifecycle === "draft" && canApproveCompensation ? <Button className="ml-2" type="button" onClick={() => setup.approveCompensation.mutate(item.id)}>Approve pay details</Button> : null}</li>)}</ul> : <p className="text-content-muted">Pay details are missing. Enter the employee&apos;s rate or salary; nothing is assumed.</p>}</section>
      {canComp && <form className="grid gap-3 rounded-lg border border-stroke p-4 md:grid-cols-2" onSubmit={submitCompensation}>
        <h3 className="md:col-span-2 font-semibold">Enter pay details</h3>
        <label>Pay basis<select name="compensation_type" className="block w-full" required><option value="hourly">Hourly</option><option value="salaried">Salary</option></select></label>
        <label>Rate or salary amount<input name="amount" type="number" min="0.0001" step="0.0001" className="block w-full" required /></label>
        <label className="flex items-center gap-2"><input name="commission" type="checkbox" /> Commission earning authority <span className="text-xs text-content-muted">Uses separately approved commission evidence; it does not calculate or approve a commission.</span></label>
        <label>Effective date<input name="effective_start" type="date" className="block w-full" required /></label>
        <label>Salary frequency<select name="salary_frequency" className="block w-full"><option value="weekly">Weekly</option><option value="annual">Annual</option></select></label>
        <label>Worker classification reference<input name="worker_class_reference" className="block w-full" /></label>
        <label>Reason<input name="audit_reason" className="block w-full" required /></label>
        <Button type="submit">Save pay details</Button>
      </form>}
      <section><h3 className="font-semibold">Withholding, deductions and benefits</h3>{value.inputs.length ? <ul className="space-y-1">{value.inputs.map((item) => <li key={item.id}>{friendlyInput(item.key)} · {lifecycleLabel(item.lifecycle)}{item.lifecycle === "draft" && canApproveInput ? <Button className="ml-2" type="button" onClick={() => setup.approveInput.mutate(item.id)}>Approve information</Button> : null}</li>)}</ul> : <p className="text-content-muted">No withholding or deduction information is configured yet.</p>}</section>
      {(canTax || canDeduction) && <form className="grid gap-3 rounded-lg border border-stroke p-4 md:grid-cols-2" onSubmit={submitInput}>
        <h3 className="md:col-span-2 font-semibold">Enter withholding or deduction information</h3>
        <label>Information to enter<select name="authority_key" className="block w-full" required>{[...(canTax ? taxKeys : []), ...(canDeduction ? deductionKeys : [])].map((key) => <option key={key} value={key}>{friendlyInput(key)}</option>)}</select></label>
        <label>Applicability<select name="applicability" className="block w-full"><option value="required">Required / supplied</option><option value="not_applicable">Approved not applicable</option></select></label>
        <label>Effective date<input name="effective_start" type="date" className="block w-full" required /></label>
        <label>Jurisdiction reference<input name="jurisdiction_reference" className="block w-full" /></label>
        <label>Calculation basis<input name="calculation_basis" className="block w-full" placeholder="Existing rule/provider reference" /></label>
        <label>Deduction priority<input name="priority" type="number" min="0" className="block w-full" /></label>
        <label className="md:col-span-2">Value<input name="protected_value" type="password" autoComplete="off" className="block w-full" /><span className="text-xs text-content-muted">Enter the selected withholding, deduction, or opening-balance value. The value is write-only.</span></label>
        <label>Reason<input name="audit_reason" className="block w-full" required /></label>
        <Button type="submit">Save payroll information</Button>
      </form>}
      <p className="text-xs text-content-muted">Saving setup only updates employee payroll information. It does not calculate, pay, file, transfer money, or change a prior period.</p>
    </CardContent>
  </Card>;
}
