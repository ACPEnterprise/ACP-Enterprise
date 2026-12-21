import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { usePayrollEmployeeSetup } from "../../hooks/usePayroll";
import { PayrollEmployeeSetup } from "./PayrollEmployeeSetup";

vi.mock("../../auth", () => ({ useHasPermission: () => true }));
vi.mock("../../hooks/usePayroll", () => ({ usePayrollEmployeeSetup: vi.fn() }));
vi.mock("../../api/payroll", () => ({ draftPayrollInput: vi.fn() }));

describe("PayrollEmployeeSetup", () => {
  it("shows exact blockers and never substitutes zero", () => {
    vi.mocked(usePayrollEmployeeSetup).mockReturnValue({
      query: { isPending: false, isError: false, data: {
        employee_id: "employee-1", employee_name: "Synthetic Employee", employee_number: "EMP-1",
        readiness: "BLOCKED_FOR_PAYROLL", blockers: ["tax:federal_withholding_election:missing"],
        protected_input_configuration_ready: false, compensations: [], inputs: [],
      } },
      readiness: { isPending: false, isError: false, data: {
        contract_version: "payroll.real-employee-readiness-runtime.v1",
        readiness_contract_version: "payroll.real-input-readiness.v1",
        employee_id: "employee-1",
        pay_period_id: "period-1",
        status: "BLOCKED_FOR_PAYROLL",
        calculation_readiness: ["WITHHOLDING_NOT_READY"],
        exact_blockers: ["missing w4_filing_status"],
        provider_version: "2026.v1",
        reconciliation_version: "2026.v1",
        evidence_digest: "safe-digest",
      } },
      draftCompensation: { mutateAsync: vi.fn() },
      approveCompensation: { mutate: vi.fn() }, approveInput: { mutate: vi.fn() },
    } as never);
    render(<PayrollEmployeeSetup employeeId="employee-1" payPeriodId="period-1" />);
    expect(screen.getAllByText("Information needed").length).toBeGreaterThan(0);
    expect(screen.getByText(/w-4 filing status is missing/i)).toBeVisible();
    expect(screen.getByText(/federal withholding election · missing/i)).toBeVisible();
    expect(screen.getAllByText(/nothing is assumed/i).length).toBeGreaterThan(0);
    expect(screen.queryByText("0.00")).not.toBeInTheDocument();
    expect(screen.getByText(/confidential payroll details are temporarily unavailable/i)).toBeVisible();
  });

  it("submits governed commission authority without approving the draft", async () => {
    const mutateAsync = vi.fn().mockResolvedValue({});
    vi.mocked(usePayrollEmployeeSetup).mockReturnValue({
      query: { isPending: false, isError: false, data: {
        employee_id: "employee-1", employee_name: "Synthetic Employee", employee_number: "EMP-1",
        readiness: "BLOCKED_FOR_PAYROLL", blockers: [], protected_input_configuration_ready: true,
        compensations: [], inputs: [],
      } },
      readiness: { isPending: false, isError: false, data: null },
      draftCompensation: { mutateAsync },
      approveCompensation: { mutate: vi.fn() }, approveInput: { mutate: vi.fn() },
    } as never);

    render(<PayrollEmployeeSetup employeeId="employee-1" payPeriodId={null} />);
    fireEvent.change(screen.getByRole("spinbutton", { name: "Hourly rate or salary amount" }), { target: { value: "25.00" } });
    fireEvent.change(screen.getAllByLabelText("Effective date")[0], { target: { value: "2026-12-14" } });
    fireEvent.change(screen.getAllByLabelText("Why was this added or corrected?")[0], { target: { value: "Synthetic commission authority" } });
    fireEvent.click(screen.getByRole("checkbox", { name: /commission earnings/i }));
    fireEvent.submit(screen.getByRole("button", { name: "Save compensation" }).closest("form")!);

    expect(mutateAsync).toHaveBeenCalledWith(expect.objectContaining({
      compensation_type: "hourly",
      additional_earning_types: ["commission"],
      audit_reason: "Synthetic commission authority",
    }));
    await waitFor(() => expect(screen.getByText(/separate authorized approver must approve/i)).toBeVisible());
  });
});
