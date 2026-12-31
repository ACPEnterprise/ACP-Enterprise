import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { PayrollRoute } from "./PayrollRoute";
import { usePayrollOperatingRegisters, usePayrollPeriodOperations, usePayrollRunActions } from "../hooks/usePayroll";
import { useCurrentPayPeriod, usePayPeriods, useSealPayrollTimeInput } from "../hooks/useWorkdayTime";

const permissions = vi.hoisted(() => ({ values: new Set<string>() }));
const period = { id: "period-1", period_start: "2026-12-14", period_end: "2026-12-20", processing_date: "2026-12-21", payday: "2026-12-25", timezone: "America/New_York", schedule_definition_id: "company.weekly.sunday.0000.v1", schedule_version: 1 };
const employees = [
  { employee_id: "employee-1", employee_number: "EMP-1", display_name: "Alex Donahue", home_branch_id: null, accepted_minutes: 480, regular_candidate_minutes: 480, overtime_candidate_minutes: 0, compensation_readiness: "READY", withholding_readiness: "READY", gross_pay_readiness: "NOT_CALCULATED", exception_codes: [], payroll_review_status: "READY", time_evidence_revision_ids: [], employment_status_as_of: "ACTIVE", employment_eligible_as_of: true, hire_date: "2026-01-01", termination_date: null },
  { employee_id: "employee-2", employee_number: "EMP-2", display_name: "Michael Fouse", home_branch_id: null, accepted_minutes: 0, regular_candidate_minutes: null, overtime_candidate_minutes: null, compensation_readiness: "READY", withholding_readiness: "READY", gross_pay_readiness: "NOT_CALCULATED", exception_codes: [], payroll_review_status: "READY", time_evidence_revision_ids: [], employment_status_as_of: "ACTIVE", employment_eligible_as_of: true, hire_date: "2026-01-01", termination_date: null },
  { employee_id: "inactive-1", employee_number: "OLD-1", display_name: "Inactive Employee", home_branch_id: null, accepted_minutes: 0, regular_candidate_minutes: null, overtime_candidate_minutes: null, compensation_readiness: "READY", withholding_readiness: "READY", gross_pay_readiness: "NOT_CALCULATED", exception_codes: [], payroll_review_status: "READY", time_evidence_revision_ids: [], employment_status_as_of: "INACTIVE", employment_eligible_as_of: false, hire_date: "2025-01-01", termination_date: "2026-01-01" },
];

vi.mock("../auth", () => ({ useHasPermission: (code: string) => permissions.values.has(code) }));
vi.mock("../components/payroll/PayrollPolicySetup", () => ({ PayrollPolicySetup: () => <div>Saved company payroll policy</div> }));
vi.mock("../components/payroll/PayrollEmployeeSetup", () => ({ PayrollEmployeeSetup: () => <div>Employee settings</div> }));
vi.mock("../hooks/usePayroll", () => ({
  useHistoricalPayroll: vi.fn(() => ({ data: undefined, isPending: false })),
  usePayrollOperatingRegisters: vi.fn(() => ({ data: [], refetch: vi.fn() })),
  usePayrollPeriodOperations: vi.fn(() => ({ data: { employees }, isPending: false, isError: false })),
  usePayrollRunActions: vi.fn(() => ({ assemble: { isPending: false, mutateAsync: vi.fn() }, calculate: { isPending: false, mutateAsync: vi.fn() }, review: { mutateAsync: vi.fn() }, acceptReview: { mutateAsync: vi.fn() }, approve: { mutateAsync: vi.fn() }, close: { mutateAsync: vi.fn() } })),
}));
vi.mock("../hooks/useWorkdayTime", () => ({
  useAdminTimecardOperations: vi.fn(() => ({ data: { pay_period: period, employees: [{ employee_id: "employee-1", days: [{ work_date: "2026-12-14", total_supported_minutes: 480, intervals: [] }], total_supported_minutes: 480, accepted_minutes: 480, exception_codes: [], review_state: "ACCEPTED" }], limitations: [] }, isPending: false, isError: false })),
  useCreatePayPeriod: vi.fn(() => ({ mutateAsync: vi.fn(), isPending: false })),
  useCurrentPayPeriod: vi.fn(() => ({ data: period, isPending: false })),
  useManualTimeEntry: vi.fn(() => ({ mutateAsync: vi.fn(), isPending: false })),
  useSubmitTimeEntry: vi.fn(() => ({ mutateAsync: vi.fn(), isPending: false })),
  useApproveTimeEntry: vi.fn(() => ({ mutateAsync: vi.fn(), isPending: false })),
  usePayPeriods: vi.fn(() => ({ data: [period], isPending: false })),
  useTimeCorrection: vi.fn(() => ({ mutateAsync: vi.fn(), isPending: false })),
  useSealPayrollTimeInput: vi.fn(() => ({ mutateAsync: vi.fn(), isPending: false })),
}));

