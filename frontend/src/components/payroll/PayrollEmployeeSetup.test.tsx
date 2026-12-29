import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { PayrollEmployeeSetup } from "./PayrollEmployeeSetup";
import { usePayrollEmployeeSetup } from "../../hooks/usePayroll";
import * as payrollApi from "../../api/payroll";

vi.mock("../../auth", () => ({ useHasPermission: () => true }));
vi.mock("../../hooks/usePayroll", () => ({ usePayrollEmployeeSetup: vi.fn() }));
vi.mock("../../api/payroll", () => ({ draftPayrollInput: vi.fn() }));

describe("PayrollEmployeeSetup", () => {
  it("saves all W-4 fields and reports ordinary persistence success", async () => {
    const refetch = vi.fn().mockResolvedValue({});
    vi.mocked(payrollApi.draftPayrollInput).mockResolvedValue({});
    vi.mocked(usePayrollEmployeeSetup).mockReturnValue({
      query: { isPending: false, isError: false, data: { employee_id: "employee-1", employee_name: "Alex Donahue", employee_number: "EMP-1", readiness: "BLOCKED_FOR_PAYROLL", blockers: [], protected_input_configuration_ready: true, compensations: [], inputs: [] }, refetch },
      readiness: { isPending: false, isError: false, data: null },
      draftCompensation: { mutateAsync: vi.fn(), isPending: false },
      approveCompensation: { mutate: vi.fn() }, approveInput: { mutate: vi.fn() },
    } as never);
    render(<PayrollEmployeeSetup employeeId="employee-1" payPeriodId="period-1" />);
    fireEvent.change(screen.getAllByLabelText("Effective date")[1], { target: { value: "2026-12-14" } });
    fireEvent.click(screen.getByRole("button", { name: "Save W-4" }));
    await waitFor(() => expect(payrollApi.draftPayrollInput).toHaveBeenCalledTimes(6));
    expect(refetch).toHaveBeenCalled();
    expect(screen.getByText(/Federal W-4 saved/)).toBeVisible();
    expect(screen.queryByText(/encryption keyring|authority_key|protected_values/i)).not.toBeInTheDocument();
  });

  it("shows an ordinary missing-input message without replacing it with zero", () => {
    vi.mocked(usePayrollEmployeeSetup).mockReturnValue({
      query: { isPending: false, isError: false, data: { employee_id: "employee-1", employee_name: "Alex Donahue", employee_number: "EMP-1", readiness: "BLOCKED_FOR_PAYROLL", blockers: [], protected_input_configuration_ready: false, compensations: [], inputs: [] } },
      readiness: { isPending: false, isError: false, data: { status: "BLOCKED_FOR_PAYROLL", exact_blockers: ["missing w4_filing_status"] } },
      draftCompensation: { mutateAsync: vi.fn(), isPending: false }, approveCompensation: { mutate: vi.fn() }, approveInput: { mutate: vi.fn() },
    } as never);
    render(<PayrollEmployeeSetup employeeId="employee-1" payPeriodId="period-1" />);
    expect(screen.getByText(/No saved W-4 election is present/)).toBeVisible();
    expect(screen.getByText(/No verified pay settings are present/)).toBeVisible();
    expect(screen.queryByText(/Missing authority|engineering|not zero/i)).not.toBeInTheDocument();
  });
});
