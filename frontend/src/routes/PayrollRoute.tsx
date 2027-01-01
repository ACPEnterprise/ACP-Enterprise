import { useEffect, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router";
import axios from "axios";

import { useHasPermission } from "../auth";
import { useHistoricalPayroll, usePayrollEmployeeSourceRegister, usePayrollPeriodOperations, usePayrollRunActions, usePayrollOperatingRegisters } from "../hooks/usePayroll";
import { useAdminTimecardOperations, useApproveTimeEntry, useCreatePayPeriod, useCurrentPayPeriod, useManualTimeEntry, usePayPeriods, useSealPayrollTimeInput, useSubmitTimeEntry, useTimeCorrection } from "../hooks/useWorkdayTime";
import { PayrollEmployeeSetup } from "../components/payroll/PayrollEmployeeSetup";
import { PayrollPolicySetup } from "../components/payroll/PayrollPolicySetup";
import { Alert, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, Field, Input, Spinner } from "../ui";
import type { PayPeriod } from "../api/timekeeping";
import type { PayrollPeriodEmployee, PayrollOperatingRegister } from "../api/payroll";

const money = (value: string | number | null | undefined) =>
  value === null || value === undefined ? "Not available" : new Intl.NumberFormat(undefined, { style: "currency", currency: "USD" }).format(Number(value));

const datesForPeriod = (period: PayPeriod | null | undefined) => {
  if (!period) return [] as string[];
  const result: string[] = [];
  const cursor = new Date(`${period.period_start}T00:00:00Z`);
  const end = new Date(`${period.period_end}T00:00:00Z`);
  while (cursor <= end) {
    result.push(cursor.toISOString().slice(0, 10));
    cursor.setUTCDate(cursor.getUTCDate() + 1);
  }
  return result;
};

const readableDate = (value: string) => new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", timeZone: "UTC" }).format(new Date(`${value}T00:00:00Z`));
const readableWeekday = (value: string) => new Intl.DateTimeFormat(undefined, { weekday: "short", timeZone: "UTC" }).format(new Date(`${value}T00:00:00Z`));

type PayrollErrorDetails = { message: string; missingCompensationEmployeeId: string | null };

const payrollErrorDetails = (error: unknown, fallback: string): PayrollErrorDetails => {
  if (!axios.isAxiosError(error)) return { message: error instanceof Error ? error.message : fallback, missingCompensationEmployeeId: null };
  const response = error.response?.data;
  const detail = response && typeof response === "object" && "detail" in response ? (response as { detail?: unknown }).detail : response;
  if (detail && typeof detail === "object") {
    const payload = detail as { detail?: unknown; code?: unknown; blockers?: unknown; configuration_message?: unknown; missing_configuration?: unknown };
    const blockers = Array.isArray(payload.blockers) ? payload.blockers.filter((item): item is string => typeof item === "string") : [];
    const missingConfiguration = Array.isArray(payload.missing_configuration) ? payload.missing_configuration.filter((item): item is { employee_id?: unknown; type?: unknown } => Boolean(item) && typeof item === "object") : [];
    const missingCompensation = missingConfiguration.find((item) => item.type === "compensation" && typeof item.employee_id === "string");
    const missingCompensationEmployeeId = missingCompensation && typeof missingCompensation.employee_id === "string" ? missingCompensation.employee_id : null;
    if (typeof payload.configuration_message === "string") return { message: payload.configuration_message, missingCompensationEmployeeId };
    if (blockers.length) {
      const readable = blockers.map((item) => item.toLowerCase().replaceAll("_", " ")).join(", ");
      return { message: `Payroll could not be calculated because ${readable}. Open Payroll Settings, correct the named employee information, then calculate again.`, missingCompensationEmployeeId };
    }
    if (typeof payload.detail === "string") return { message: payload.detail, missingCompensationEmployeeId };
    if (typeof payload.code === "string") return { message: `Payroll could not be calculated (${payload.code.toLowerCase().replaceAll("_", " ")}). Open Payroll Settings and try again.`, missingCompensationEmployeeId };
  }
  if (typeof detail === "string") return { message: detail, missingCompensationEmployeeId: null };
  return { message: fallback, missingCompensationEmployeeId: null };
};

const payrollErrorMessage = (error: unknown, fallback: string) => payrollErrorDetails(error, fallback).message;

function HistoryWorkspace() {
  const history = useHistoricalPayroll(true, 0);
  return <div className="mx-auto max-w-7xl space-y-5 pb-12">
    <div><Link className="text-sm text-action-primary hover:underline" to="/payroll">← Back to Payroll</Link><h1 className="mt-2 text-2xl font-bold">Payroll History</h1><p className="mt-1 text-content-muted">Previously paid payroll remains separate from the current payroll workflow.</p></div>
    <Card><CardHeader><CardTitle>Previously paid checks</CardTitle><CardDescription>Historical records are preserved for reconciliation and year-end reporting. They cannot issue a duplicate payment.</CardDescription></CardHeader><CardContent>
      {history.isPending ? <Spinner label="Loading payroll history" /> : history.data ? <><div className="grid gap-4 sm:grid-cols-3"><div><span className="block text-sm text-content-muted">Checks</span><strong className="text-xl">{history.data.total}</strong></div><div><span className="block text-sm text-content-muted">Gross wages</span><strong className="text-xl">{money(history.data.aggregate_gross)}</strong></div><div><span className="block text-sm text-content-muted">Net wages</span><strong className="text-xl">{money(history.data.aggregate_net)}</strong></div></div><div className="mt-5 overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr className="border-b border-stroke"><th className="py-2">Pay date</th><th>Employee</th><th>Gross</th><th>Net</th><th>Record</th></tr></thead><tbody>{history.data.records.map((record) => <tr className="border-b border-stroke" key={record.id}><td className="py-2">{record.pay_date ?? "Date unavailable"}</td><td>{record.employee_name}</td><td>{record.gross_wages === null ? "Unavailable" : money(record.gross_wages)}</td><td>{record.net_wages === null ? "Unavailable" : money(record.net_wages)}</td><td>{record.identity_state === "MATCHED" ? "Matched" : "Needs reconciliation"}</td></tr>)}</tbody></table></div>{history.data.limitations.length ? <Alert className="mt-4" variant="information">{history.data.limitations.join(" ")}</Alert> : null}</> : <Alert variant="warning">Payroll history is not available. No current payroll value was inferred.</Alert>}
    </CardContent></Card>
  </div>;
}

function PayrollSettingsWorkspace({ employees, periodId, initialEmployeeId }: { employees: PayrollPeriodEmployee[]; periodId: string | null; initialEmployeeId?: string | null }) {
  const [employeeId, setEmployeeId] = useState(initialEmployeeId || employees[0]?.employee_id || "");
  const sourceRegister = usePayrollEmployeeSourceRegister(true, periodId);
  return <div className="mx-auto max-w-7xl space-y-5 pb-12">
    <div><Link className="text-sm text-action-primary hover:underline" to="/payroll">← Back to Payroll</Link><h1 className="mt-2 text-2xl font-bold">Payroll Settings</h1><p className="mt-1 text-content-muted">Set information once. Payroll reuses it until an authorized change is made.</p></div>
    <Card className="primary-work-panel"><CardHeader><CardTitle>Employee payroll readiness</CardTitle><CardDescription>Review recovered QuickBooks information and see exactly what remains before payroll calculation. Source information is never approved automatically.</CardDescription></CardHeader><CardContent>{sourceRegister.isPending ? <Spinner label="Loading employee payroll readiness" /> : sourceRegister.isError ? <Alert variant="warning">Recovered employee information could not be loaded. No payroll value was inferred.</Alert> : <div className="overflow-x-auto"><table className="w-full min-w-[900px] text-left text-sm"><thead><tr className="border-b border-stroke text-content-muted"><th className="py-2">Employee</th><th>Recovered information</th><th>Needs review or entry</th><th>Status</th></tr></thead><tbody>{(sourceRegister.data?.employees ?? []).map((item) => <tr className="border-b border-stroke align-top last:border-b-0" key={item.employee_id}><th className="py-3 font-semibold">{item.employee_name}<span className="block text-xs font-normal text-content-muted">{item.employee_number}</span></th><td className="py-3">{item.recovered_information.length ? item.recovered_information.join(" · ") : "No source-backed setup recovered"}</td><td className="py-3">{item.missing_information.length ? item.missing_information.join(" · ") : "Nothing outstanding"}</td><td className="py-3 font-medium">{item.source_status === "matched" ? "Source found — review and save" : "Manual information needed"}</td></tr>)}</tbody></table></div>}</CardContent></Card>
    <PayrollPolicySetup />
    <Card><CardHeader><CardTitle>Employee settings</CardTitle><CardDescription>Choose an active payroll employee to review pay, W-4, tax locations, deductions, and opening YTD information.</CardDescription></CardHeader><CardContent><div className="flex flex-wrap gap-2">{employees.map((employee) => <Button key={employee.employee_id} type="button" variant={employee.employee_id === employeeId ? "primary" : "outline"} onClick={() => setEmployeeId(employee.employee_id)}>{employee.display_name}</Button>)}</div>{employeeId ? <div className="mt-5"><PayrollEmployeeSetup employeeId={employeeId} payPeriodId={periodId} /></div> : <p className="mt-4 text-content-muted">Select a payroll employee after a pay period has loaded.</p>}</CardContent></Card>
  </div>;
}

function EmployeeSelector({ employees, selected, setSelected }: { employees: PayrollPeriodEmployee[]; selected: Set<string>; setSelected: (next: Set<string>) => void }) {
  const eligible = employees.filter((employee) => employee.employment_eligible_as_of && employee.employment_status_as_of.toLowerCase().startsWith("active"));
  const allSelected = eligible.length > 0 && eligible.every((employee) => selected.has(employee.employee_id));
  const toggleAll = () => setSelected(allSelected ? new Set() : new Set(eligible.map((employee) => employee.employee_id)));
  return <Card className="primary-work-panel"><CardHeader><CardTitle>Step 2 — Select employees</CardTitle><CardDescription>Choose who should be included in this payroll. Inactive and duplicate records are not shown.</CardDescription></CardHeader><CardContent className="space-y-3"><label className="flex items-center gap-3 rounded-lg border border-stroke p-3 font-semibold"><input aria-label="Select all employees" type="checkbox" checked={allSelected} onChange={toggleAll} /> Select All</label>{eligible.map((employee) => <label className="flex items-center justify-between gap-3 rounded-lg border border-stroke p-3" key={employee.employee_id}><span><strong>{employee.display_name}</strong><span className="block text-sm text-content-muted">{employee.employee_number}</span></span><input aria-label={`Include ${employee.display_name}`} type="checkbox" checked={selected.has(employee.employee_id)} onChange={() => { const next = new Set(selected); if (next.has(employee.employee_id)) next.delete(employee.employee_id); else next.add(employee.employee_id); setSelected(next); }} /></label>)}{!eligible.length && <Alert variant="warning">No active payroll employees are available for this period.</Alert>}</CardContent></Card>;
}

function HoursWorkspace({ period, employees, selectedIds, onBack, onCalculate, onOpenSettings, canApproveTime }: { period: PayPeriod; employees: PayrollPeriodEmployee[]; selectedIds: Set<string>; onBack: () => void; onCalculate: (inputsChanged: boolean) => Promise<void>; onOpenSettings: (employeeId?: string | null) => void; canApproveTime: boolean }) {
  const timecards = useAdminTimecardOperations(period.id, true);
  const correction = useTimeCorrection();
  const manual = useManualTimeEntry();
  const submit = useSubmitTimeEntry();
  const approve = useApproveTimeEntry();
  const seal = useSealPayrollTimeInput();
  const [hours, setHours] = useState<Record<string, string>>({});
  const [baseline, setBaseline] = useState<Record<string, string>>({});
  const [adjustments, setAdjustments] = useState<Record<string, { commission: string; bonus: string }>>({});
  const [message, setMessage] = useState("");
  const [missingCompensationEmployeeId, setMissingCompensationEmployeeId] = useState<string | null>(null);
  const days = datesForPeriod(period);
  const selectedEmployees = employees.filter((employee) => selectedIds.has(employee.employee_id));
  const cards = timecards.data?.employees ?? [];
  const cardFor = (id: string) => cards.find((card) => card.employee_id === id);
  useEffect(() => {
    if (!timecards.data) return;
    setHours((current) => {
      const next = { ...current };
      let changed = false;
      for (const employee of selectedEmployees) for (const day of days) {
        const key = `${employee.employee_id}:${day}`;
        if (!(key in next)) {
          const item = cardFor(employee.employee_id)?.days.find((entry) => entry.work_date === day);
          next[key] = item && item.total_supported_minutes > 0 ? (item.total_supported_minutes / 60).toFixed(2) : "";
          changed = true;
        }
      }
      return changed ? next : current;
    });
    setBaseline((current) => {
      const next = { ...current };
      let changed = false;
      for (const employee of selectedEmployees) for (const day of days) {
        const key = `${employee.employee_id}:${day}`;
        if (!(key in next)) {
          const item = cardFor(employee.employee_id)?.days.find((entry) => entry.work_date === day);
          next[key] = item && item.total_supported_minutes > 0 ? (item.total_supported_minutes / 60).toFixed(2) : "";
          changed = true;
        }
      }
      return changed ? next : current;
    });
  }, [timecards.data, selectedIds, period.id]);
  const totalFor = (employeeId: string) => days.reduce((total, day) => total + Number(hours[`${employeeId}:${day}`] || 0), 0);
  const submitAndApprove = async (revisionId: string) => {
    const submitted = await submit.mutateAsync(revisionId);
    await approve.mutateAsync(submitted.revision_id);
  };
  const persistHours = async (approveForPayroll = false) => {
    setMessage("");
    let inputsChanged = false;
    try {
      for (const employee of selectedEmployees) for (const day of days) {
        const key = `${employee.employee_id}:${day}`;
        const timecard = cardFor(employee.employee_id);
        const record = timecard?.days.find((entry) => entry.work_date === day);
        const interval = record?.intervals[0];
        if (hours[key] === baseline[key]) {
          if (approveForPayroll && interval && interval.entry_state.toLowerCase() !== "approved") {
            await submitAndApprove(interval.revision_id);
          }
          continue;
        }
        if (hours[key] === "") continue;
        inputsChanged = true;
        const minutes = Math.round(Number(hours[key]) * 60);
        let revisionId: string;
        if (interval) {
          const corrected = await correction.mutateAsync({ revisionId: interval.revision_id, input: { start_at: null, end_at: null, approved_duration_minutes: minutes, reason: "Office payroll review correction", correction_kind: "missing_interval" } });
          revisionId = corrected.revision_id;
        } else {
          const entered = await manual.mutateAsync({ employee_id: employee.employee_id, work_date: day, timezone: period.timezone, approved_duration_minutes: minutes, reason: "Office payroll review entry" });
          revisionId = entered.revision_id;
        }
        if (approveForPayroll) {
          await submitAndApprove(revisionId);
        }
      }
      setBaseline({ ...hours }); setMessage("Hours saved with an audit record. Review and calculate when the week is complete.");
      return inputsChanged;
    } catch (error) { setMessage(payrollErrorMessage(error, "Hours were not saved. Review the entries and your timekeeping permission, then try again.")); throw error; }
  };
  const saveHours = async () => persistHours(false);
  const prepareAndCalculate = async () => {
    setMessage("");
    setMissingCompensationEmployeeId(null);
    try {
      const inputsChanged = await persistHours(canApproveTime);
      if (!canApproveTime) {
        throw new Error("Timekeeping approval permission is required to seal the reviewed hours before payroll calculation.");
      }
      for (const employee of selectedEmployees) {
        await seal.mutateAsync({ payPeriodId: period.id, employeeId: employee.employee_id });
      }
      await onCalculate(inputsChanged);
    } catch (error) {
      const details = payrollErrorDetails(error, "Payroll could not be calculated. Correct the highlighted timekeeping issue and try again.");
      setMessage(details.message);
      setMissingCompensationEmployeeId(details.missingCompensationEmployeeId);
    }
  };
  const openSettings = async () => {
    try {
      await persistHours(false);
      onOpenSettings(missingCompensationEmployeeId);
    } catch {
      // The save path has already presented the actionable failure.
    }
  };
  return <div className="mx-auto max-w-7xl space-y-5 pb-12"><div><button className="text-sm text-action-primary hover:underline" type="button" onClick={onBack}>← Back to employee selection</button><h1 className="mt-2 text-2xl font-bold">Step 3 — Review hours</h1><p className="mt-1 text-content-muted">{period.period_start} – {period.period_end}. Timeclock hours are prefilled; missing time is blank, never an inferred zero. Overrides are audited and require time approval before calculation.</p></div>{message && <Alert variant="danger"><div>{message}</div>{missingCompensationEmployeeId && <Button className="mt-3" type="button" variant="outline" onClick={() => void openSettings()}>Configure Compensation</Button>}</Alert>}{timecards.isPending ? <Spinner label="Loading daily hours" /> : timecards.isError ? <Alert variant="danger">Daily hours could not be loaded. No payroll value was inferred.</Alert> : <><div className="overflow-x-auto rounded-lg border border-stroke"><table className="w-full min-w-[1260px] table-fixed text-left text-sm"><thead><tr className="border-b border-stroke text-content-muted"><th className="w-44 px-2 py-2">Employee</th>{days.map((day) => <th className="w-28 px-2 py-2" key={day}>{readableWeekday(day)}<span className="block text-xs font-normal">{readableDate(day)}</span></th>)}<th className="w-24 px-2 py-2">Total</th><th className="w-24 px-2 py-2">Regular</th><th className="w-24 px-2 py-2">Overtime</th><th className="w-28 px-2 py-2">Commission</th><th className="w-28 px-2 py-2">Bonus</th></tr></thead><tbody>{selectedEmployees.map((employee) => { const total = totalFor(employee.employee_id); const regular = Math.min(40, total); const overtime = Math.max(0, total - 40); return <tr className="border-b-stroke align-top last:border-b-0" key={employee.employee_id}><th className="px-2 py-2 font-semibold">{employee.display_name}<span className="block text-xs font-normal text-content-muted">{employee.employee_number}</span></th>{days.map((day) => { const key = `${employee.employee_id}:${day}`; const recorded = Boolean(cardFor(employee.employee_id)?.days.find((item) => item.work_date === day)?.total_supported_minutes); return <td className="px-2 py-2" key={day}><label className="sr-only" htmlFor={`payroll-hours-${employee.employee_id}-${day}`}>{employee.display_name} hours {day}</label><Input id={`payroll-hours-${employee.employee_id}-${day}`} aria-label={`${employee.display_name} hours ${day}`} className="payroll-number-input min-w-0" type="number" min="0" step="0.25" placeholder={recorded ? "—" : "Missing"} value={hours[key] ?? ""} onChange={(event) => setHours((current) => ({ ...current, [key]: event.target.value }))} /></td>; })}<td className="px-2 py-2 font-semibold tabular-nums">{total.toFixed(2)}</td><td className="px-2 py-2 tabular-nums">{regular.toFixed(2)}</td><td className="px-2 py-2 tabular-nums">{overtime.toFixed(2)}</td><td className="px-2 py-2"><Input aria-label={`${employee.display_name} commission`} className="payroll-number-input min-w-0" type="number" min="0" step="0.01" placeholder="—" title="Approved commission authority is included in the calculated register." value={adjustments[employee.employee_id]?.commission ?? ""} onChange={(event) => setAdjustments((current) => ({ ...current, [employee.employee_id]: { commission: event.target.value, bonus: current[employee.employee_id]?.bonus ?? "" } }))} /></td><td className="px-2 py-2"><Input aria-label={`${employee.display_name} bonus`} className="payroll-number-input min-w-0" type="number" min="0" step="0.01" placeholder="—" title="Approved bonus authority is included in the calculated register." value={adjustments[employee.employee_id]?.bonus ?? ""} onChange={(event) => setAdjustments((current) => ({ ...current, [employee.employee_id]: { commission: current[employee.employee_id]?.commission ?? "", bonus: event.target.value } }))} /></td></tr>; })}</tbody></table></div><p className="text-xs text-content-muted">Commission and bonus columns show the current worksheet inputs; only approved earning authority is admitted to the register.</p></>}{<div className="flex flex-wrap gap-3"><Button type="button" variant="outline" onClick={() => void saveHours()} disabled={correction.isPending || manual.isPending}>Save hours</Button><Button type="button" onClick={() => void prepareAndCalculate()} disabled={correction.isPending || manual.isPending || seal.isPending}>Calculate Payroll</Button></div>}</div>;
}

function PayrollSummary({ register, onBack, onRun }: { register: PayrollOperatingRegister | undefined; onBack: () => void; onRun: () => void }) {
  const [running, setRunning] = useState(false);
  if (!register) return <div className="mx-auto max-w-7xl space-y-5 pb-12"><Spinner label="Preparing payroll summary" /><Button type="button" variant="outline" onClick={onBack}>Go Back</Button></div>;
  return <div className="mx-auto max-w-7xl space-y-5 pb-12"><div><button className="text-sm text-action-primary hover:underline" type="button" onClick={onBack}>← Go Back</button><h1 className="mt-2 text-2xl font-bold">Step 4 — Payroll summary</h1><p className="mt-1 text-content-muted">Review the native payroll calculation before the final governed action.</p></div><Card className="primary-work-panel"><CardHeader><CardTitle>Payroll summary</CardTitle><CardDescription>Do you want to run this payroll?</CardDescription></CardHeader><CardContent><div className="overflow-x-auto"><table className="w-full min-w-[900px] text-left text-sm"><thead><tr className="border-b border-stroke"><th className="py-2">Employee</th><th>Regular earnings</th><th>Overtime earnings</th><th>Commission / bonus</th><th>Gross pay</th><th>Employee taxes</th><th>Deductions</th><th>Net pay</th><th>Employer taxes</th><th>Total employer cost</th></tr></thead><tbody>{register.members.map((member) => { const earnings = member.earnings ?? []; const earningKind = (earning: Record<string, unknown>) => [earning.category, earning.kind, earning.component_type].filter(Boolean).join(" ").toLowerCase(); const commission = earnings.filter((earning) => earningKind(earning).includes("commission")).reduce((sum, earning) => sum + Number(earning.amount ?? earning.calculated_amount ?? 0), 0); const bonus = earnings.filter((earning) => earningKind(earning).includes("bonus")).reduce((sum, earning) => sum + Number(earning.amount ?? earning.calculated_amount ?? 0), 0); const employer = Number(member.employer_liabilities ?? 0); return <tr className="border-b border-stroke" key={member.employee_id}><td className="py-2 font-semibold">{member.employee_name}</td><td>{money(earnings.find((earning) => earningKind(earning).includes("regular"))?.amount as string)}</td><td>{money(earnings.find((earning) => earningKind(earning).includes("overtime"))?.amount as string)}</td><td>{money(commission + bonus)}</td><td>{money(member.gross)}</td><td>{money(member.employee_taxes)}</td><td>{money(member.deductions)}</td><td>{money(member.net_pay)}</td><td>{money(member.employer_liabilities)}</td><td>{money(Number(member.gross ?? 0) + employer)}</td></tr>; })}</tbody></table></div><p className="mt-4 text-sm text-content-muted">Detailed payroll report: this table is the employee-level report. Accounting posting, payments, filings, and remittances remain separate controlled actions.</p><div className="mt-5 flex flex-wrap gap-3"><Button type="button" variant="outline" onClick={onBack}>Go Back</Button><Button type="button" disabled={running} onClick={() => { setRunning(true); onRun(); }}>{running ? "Running…" : "Run Payroll"}</Button></div></CardContent></Card></div>;
}

export function PayrollRoute() {
  const canRead = useHasPermission("COMPANY_PAYROLL_REPORTING_READ");
  const canReadTime = useHasPermission("COMPANY_TIMEKEEPING_ADMIN_READ");
  const canManagePeriods = useHasPermission("COMPANY_PAYROLL_POLICY_MANAGE");
  const canAssemble = useHasPermission("COMPANY_PAYROLL_RUN_ASSEMBLE");
  const canCalculate = useHasPermission("COMPANY_PAYROLL_CALCULATION_EXECUTE");
  const canReview = useHasPermission("COMPANY_PAYROLL_RUN_REVIEW");
  const canApprove = useHasPermission("COMPANY_PAYROLL_RUN_APPROVE");
  const canApproveTime = useHasPermission("COMPANY_TIMEKEEPING_APPROVE");
  const [params, setParams] = useSearchParams();
  const [step, setStep] = useState<"week" | "employees" | "hours" | "summary">("week");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [runId, setRunId] = useState<string | null>(null);
  const [runIdentity, setRunIdentity] = useState<string | null>(null);
  const [runEmployeeIds, setRunEmployeeIds] = useState<string[]>([]);
  const [calculatedRegister, setCalculatedRegister] = useState<PayrollOperatingRegister | null>(null);
  const [error, setError] = useState("");
  const selectedPeriodId = params.get("period") ?? "";
  const view = params.get("view");
  const current = useCurrentPayPeriod(canRead);
  const periods = usePayPeriods(canRead);
  const createPeriod = useCreatePayPeriod();
  const effectivePeriodId = selectedPeriodId || current.data?.id || periods.data?.[0]?.id || null;
  const period = (periods.data ?? []).find((item) => item.id === effectivePeriodId) ?? current.data ?? null;
  const operations = usePayrollPeriodOperations(effectivePeriodId, canRead && canReadTime);
  const registers = usePayrollOperatingRegisters(canRead);
  const history = view === "history";
  const settings = view === "settings";
  const requestedEmployeeId = params.get("employee");
  const runActions = usePayrollRunActions();
  const openView = (next: string | null) => { const nextParams = new URLSearchParams(params); if (next) nextParams.set("view", next); else nextParams.delete("view"); setParams(nextParams); };
  if (!canRead) return <Alert variant="danger">You are not authorized to view Payroll.</Alert>;
  if (history) return <HistoryWorkspace />;
  // The period-operations query is intentionally disabled before a week is
  // selected. TanStack reports that disabled/no-data query as pending; it must
  // not prevent the ordinary landing page (and Create Pay Period action) from
  // rendering when the company has no week yet.
  if (periods.isPending || current.isPending || (Boolean(effectivePeriodId) && operations.isPending)) return <Spinner label="Loading payroll weeks" />;
  if (operations.isError && effectivePeriodId) return <Alert variant="danger">The selected payroll week could not be loaded. No payroll value was inferred.</Alert>;
  const employees = operations.data?.employees ?? [];
  const runRegister = calculatedRegister?.run_id === runId ? calculatedRegister : registers.data?.find((register) => register.run_id === runId);
  const selectPeriod = (id: string) => { const next = new URLSearchParams(params); if (id) next.set("period", id); else next.delete("period"); setParams(next); setStep("week"); setSelected(new Set()); setRunId(null); setRunIdentity(null); setRunEmployeeIds([]); setCalculatedRegister(null); };
  const submitCreatePeriod = async (event: FormEvent<HTMLFormElement>) => { event.preventDefault(); const data = new FormData(event.currentTarget); try { const created = await createPeriod.mutateAsync({ pay_frequency: "weekly", period_start: String(data.get("period_start")), period_end: String(data.get("period_end")), processing_date: String(data.get("processing_date")), payday: String(data.get("payday")) }); selectPeriod(created.id); } catch { setError("The payroll week was not created. Check the dates and your payroll permission."); } };
  const calculate = async (inputsChanged = false) => {
    setError("");
    if (!effectivePeriodId || !selected.size || !canAssemble || !canCalculate) {
      const message = "Select at least one employee and confirm your payroll permissions before calculating.";
      setError(message);
      throw new Error(message);
    }
    try {
      const selectedIds = [...selected].sort();
      const existingPopulation = [...runEmployeeIds].sort();
      let id = runId;
      let supersededIdentity = runIdentity;
      let matchedCalculatedRun = false;
      const availableRegisters = registers.data ?? (await registers.refetch?.())?.data ?? [];
      if (!id && availableRegisters.length) {
        const matchingRegister = availableRegisters.find((register) =>
          register.period_start === period?.period_start &&
          register.period_end === period?.period_end &&
          [...register.members.map((member) => member.employee_id)].sort().join(",") === selectedIds.join(",")
        );
        if (matchingRegister) {
          supersededIdentity = matchingRegister.run_identity ?? null;
          if (matchingRegister.lifecycle === "assembled" || matchingRegister.lifecycle === "calculated") {
            id = matchingRegister.run_id;
            setRunId(id);
            setRunEmployeeIds(selectedIds);
            matchedCalculatedRun = matchingRegister.lifecycle === "calculated";
            if (matchedCalculatedRun) setCalculatedRegister(matchingRegister);
          }
        }
      }
      // A repeat click with unchanged reviewed inputs must remain an exact
      // replay of the existing immutable calculation.  Create a successor
      // only when a governed time/earnings input or population actually
      // changed; otherwise a successor would manufacture new gross/tax
      // authorities for the same payroll and defeat duplicate protection.
      const calculatedRunNeedsSuccessor = Boolean(
        id && inputsChanged && (
          matchedCalculatedRun || (calculatedRegister !== null && calculatedRegister.run_id === id)
        )
      );
      if (!id || calculatedRunNeedsSuccessor || existingPopulation.join(",") !== selectedIds.join(",")) {
        const assembled = await runActions.assemble.mutateAsync({
          pay_period_id: effectivePeriodId,
          employee_ids: selectedIds,
          members: selectedIds.map((employee_id) => ({ employee_id, disposition: "pending_calculation" as const })),
          currency: "USD",
          ...(supersededIdentity ? { supersedes_run_identity: supersededIdentity } : {}),
        });
        id = String((assembled as { run_id: string }).run_id);
        setRunId(id);
        setRunIdentity(String((assembled as { run_identity?: string }).run_identity ?? ""));
        setRunEmployeeIds(selectedIds);
      }
      await runActions.calculate.mutateAsync({ runId: id, idempotencyKey: crypto.randomUUID() });
      const refreshed = await registers.refetch?.();
      const register = refreshed?.data?.find((item) => item.run_id === id) ?? registers.data?.find((item) => item.run_id === id);
      if (!register) throw new Error("Payroll calculated, but the payroll register did not load. Refresh Payroll before reviewing or approving this run.");
      setCalculatedRegister(register);
      setStep("summary");
    } catch (error) {
      const message = payrollErrorMessage(error, "Payroll could not be calculated. Resolve the information requested in Payroll Settings and try again.");
      setError(message);
      throw new Error(message);
    }
  };
  const runPayroll = async () => { if (!runId || !canReview || !canApprove) { setError("Required payroll review or approval authority is not available."); return; } try { await runActions.review.mutateAsync({ runId, reason: "Office payroll summary reviewed" }); await runActions.acceptReview.mutateAsync({ runId, reason: "Office payroll summary accepted" }); await runActions.approve.mutateAsync({ runId, reason: "Office payroll approved" }); await runActions.close.mutateAsync({ runId, reason: "Payroll run confirmed by authorized office manager", idempotencyKey: crypto.randomUUID() }); setError(""); } catch { setError("Payroll was not finalized. No payment, filing, remittance, or accounting posting was performed."); } };
  if (settings) return <PayrollSettingsWorkspace employees={employees} periodId={effectivePeriodId} initialEmployeeId={requestedEmployeeId} />;
  if (step === "hours" && period) return <HoursWorkspace period={period} employees={employees} selectedIds={selected} onBack={() => setStep("employees")} onCalculate={calculate} onOpenSettings={(employeeId) => { const next = new URLSearchParams(params); next.set("view", "settings"); if (employeeId) next.set("employee", employeeId); setParams(next); }} canApproveTime={canApproveTime} />;
  if (step === "summary") return <PayrollSummary register={runRegister} onBack={() => setStep("hours")} onRun={() => void runPayroll()} />;
  const setSelection = (next: Set<string>) => {
    const nextIds = [...next].sort();
    if (nextIds.join(",") !== [...runEmployeeIds].sort().join(",")) {
      setCalculatedRegister(null);
    }
    setSelected(next);
  };
  return <div className="mx-auto max-w-5xl space-y-5 pb-12"><header><p className="text-sm font-semibold text-action-primary">Financial Operations</p><h1 className="mt-1 text-2xl font-bold sm:text-3xl">Payroll</h1><p className="mt-2 text-content-muted">Run one ordinary weekly payroll from the company’s saved schedule and employee settings.</p></header>{error && <Alert variant="danger">{error}</Alert>}<Card className="primary-work-panel"><CardHeader><CardTitle>Step 1 — Select payroll week</CardTitle><CardDescription>What week do you want to run payroll for? Saved payroll policy and available pay periods are loaded automatically.</CardDescription></CardHeader><CardContent className="space-y-4"><Field label="Payroll week"><select aria-label="Payroll week" className="w-full rounded-lg border border-stroke bg-surface p-3" value={effectivePeriodId ?? ""} onChange={(event) => selectPeriod(event.target.value)}><option value="">Select a week</option>{(periods.data ?? []).map((item) => <option key={item.id} value={item.id}>{item.period_start} – {item.period_end} · pay date {item.payday} · {(item.status ?? "open").replaceAll("_", " ")}</option>)}</select></Field>{!period && <><p className="text-sm text-content-muted">No payroll week exists yet.</p>{canManagePeriods && <form className="grid gap-3 rounded-lg border border-stroke p-4 md:grid-cols-2" onSubmit={submitCreatePeriod}><h3 className="md:col-span-2 font-semibold">Create payroll week</h3><Field label="Week starts"><Input name="period_start" type="date" required /></Field><Field label="Week ends"><Input name="period_end" type="date" required /></Field><Field label="Processing date"><Input name="processing_date" type="date" required /></Field><Field label="Pay date"><Input name="payday" type="date" required /></Field><Button type="submit" disabled={createPeriod.isPending}>Create Pay Period</Button></form>}</>}</CardContent></Card>{period && <><EmployeeSelector employees={employees} selected={selected} setSelected={setSelection} /><div className="flex flex-wrap gap-3"><Button type="button" disabled={!selected.size} onClick={() => setStep("hours")}>Review hours</Button><Button type="button" variant="outline" onClick={() => openView("history")}>Payroll History</Button></div></>}<div className="border-t border-stroke pt-5 text-right"><Button type="button" variant="ghost" onClick={() => openView("settings")}>Payroll Settings</Button></div></div>;
}
