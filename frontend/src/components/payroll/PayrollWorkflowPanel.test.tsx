import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { PayrollWorkflowPanel } from "./PayrollWorkflowPanel";

vi.mock("../../auth", () => ({
  useHasPermission: (permission: string) =>
    permission === "COMPANY_TIMEKEEPING_ADMIN_READ" ||
    permission === "COMPANY_TIMEKEEPING_APPROVE",
}));

vi.mock("../../hooks/useWorkdayTime", () => ({
  useAdminTimecardOperations: () => ({
    isPending: false,
    isError: false,
    data: {
      employees: [
        {
          employee_id: "synthetic-employee-1",
          accepted_minutes: 480,
          review_state: "ACCEPTED",
          exception_codes: ["overlap"],
        },
      ],
      limitations: [],
    },
  }),
  useSealPayrollTimeInput: () => ({ isPending: false, mutateAsync: vi.fn() }),
}));

const employee = {
  employee_id: "synthetic-employee-1",
  employee_number: "SYN-001",
  display_name: "Synthetic Technician",
  home_branch_id: null,
  accepted_minutes: 480,
  regular_candidate_minutes: 480,
  overtime_candidate_minutes: 0,
  compensation_readiness: "READY",
  withholding_readiness: "READY",
  gross_pay_readiness: "NOT_CALCULATED",
  exception_codes: [],
  payroll_review_status: "READY",
  time_evidence_revision_ids: [],
  employment_status_as_of: "ACTIVE",
  employment_eligible_as_of: true,
  hire_date: "2026-01-01",
  termination_date: null,
};

describe("PayrollWorkflowPanel", () => {
  it("does not mark accepted time ready when timecard exceptions remain", () => {
    render(
      <MemoryRouter>
        <PayrollWorkflowPanel payPeriodId="synthetic-period-1" employees={[employee]} />
      </MemoryRouter>,
    );

    expect(screen.getByText("Review timecard")).toBeInTheDocument();
    expect(screen.queryByText("Ready for payroll")).not.toBeInTheDocument();
    expect(screen.getByText("0 / 1")).toBeInTheDocument();
  });
});
