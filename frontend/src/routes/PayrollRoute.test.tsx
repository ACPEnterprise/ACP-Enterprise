import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { PayrollRoute } from "./PayrollRoute";
import { usePayrollPeriodOperations } from "../hooks/usePayroll";
import { useCurrentPayPeriod, usePayPeriods } from "../hooks/useWorkdayTime";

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
  usePayPeriods: vi.fn(() => ({ data: [period], isPending: false })),
  useTimeCorrection: vi.fn(() => ({ mutateAsync: vi.fn(), isPending: false })),
  useSealPayrollTimeInput: vi.fn(() => ({ mutateAsync: vi.fn(), isPending: false })),
}));

function renderRoute(path = "/payroll") { return render(<MemoryRouter initialEntries={[path]}><PayrollRoute /></MemoryRouter>); }

describe("PayrollRoute", () => {
  beforeEach(() => { permissions.values = new Set(["COMPANY_PAYROLL_REPORTING_READ", "COMPANY_TIMEKEEPING_ADMIN_READ", "COMPANY_PAYROLL_RUN_ASSEMBLE", "COMPANY_PAYROLL_CALCULATION_EXECUTE"]); vi.mocked(usePayrollPeriodOperations).mockReturnValue({ data: { employees }, isPending: false, isError: false } as never); });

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

  it("opens daily hours with blanks for missing time and a calculate action", async () => {
    renderRoute("/payroll?period=period-1"); fireEvent.click(screen.getByLabelText("Select all employees")); fireEvent.click(screen.getByRole("button", { name: "Review hours" })); expect(screen.getByText("Step 3 — Review hours")).toBeVisible(); await waitFor(() => expect(screen.getByLabelText("Alex Donahue hours 2026-12-14")).toHaveValue(8)); expect(screen.getByLabelText(/Michael Fouse hours 2026-12-14/)).toHaveValue(null); expect(screen.getAllByText(/Missing/).length).toBeGreaterThan(0); expect(screen.getByRole("button", { name: "Calculate Payroll" })).toBeVisible();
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
});