function renderRoute(path = "/payroll") { return render(<MemoryRouter initialEntries={[path]}><PayrollRoute /></MemoryRouter>); }

describe("PayrollRoute", () => {
  beforeEach(() => { permissions.values = new Set(["COMPANY_PAYROLL_REPORTING_READ", "COMPANY_TIMEKEEPING_ADMIN_READ", "COMPANY_PAYROLL_RUN_ASSEMBLE", "COMPANY_PAYROLL_CALCULATION_EXECUTE"]); vi.mocked(useCurrentPayPeriod).mockReturnValue({ data: period, isPending: false } as never); vi.mocked(usePayPeriods).mockReturnValue({ data: [period], isPending: false } as never); vi.mocked(usePayrollOperatingRegisters).mockReturnValue({ data: [], refetch: vi.fn() } as never); vi.mocked(usePayrollPeriodOperations).mockReturnValue({ data: { employees }, isPending: false, isError: false } as never); });

  it("fails closed without payroll read authority", () => {
    permissions.values.clear(); renderRoute(); expect(screen.getByText("You are not authorized to view Payroll.")).toBeVisible();
  });

  it("starts with the ordinary weekly question and saved pay periods", () => {
    renderRoute(); expect(screen.getByRole("heading", { name: "Payroll" })).toBeVisible(); expect(screen.getByText(/What week do you want to run payroll for\?/)).toBeVisible(); expect(screen.getByLabelText("Payroll week")).toHaveValue("period-1"); expect(screen.getByRole("button", { name: "Payroll Settings" })).toBeVisible(); expect(screen.queryByText(/PAYROLL RUN ADMISSION REQUIRED|Missing authority|Missing workforce jurisdiction/i)).not.toBeInTheDocument();
  });

  it("shows only active eligible employees with Select All", () => {
    renderRoute("/payroll?period=period-1"); expect(screen.getByText("Step 2 — Select employees")).toBeVisible(); expect(screen.getByText("Alex Donahue")).toBeVisible(); expect(screen.getByText("Michael Fouse")).toBeVisible(); expect(screen.queryByText("Inactive Employee")).not.toBeInTheDocument(); fireEvent.click(screen.getByLabelText("Select all employees")); expect(screen.getByLabelText("Include Alex Donahue")).toBeChecked(); expect(screen.getByLabelText("Include Michael Fouse")).toBeChecked();
  });

  it("accepts the period-qualified active status returned by Payroll", () => {
    vi.mocked(usePayrollPeriodOperations).mockReturnValue({ data: { employees: [{ ...employees[0], employment_status_as_of: "ACTIVE_AS_OF_PERIOD" }] }, isPending: false, isError: false } as never);
    renderRoute("/payroll?period=period-1");
    expect(screen.getByLabelText("Include Alex Donahue")).toBeVisible();
  });

  it("opens compact daily hours with weekday columns and timeclock-prefilled values", async () => {
    renderRoute("/payroll?period=period-1"); fireEvent.click(screen.getByLabelText("Select all employees")); fireEvent.click(screen.getByRole("button", { name: "Review hours" })); expect(screen.getByText("Step 3 — Review hours")).toBeVisible(); await waitFor(() => expect(screen.getByLabelText("Alex Donahue hours 2026-12-14")).toHaveValue(8)); expect(screen.getByText("Mon")).toBeVisible(); expect(screen.getByText("Sun")).toBeVisible(); expect(screen.getByLabelText(/Michael Fouse hours 2026-12-14/)).toHaveValue(null); expect(screen.getAllByPlaceholderText("Missing").length).toBeGreaterThan(0); expect(screen.getByRole("button", { name: "Calculate Payroll" })).toBeVisible();
  });

  it("derives the seven day columns from the selected pay period", () => {
    const sundayPeriod = { ...period, period_start: "2026-12-20", period_end: "2026-12-26" };
    vi.mocked(useCurrentPayPeriod).mockReturnValue({ data: sundayPeriod, isPending: false } as never);
    vi.mocked(usePayPeriods).mockReturnValue({ data: [sundayPeriod], isPending: false } as never);
    vi.mocked(usePayrollPeriodOperations).mockReturnValue({ data: { employees }, isPending: false, isError: false } as never);
    renderRoute("/payroll?period=period-1");
    fireEvent.click(screen.getByLabelText("Select all employees"));
    fireEvent.click(screen.getByRole("button", { name: "Review hours" }));
    expect(screen.getByLabelText("Alex Donahue hours 2026-12-20")).toBeVisible();
    expect(screen.getByLabelText("Alex Donahue hours 2026-12-26")).toBeVisible();
    expect(screen.getByText("Sun")).toBeVisible();
    expect(screen.getByText("Sat")).toBeVisible();
    expect(screen.queryByLabelText("Alex Donahue hours 2026-12-14")).not.toBeInTheDocument();
  });

  it("keeps history separate from current payroll", () => {
    renderRoute(); fireEvent.click(screen.getByRole("button", { name: "Payroll History" })); expect(screen.getByRole("heading", { name: "Payroll History" })).toBeVisible(); expect(screen.getByText(/Previously paid payroll remains separate/)).toBeVisible();
  });

  it("renders an empty landing page when no pay period exists", () => {
    vi.mocked(useCurrentPayPeriod).mockReturnValue({ data: undefined, isPending: false } as never);
    vi.mocked(usePayPeriods).mockReturnValue({ data: [], isPending: false } as never);
    vi.mocked(usePayrollPeriodOperations).mockReturnValue({ data: undefined, isPending: true, isError: false } as never);
    renderRoute();
    expect(screen.getByText("No payroll week exists yet.")).toBeVisible();
    expect(screen.queryByText("Loading payroll weeks")).not.toBeInTheDocument();
  });

  it("seals selected time and renders the refreshed register immediately", async () => {
    permissions.values.add("COMPANY_TIMEKEEPING_APPROVE");
    const assemble = vi.fn().mockResolvedValue({ run_id: "run-1" });
    const calculate = vi.fn().mockResolvedValue({ status: "calculated" });
    const seal = vi.fn().mockResolvedValue({ snapshot_id: "snapshot-1" });
    const register = { run_id: "run-1", period_start: period.period_start, period_end: period.period_end, processing_date: period.processing_date, payday: period.payday, lifecycle: "calculated", review_state: "pending", currency: "USD", members: [{ employee_id: "employee-1", employee_name: "Alex Donahue", employee_number: "EMP-1", earnings: [], blockers: [], gross: "100.00", employee_taxes: "10.00", deductions: "0.00", net_pay: "90.00", employer_liabilities: "12.00", calculation_digest: "digest-1", regular_minutes: 480, overtime_minutes: 0 }], liability_totals: {}, manual_tax_filing_payment_required: true, run_digest: "run-digest" };
    vi.mocked(usePayrollRunActions).mockReturnValue({ assemble: { isPending: false, mutateAsync: assemble }, calculate: { isPending: false, mutateAsync: calculate }, review: { mutateAsync: vi.fn() }, acceptReview: { mutateAsync: vi.fn() }, approve: { mutateAsync: vi.fn() }, close: { mutateAsync: vi.fn() } } as never);
    vi.mocked(usePayrollOperatingRegisters).mockReturnValue({ data: [], refetch: vi.fn().mockResolvedValue({ data: [register] }) } as never);
    vi.mocked(useSealPayrollTimeInput).mockReturnValue({ mutateAsync: seal, isPending: false } as never);
    renderRoute("/payroll?period=period-1");
    fireEvent.click(screen.getByLabelText("Select all employees"));
    fireEvent.click(screen.getByRole("button", { name: "Review hours" }));
    fireEvent.click(screen.getByRole("button", { name: "Calculate Payroll" }));
    await waitFor(() => expect(screen.getByText("Step 4 — Payroll summary")).toBeVisible());
    expect(seal).toHaveBeenCalledTimes(2);
    expect(calculate).toHaveBeenCalledWith(expect.objectContaining({ runId: "run-1" }));
    expect(screen.getByText("$100.00")).toBeVisible();
  });

  it("reuses the calculated run when Calculate is repeated without an input change", async () => {
    permissions.values.add("COMPANY_TIMEKEEPING_APPROVE");
    const assemble = vi.fn().mockResolvedValue({ run_id: "run-replay", run_identity: "payroll-run:replay" });
    const calculate = vi.fn().mockResolvedValue({ status: "calculated", replayed: false });
    const register = { run_id: "run-replay", period_start: period.period_start, period_end: period.period_end, processing_date: period.processing_date, payday: period.payday, lifecycle: "calculated", review_state: "pending", currency: "USD", members: [{ employee_id: "employee-1", employee_name: "Alex Donahue", employee_number: "EMP-1", earnings: [], blockers: [], gross: "100.00", employee_taxes: "10.00", deductions: "0.00", net_pay: "90.00", employer_liabilities: "12.00", calculation_digest: "digest-replay", regular_minutes: 480, overtime_minutes: 0 }], liability_totals: {}, manual_tax_filing_payment_required: true, run_digest: "run-digest-replay" };
    vi.mocked(usePayrollRunActions).mockReturnValue({ assemble: { isPending: false, mutateAsync: assemble }, calculate: { isPending: false, mutateAsync: calculate }, review: { mutateAsync: vi.fn() }, acceptReview: { mutateAsync: vi.fn() }, approve: { mutateAsync: vi.fn() }, close: { mutateAsync: vi.fn() } } as never);
    vi.mocked(usePayrollOperatingRegisters).mockReturnValue({ data: [], refetch: vi.fn().mockResolvedValue({ data: [register] }) } as never);
    renderRoute("/payroll?period=period-1");
    fireEvent.click(screen.getByLabelText("Select all employees"));
    fireEvent.click(screen.getByRole("button", { name: "Review hours" }));
    fireEvent.click(screen.getByRole("button", { name: "Calculate Payroll" }));
    await waitFor(() => expect(screen.getByText("Step 4 — Payroll summary")).toBeVisible());
    fireEvent.click(screen.getByRole("button", { name: "Go Back" }));
    fireEvent.click(screen.getByRole("button", { name: "Calculate Payroll" }));
    await waitFor(() => expect(screen.getByText("Step 4 — Payroll summary")).toBeVisible());
    expect(assemble).toHaveBeenCalledTimes(1);
    expect(calculate).toHaveBeenCalledTimes(2);
  });

  it("replays a persisted calculated register from a fresh session without assembling a successor", async () => {
    permissions.values.add("COMPANY_TIMEKEEPING_APPROVE");
    const assemble = vi.fn().mockResolvedValue({ run_id: "run-persisted", run_identity: "payroll-run:persisted" });
    const calculate = vi.fn().mockResolvedValue({ status: "calculated", replayed: true });
    const register = { run_id: "run-persisted", period_start: period.period_start, period_end: period.period_end, processing_date: period.processing_date, payday: period.payday, lifecycle: "calculated", review_state: "pending", currency: "USD", members: [{ employee_id: "employee-1", employee_name: "Alex Donahue", employee_number: "EMP-1", earnings: [], blockers: [], gross: "100.00", employee_taxes: "10.00", deductions: "0.00", net_pay: "90.00", employer_liabilities: "12.00", calculation_digest: "digest-persisted", regular_minutes: 480, overtime_minutes: 0 }], liability_totals: {}, manual_tax_filing_payment_required: true, run_digest: "run-digest-persisted" };
    vi.mocked(usePayrollRunActions).mockReturnValue({ assemble: { isPending: false, mutateAsync: assemble }, calculate: { isPending: false, mutateAsync: calculate }, review: { mutateAsync: vi.fn() }, acceptReview: { mutateAsync: vi.fn() }, approve: { mutateAsync: vi.fn() }, close: { mutateAsync: vi.fn() } } as never);
    vi.mocked(usePayrollOperatingRegisters).mockReturnValue({ data: [register], refetch: vi.fn().mockResolvedValue({ data: [register] }) } as never);
    renderRoute("/payroll?period=period-1");
    fireEvent.click(screen.getByLabelText("Include Alex Donahue"));
    fireEvent.click(screen.getByRole("button", { name: "Review hours" }));
    fireEvent.click(screen.getByRole("button", { name: "Calculate Payroll" }));
    await waitFor(() => expect(screen.getByText("Step 4 — Payroll summary")).toBeVisible());
    expect(assemble).not.toHaveBeenCalled();
    expect(calculate).toHaveBeenCalledWith(expect.objectContaining({ runId: "run-persisted" }));
    expect(screen.getByText("$100.00")).toBeVisible();
  });

  it("keeps the hours screen and explains when the calculated register is unavailable", async () => {
    permissions.values.add("COMPANY_TIMEKEEPING_APPROVE");
    vi.mocked(usePayrollRunActions).mockReturnValue({ assemble: { isPending: false, mutateAsync: vi.fn().mockResolvedValue({ run_id: "run-2" }) }, calculate: { isPending: false, mutateAsync: vi.fn().mockResolvedValue({ status: "calculated" }) }, review: { mutateAsync: vi.fn() }, acceptReview: { mutateAsync: vi.fn() }, approve: { mutateAsync: vi.fn() }, close: { mutateAsync: vi.fn() } } as never);
    vi.mocked(usePayrollOperatingRegisters).mockReturnValue({ data: [], refetch: vi.fn().mockResolvedValue({ data: [] }) } as never);
    renderRoute("/payroll?period=period-1");
    fireEvent.click(screen.getByLabelText("Select all employees"));
    fireEvent.click(screen.getByRole("button", { name: "Review hours" }));
    fireEvent.click(screen.getByRole("button", { name: "Calculate Payroll" }));
    await waitFor(() => expect(screen.getByText(/payroll register did not load/i)).toBeVisible());
    expect(screen.getByText("Step 3 — Review hours")).toBeVisible();
  });

  it("retries the assembled run instead of creating a duplicate after a governed calculation blocker", async () => {
    permissions.values.add("COMPANY_TIMEKEEPING_APPROVE");
    const assemble = vi.fn().mockResolvedValue({ run_id: "run-retry", run_identity: "payroll-run:retry" });
    const calculate = vi.fn()
      .mockRejectedValueOnce(new Error("commission-only calculation requires approved commission earnings"))
      .mockResolvedValueOnce({ status: "calculated" });
    const register = { run_id: "run-retry", period_start: period.period_start, period_end: period.period_end, processing_date: period.processing_date, payday: period.payday, lifecycle: "calculated", review_state: "pending", currency: "USD", members: [{ employee_id: "employee-1", employee_name: "Alex Donahue", employee_number: "EMP-1", earnings: [], blockers: [], gross: "100.00", employee_taxes: "10.00", deductions: "0.00", net_pay: "90.00", employer_liabilities: "12.00", calculation_digest: "digest-retry", regular_minutes: 480, overtime_minutes: 0 }], liability_totals: {}, manual_tax_filing_payment_required: true, run_digest: "run-digest-retry" };
    vi.mocked(usePayrollRunActions).mockReturnValue({ assemble: { isPending: false, mutateAsync: assemble }, calculate: { isPending: false, mutateAsync: calculate }, review: { mutateAsync: vi.fn() }, acceptReview: { mutateAsync: vi.fn() }, approve: { mutateAsync: vi.fn() }, close: { mutateAsync: vi.fn() } } as never);
    vi.mocked(usePayrollOperatingRegisters).mockReturnValue({ data: [], refetch: vi.fn().mockResolvedValue({ data: [register] }) } as never);
    renderRoute("/payroll?period=period-1");
    fireEvent.click(screen.getByLabelText("Select all employees"));
    fireEvent.click(screen.getByRole("button", { name: "Review hours" }));
    fireEvent.click(screen.getByRole("button", { name: "Calculate Payroll" }));
    await waitFor(() => expect(screen.getByText(/commission-only calculation requires/i)).toBeVisible());
    fireEvent.click(screen.getByRole("button", { name: "Calculate Payroll" }));
    await waitFor(() => expect(screen.getByText("Step 4 — Payroll summary")).toBeVisible());
    expect(assemble).toHaveBeenCalledTimes(1);
    expect(calculate).toHaveBeenCalledTimes(2);
  });

  it("keeps hook order stable across settings, hours, and summary transitions", async () => {
    permissions.values.add("COMPANY_TIMEKEEPING_APPROVE");
    const register = { run_id: "transition-run", period_start: period.period_start, period_end: period.period_end, processing_date: period.processing_date, payday: period.payday, lifecycle: "calculated", review_state: "pending", currency: "USD", members: [{ employee_id: "employee-1", employee_name: "Alex Donahue", employee_number: "EMP-1", earnings: [], blockers: [], gross: "100.00", employee_taxes: "10.00", deductions: "0.00", net_pay: "90.00", employer_liabilities: "12.00", calculation_digest: "digest-transition", regular_minutes: 480, overtime_minutes: 0 }], liability_totals: {}, manual_tax_filing_payment_required: true, run_digest: "transition-digest" };
    vi.mocked(usePayrollRunActions).mockReturnValue({ assemble: { isPending: false, mutateAsync: vi.fn().mockResolvedValue({ run_id: "transition-run" }) }, calculate: { isPending: false, mutateAsync: vi.fn().mockResolvedValue({ status: "calculated" }) }, review: { mutateAsync: vi.fn() }, acceptReview: { mutateAsync: vi.fn() }, approve: { mutateAsync: vi.fn() }, close: { mutateAsync: vi.fn() } } as never);
    vi.mocked(usePayrollOperatingRegisters).mockReturnValue({ data: [], refetch: vi.fn().mockResolvedValue({ data: [register] }) } as never);
    renderRoute("/payroll?period=period-1");
    fireEvent.click(screen.getByRole("button", { name: "Payroll Settings" }));
    expect(screen.getByRole("heading", { name: "Payroll Settings" })).toBeVisible();
    fireEvent.click(screen.getByRole("link", { name: /Back to Payroll/ }));
    await waitFor(() => expect(screen.getByRole("heading", { name: "Payroll" })).toBeVisible());
    fireEvent.click(screen.getByLabelText("Select all employees"));
    fireEvent.click(screen.getByRole("button", { name: "Review hours" }));
    expect(screen.getByText("Step 3 — Review hours")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Calculate Payroll" }));
    await waitFor(() => expect(screen.getByText("Step 4 — Payroll summary")).toBeVisible());
    expect(screen.getByText("$100.00")).toBeVisible();
  });
});
