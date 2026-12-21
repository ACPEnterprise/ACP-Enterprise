import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  useComplianceSchemas,
  useAdministrativePayStatements,
  useHistoricalPayroll,
  usePayrollOperationsSummary,
  usePayrollPeriodOperations,
  usePayrollOperatingRegisters,
  usePayrollPaperChecks,
  usePayrollReports,
  usePayrollRunActions,
} from "../hooks/usePayroll";
import { useCreatePayPeriod, useCurrentPayPeriod, usePayPeriods } from "../hooks/useWorkdayTime";
import { PayrollRoute } from "./PayrollRoute";

const permissionState = vi.hoisted(() => ({ values: new Set<string>() }));

vi.mock("../auth", () => ({
  useHasPermission: (code: string) => permissionState.values.has(code),
}));
vi.mock("../hooks/usePayroll", () => ({
  useHistoricalPayroll: vi.fn(() => ({ data: undefined, isPending: false, isError: false })),
  usePayrollOperationsSummary: vi.fn(),
  usePayrollOperatingRegisters: vi.fn(),
  usePayrollPaperChecks: vi.fn(),
  useAdministrativePayStatements: vi.fn(),
  usePayrollReports: vi.fn(),
  useComplianceSchemas: vi.fn(),
  usePayrollPeriodOperations: vi.fn(),
  usePayrollRunActions: vi.fn(() => ({
    assemble: { isPending: false, mutateAsync: vi.fn() },
    calculate: { isPending: false, mutateAsync: vi.fn() },
    review: { isPending: false, mutateAsync: vi.fn() },
    acceptReview: { isPending: false, mutateAsync: vi.fn() },
    approve: { isPending: false, mutateAsync: vi.fn() },
    close: { isPending: false, mutateAsync: vi.fn() },
    issuePaperCheck: { isPending: false, mutateAsync: vi.fn() },
    voidPaperCheck: { isPending: false, mutateAsync: vi.fn() },
    reissuePaperCheck: { isPending: false, mutateAsync: vi.fn() },
  })),
  usePayrollPolicy: vi.fn(() => ({ data: { configured: false, policy: null, drafts: [] }, isPending: false, isError: false })),
  usePayrollPolicyActions: vi.fn(() => ({ draft: { isPending: false, mutateAsync: vi.fn() }, approve: { isPending: false, mutateAsync: vi.fn() } })),
}));
vi.mock("../hooks/useWorkdayTime", () => ({
  useCreatePayPeriod: vi.fn(() => ({ mutateAsync: vi.fn(), isPending: false })),
  useCurrentPayPeriod: vi.fn(() => ({
    data: undefined,
    isLoading: false,
    isError: false,
  })),
  usePayPeriods: vi.fn(() => ({ data: [], isLoading: false, isError: false })),
  useAdminTimecardOperations: vi.fn(() => ({ data: { employees: [], limitations: [] }, isPending: false, isError: false })),
  useSealPayrollTimeInput: vi.fn(() => ({ mutateAsync: vi.fn(), isPending: false })),
}));
vi.mock("../components/payroll/PayrollEmployeeSetup", () => ({
  PayrollEmployeeSetup: ({ employeeId }: { employeeId: string }) => (
    <div data-testid="payroll-employee-setup">Payroll setup for {employeeId}</div>
  ),
}));

const query = (data: unknown) => ({
  data,
  isPending: false,
  isError: false,
});

describe("PayrollRoute authorization", () => {
  beforeEach(() => {
    permissionState.values = new Set();
    vi.mocked(usePayrollOperationsSummary).mockReturnValue(
      query(undefined) as never,
    );
    vi.mocked(usePayrollReports).mockReturnValue(query([]) as never);
    vi.mocked(usePayrollOperatingRegisters).mockReturnValue(query([]) as never);
    vi.mocked(usePayrollPaperChecks).mockReturnValue(query([]) as never);
    vi.mocked(useAdministrativePayStatements).mockReturnValue(query([]) as never);
    vi.mocked(useComplianceSchemas).mockReturnValue(query([]) as never);
    vi.mocked(usePayrollPeriodOperations).mockReturnValue(
      query(undefined) as never,
    );
    vi.mocked(usePayPeriods).mockReturnValue(query([]) as never);
    vi.mocked(useCreatePayPeriod).mockReturnValue({ mutateAsync: vi.fn(), isPending: false } as never);
    vi.mocked(useHistoricalPayroll).mockReturnValue(query(undefined) as never);
  });

  it("shows admitted history and preserves an unmatched identity", () => {
    permissionState.values = new Set(["COMPANY_PAYROLL_REPORTING_READ", "COMPANY_PAYROLL_POLICY_READ"]);
    vi.mocked(usePayrollOperationsSummary).mockReturnValue(query({
      blocker_count: 0, history_ready: true, aggregate_approved_gross: "0.00", aggregate_approved_net: "0.00", reconciliation_state: "reconciled",
      provider_readiness: { filing: "not_configured", payment: "not_configured", remittance: "not_configured" }, run_counts: {}, member_dispositions: {}, payment_counts: {}, remittance_counts: {}, reporting_counts: {}, statement_counts: {}, adjustment_counts: {},
    }) as never);
    vi.mocked(useHistoricalPayroll).mockReturnValue(query({
      contract_version: "all-county-historical-payroll/v1", total: 709, offset: 0, limit: 100,
      aggregate_gross: "791559.79", aggregate_net: "658979.95", records: [], limitations: [], mutation_authority: "none",
      identity_reconciliation: [{
        source_identity: "source-1", source_name: "Former, Employee", identity_state: "UNRESOLVED", resolution_reason: "no_exact_native_employee",
        employee_id: null, employee_number: null, employee_name: null, paycheck_count: 12, gross_wages: "1000.00", net_wages: "800.00",
        first_pay_date: "2021-01-01", last_pay_date: "2022-01-01", gross_wages_2026: "0.00", employee_taxes: null,
        employer_taxes: null, deductions: null, ytd_detail: null, detail_status: "UNAVAILABLE_IN_LABELED_SOURCE",
      }],
    }) as never);

    render(<MemoryRouter><PayrollRoute /></MemoryRouter>);

    expect(screen.getByText("709")).toBeVisible();
    expect(screen.getByText("$791559.79")).toBeVisible();
    fireEvent.click(screen.getByText(/Employee reconciliation/));
    expect(screen.getByText("Former, Employee")).toBeVisible();
    expect(screen.getByText("Unmatched — preserved")).toBeVisible();
  });

  it("disables every protected query without reporting read authority", () => {
    render(
      <MemoryRouter>
        <PayrollRoute />
      </MemoryRouter>,
    );
    expect(screen.getByText(/not authorized/i)).toBeVisible();
    expect(usePayrollOperationsSummary).toHaveBeenCalledWith(false);
    expect(usePayrollReports).toHaveBeenCalledWith(false);
    expect(useComplianceSchemas).toHaveBeenCalledWith(false);
    expect(usePayrollOperatingRegisters).toHaveBeenCalledWith(false);
  });

  it("enables the safe reporting workspace with reporting read authority", () => {
    permissionState.values = new Set(["COMPANY_PAYROLL_REPORTING_READ"]);
    vi.mocked(usePayrollOperationsSummary).mockReturnValue(
      query({
        blocker_count: 0,
        history_ready: true,
        aggregate_approved_gross: "0.00",
        aggregate_approved_net: "0.00",
        reconciliation_state: "reconciled",
        provider_readiness: {
          filing: "not_configured",
          payment: "not_configured",
          remittance: "not_configured",
        },
        run_counts: {},
        member_dispositions: {},
        payment_counts: {},
        remittance_counts: {},
        reporting_counts: {},
        statement_counts: {},
        adjustment_counts: {},
      }) as never,
    );
    render(
      <MemoryRouter>
        <PayrollRoute />
      </MemoryRouter>,
    );
    expect(
      screen.getByRole("heading", { name: "Payroll Administration" }),
    ).toBeVisible();
    expect(usePayrollOperationsSummary).toHaveBeenCalledWith(true);
    expect(usePayrollReports).toHaveBeenCalledWith(true);
    expect(useComplianceSchemas).toHaveBeenCalledWith(true);
    expect(usePayrollOperatingRegisters).toHaveBeenCalledWith(true);
  });

  it("lets an authorized office operator create a pay period without UUID input", async () => {
    const mutateAsync = vi.fn().mockResolvedValue({ id: "period-1" });
    permissionState.values = new Set([
      "COMPANY_PAYROLL_REPORTING_READ",
      "COMPANY_PAYROLL_POLICY_MANAGE",
    ]);
    vi.mocked(useCreatePayPeriod).mockReturnValue({ mutateAsync, isPending: false } as never);
    vi.mocked(usePayrollOperationsSummary).mockReturnValue(query({ blocker_count: 0, history_ready: false, aggregate_approved_gross: "0.00", aggregate_approved_net: "0.00", reconciliation_state: "attention_required", provider_readiness: { filing: "not_configured", payment: "not_configured", remittance: "not_configured" }, run_counts: {}, member_dispositions: {}, payment_counts: {}, remittance_counts: {}, reporting_counts: {}, statement_counts: {}, adjustment_counts: {} }) as never);
    render(<MemoryRouter><PayrollRoute /></MemoryRouter>);
    fireEvent.change(screen.getByLabelText("Period start"), { target: { value: "2026-09-13" } });
    fireEvent.change(screen.getByLabelText("Period end"), { target: { value: "2026-09-19" } });
    fireEvent.change(screen.getByLabelText("Processing date"), { target: { value: "2026-09-21" } });
    fireEvent.change(screen.getByLabelText("Pay date"), { target: { value: "2026-09-25" } });
    fireEvent.click(screen.getByRole("button", { name: "Create Pay Period" }));
    await waitFor(() => expect(mutateAsync).toHaveBeenCalledWith(expect.objectContaining({ pay_frequency: "weekly" })));
    expect(usePayPeriods).toHaveBeenCalledWith(true);
    expect(useCurrentPayPeriod).toHaveBeenCalledWith(true);
    expect(screen.queryByLabelText(/company|uuid/i)).not.toBeInTheDocument();
  });

  it("shows exact blockers without implying filing or payment", () => {
    permissionState.values = new Set(["COMPANY_PAYROLL_REPORTING_READ"]);
    vi.mocked(usePayrollOperationsSummary).mockReturnValue(
      query({
        blocker_count: 1,
        history_ready: false,
        aggregate_approved_gross: "0.00",
        aggregate_approved_net: "0.00",
        reconciliation_state: "attention_required",
        provider_readiness: {
          filing: "not_configured",
          payment: "not_configured",
          remittance: "not_configured",
        },
        run_counts: { assembled: 1 },
        member_dispositions: { blocked: 1 },
        payment_counts: {},
        remittance_counts: {},
        reporting_counts: {},
        statement_counts: {},
        adjustment_counts: {},
      }) as never,
    );
    vi.mocked(usePayrollOperatingRegisters).mockReturnValue(
      query([
        {
          run_id: "run-1",
          period_start: "2026-09-01",
          period_end: "2026-09-07",
          lifecycle: "assembled",
          review_state: "not_started",
          currency: "USD",
          members: [
            {
              employee_id: "employee-1",
              employee_number: "E-1",
              employee_name: "Synthetic Employee",
              status: "BLOCKED_FOR_PAYROLL",
              blockers: ["tax:federal_withholding_election:missing"],
              accepted_minutes: null,
              regular_minutes: null,
              overtime_minutes: null,
              gross: null,
              employee_taxes: null,
              deductions: null,
              net_pay: null,
              employer_liabilities: null,
            },
          ],
          liability_totals: {
            employee_taxes: "0.00",
            employee_deductions: "0.00",
            employer_liabilities: "0.00",
            net_pay: "0.00",
          },
        },
      ]) as never,
    );
    render(
      <MemoryRouter>
        <PayrollRoute />
      </MemoryRouter>,
    );
    expect(
      screen.getByText(/tax · federal withholding election · missing/),
    ).toBeVisible();
    expect(
      screen.getByText(
        /Period liabilities unavailable until at least one Employee has an admitted calculation/i,
      ),
    ).toBeVisible();
    expect(screen.getByText(/Manual filing\/payment required/)).toBeVisible();
    expect(screen.queryByText("—")).not.toBeInTheDocument();
  });

  it("does not present aggregate zero when no approved Payroll run exists", () => {
    permissionState.values = new Set(["COMPANY_PAYROLL_REPORTING_READ"]);
    vi.mocked(usePayrollOperationsSummary).mockReturnValue(
      query({
        blocker_count: 0,
        history_ready: false,
        aggregate_approved_gross: "0.00",
        aggregate_approved_net: "0.00",
        reconciliation_state: "reconciled_or_no_activity",
        provider_readiness: {
          filing: "not_configured",
          payment: "not_configured",
          remittance: "not_configured",
        },
        run_counts: {},
        member_dispositions: {},
        payment_counts: {},
        remittance_counts: {},
        reporting_counts: {},
        statement_counts: {},
        adjustment_counts: {},
      }) as never,
    );
    render(
      <MemoryRouter>
        <PayrollRoute />
      </MemoryRouter>,
    );
    expect(screen.getAllByText("Unavailable")).toHaveLength(2);
    expect(screen.queryByText("0.00")).not.toBeInTheDocument();
  });

  it("shows truthful Employee period readiness without inventing candidates", () => {
    permissionState.values = new Set([
      "COMPANY_PAYROLL_REPORTING_READ",
      "COMPANY_TIMEKEEPING_ADMIN_READ",
    ]);
    vi.mocked(usePayrollOperationsSummary).mockReturnValue(
      query({
        blocker_count: 0,
        history_ready: false,
        aggregate_approved_gross: "0.00",
        aggregate_approved_net: "0.00",
        reconciliation_state: "attention_required",
        provider_readiness: {
          filing: "not_configured",
          payment: "not_configured",
          remittance: "not_configured",
        },
        run_counts: {},
        member_dispositions: {},
        payment_counts: {},
        remittance_counts: {},
        reporting_counts: {},
        statement_counts: {},
        adjustment_counts: {},
      }) as never,
    );
    vi.mocked(useCurrentPayPeriod).mockReturnValue(query(null) as never);
    vi.mocked(usePayPeriods).mockReturnValue(
      query([
        {
          id: "period-1",
          period_start: "2026-09-06",
          period_end: "2026-09-12",
          processing_date: "2026-09-14",
          payday: "2026-09-18",
          schedule_definition_id: "office.weekly.v1",
        },
      ]) as never,
    );
    vi.mocked(usePayrollPeriodOperations).mockReturnValue(
      query({
        period_start: "2026-09-06",
        period_end: "2026-09-12",
        policy_readiness: "MISSING_CONFIGURATION",
        employees: [
          {
            employee_id: "employee-1",
            employee_number: "EMP-1",
            display_name: "Marisol Rivera",
            accepted_minutes: 2400,
            regular_candidate_minutes: null,
            overtime_candidate_minutes: null,
            compensation_readiness: "MISSING_CONFIGURATION",
            withholding_readiness: "MISSING_CONFIGURATION_OR_CALCULATION",
            gross_pay_readiness: "NOT_CALCULATED",
            payroll_review_status: "NOT_STARTED",
            exception_codes: ["GROSS_PAY_NOT_CALCULATED"],
          },
        ],
      }) as never,
    );
    render(
      <MemoryRouter initialEntries={["/payroll?employee=employee-1#payroll-employee-employee-1"]}>
        <PayrollRoute />
      </MemoryRouter>,
    );
    expect(screen.getAllByText("Marisol Rivera")).toHaveLength(5);
    expect(screen.getByText("40.00")).toBeVisible();
    expect(screen.queryByText("No time entries")).not.toBeInTheDocument();
    expect(screen.queryByText("Time Evidence Missing")).not.toBeInTheDocument();
    expect(screen.getAllByText("Not calculated")).toHaveLength(3);
    expect(
      screen.getAllByText(/Missing configuration/i).length,
    ).toBeGreaterThan(0);
    expect(screen.getByRole("link", { name: "View timecard" })).toHaveAttribute(
      "href",
      "/employees?employee=employee-1&period=period-1#timecard-employee-1",
    );
    expect(screen.queryByText("No current pay period")).not.toBeInTheDocument();
    expect(document.getElementById("payroll-employee-employee-1")).toBeVisible();
    expect(document.getElementById("payroll-employee-employee-1")).toHaveClass("bg-action-primary/5");
    expect(screen.getByTestId("payroll-employee-setup")).toHaveTextContent(
      "Payroll setup for employee-1",
    );
  });

  it("assembles eligible Employees into the native pending-calculation state", async () => {
    permissionState.values = new Set([
      "COMPANY_PAYROLL_REPORTING_READ",
      "COMPANY_TIMEKEEPING_ADMIN_READ",
      "COMPANY_PAYROLL_RUN_ASSEMBLE",
    ]);
    const assemble = vi.fn().mockResolvedValue({ id: "run-1" });
    vi.mocked(usePayrollRunActions).mockReturnValue({
      assemble: { isPending: false, mutateAsync: assemble }, calculate: { isPending: false, mutateAsync: vi.fn() },
      review: { isPending: false, mutateAsync: vi.fn() }, acceptReview: { isPending: false, mutateAsync: vi.fn() }, approve: { isPending: false, mutateAsync: vi.fn() },
      close: { isPending: false, mutateAsync: vi.fn() }, issuePaperCheck: { isPending: false, mutateAsync: vi.fn() },
      voidPaperCheck: { isPending: false, mutateAsync: vi.fn() }, reissuePaperCheck: { isPending: false, mutateAsync: vi.fn() },
    } as never);
    vi.mocked(usePayrollOperationsSummary).mockReturnValue(query({ blocker_count: 0, history_ready: false, aggregate_approved_gross: "0.00", aggregate_approved_net: "0.00", reconciliation_state: "attention_required", provider_readiness: { filing: "not_configured", payment: "not_configured", remittance: "not_configured" }, run_counts: {}, member_dispositions: {}, payment_counts: {}, remittance_counts: {}, reporting_counts: {}, statement_counts: {}, adjustment_counts: {} }) as never);
    vi.mocked(usePayPeriods).mockReturnValue(query([{ id: "period-1", period_start: "2026-09-06", period_end: "2026-09-12", processing_date: "2026-09-14", payday: "2026-09-18", schedule_definition_id: "office.weekly.v1" }]) as never);
    vi.mocked(usePayrollPeriodOperations).mockReturnValue(query({
      period_start: "2026-09-06",
      period_end: "2026-09-12",
      policy_readiness: "READY",
      employees: [{
        employee_id: "employee-1",
        employee_number: "EMP-1",
        display_name: "Real Employee",
        accepted_minutes: 2400,
        regular_candidate_minutes: 2400,
        overtime_candidate_minutes: 0,
        compensation_readiness: "READY",
        withholding_readiness: "READY",
        gross_pay_readiness: "NOT_CALCULATED",
        payroll_review_status: "NOT_STARTED",
        exception_codes: [],
      }],
    }) as never);

    render(<MemoryRouter><PayrollRoute /></MemoryRouter>);
    fireEvent.click(screen.getByRole("button", { name: "Assemble Payroll" }));

    await waitFor(() => expect(assemble).toHaveBeenCalledWith({
      pay_period_id: "period-1",
      employee_ids: ["employee-1"],
      members: [{ employee_id: "employee-1", disposition: "pending_calculation" }],
      currency: "USD",
    }));
  });

  it("renders and invokes Review for a calculated run", async () => {
    permissionState.values = new Set(["COMPANY_PAYROLL_REPORTING_READ", "COMPANY_PAYROLL_RUN_REVIEW"]);
    const review = vi.fn().mockResolvedValue({ lifecycle: "reviewed" });
    vi.mocked(usePayrollRunActions).mockReturnValue({
      assemble: { isPending: false, mutateAsync: vi.fn() }, calculate: { isPending: false, mutateAsync: vi.fn() },
      review: { isPending: false, mutateAsync: review }, acceptReview: { isPending: false, mutateAsync: vi.fn() }, approve: { isPending: false, mutateAsync: vi.fn() },
      close: { isPending: false, mutateAsync: vi.fn() }, issuePaperCheck: { isPending: false, mutateAsync: vi.fn() },
      voidPaperCheck: { isPending: false, mutateAsync: vi.fn() }, reissuePaperCheck: { isPending: false, mutateAsync: vi.fn() },
    } as never);
    vi.mocked(usePayrollOperationsSummary).mockReturnValue(query({ blocker_count: 0, history_ready: true, aggregate_approved_gross: "100.00", aggregate_approved_net: "80.00", reconciliation_state: "reconciled", provider_readiness: { filing: "not_configured", payment: "not_configured", remittance: "not_configured" }, run_counts: { assembled: 1 }, member_dispositions: { ready: 1 }, payment_counts: {}, remittance_counts: {}, reporting_counts: {}, statement_counts: {}, adjustment_counts: {} }) as never);
    vi.mocked(usePayrollOperatingRegisters).mockReturnValue(query([{ run_id: "run-1", period_start: "2026-09-01", period_end: "2026-09-07", processing_date: "2026-09-08", payday: "2026-09-09", lifecycle: "assembled", review_state: "not_started", currency: "USD", members: [{ employee_id: "employee-1", employee_number: "E-1", employee_name: "Real Employee", status: "READY", blockers: [], accepted_minutes: 2400, regular_minutes: 2400, overtime_minutes: 0, compensation_authority_id: "comp-1", earnings: [], withholdings_deductions_liabilities: [], gross: "100.00", employee_taxes: "20.00", deductions: "0.00", net_pay: "80.00", employer_liabilities: "0.00", tax_rule_version: "2026", money_version: "1", calculation_digest: "digest" }], liability_totals: { employee_taxes: "20.00", employee_deductions: "0.00", employer_liabilities: "0.00" }, manual_tax_filing_payment_required: true, run_digest: "run" }]) as never);
    render(<MemoryRouter><PayrollRoute /></MemoryRouter>);
    const reviewButton = screen.getByRole("button", { name: "Review Payroll" });
    expect(reviewButton).toBeEnabled();
    fireEvent.click(reviewButton);
    await waitFor(() => expect(review).toHaveBeenCalledWith({ runId: "run-1", reason: "Operator reviewed Payroll register" }));
  });

  it("renders and invokes the explicit review acceptance transition", async () => {
    permissionState.values = new Set(["COMPANY_PAYROLL_REPORTING_READ", "COMPANY_PAYROLL_RUN_REVIEW"]);
    const acceptReview = vi.fn().mockResolvedValue({ lifecycle: "reviewed", review_state: "accepted" });
    vi.mocked(usePayrollRunActions).mockReturnValue({
      assemble: { isPending: false, mutateAsync: vi.fn() }, calculate: { isPending: false, mutateAsync: vi.fn() },
      review: { isPending: false, mutateAsync: vi.fn() }, acceptReview: { isPending: false, mutateAsync: acceptReview }, approve: { isPending: false, mutateAsync: vi.fn() },
      close: { isPending: false, mutateAsync: vi.fn() }, issuePaperCheck: { isPending: false, mutateAsync: vi.fn() },
      voidPaperCheck: { isPending: false, mutateAsync: vi.fn() }, reissuePaperCheck: { isPending: false, mutateAsync: vi.fn() },
    } as never);
    vi.mocked(usePayrollOperationsSummary).mockReturnValue(query({ blocker_count: 0, history_ready: true, aggregate_approved_gross: "100.00", aggregate_approved_net: "80.00", reconciliation_state: "reconciled", provider_readiness: { filing: "not_configured", payment: "not_configured", remittance: "not_configured" }, run_counts: { under_review: 1 }, member_dispositions: { ready: 1 }, payment_counts: {}, remittance_counts: {}, reporting_counts: {}, statement_counts: {}, adjustment_counts: {} }) as never);
    vi.mocked(usePayrollOperatingRegisters).mockReturnValue(query([{ run_id: "run-1", period_start: "2026-09-01", period_end: "2026-09-07", processing_date: "2026-09-08", payday: "2026-09-09", lifecycle: "under_review", review_state: "under_review", currency: "USD", members: [], liability_totals: {}, manual_tax_filing_payment_required: true, run_digest: "run" }]) as never);

    render(<MemoryRouter><PayrollRoute /></MemoryRouter>);
    fireEvent.click(screen.getByRole("button", { name: "Accept Review" }));

    await waitFor(() => expect(acceptReview).toHaveBeenCalledWith({ runId: "run-1", reason: "Operator accepted reviewed Payroll register" }));
  });

  it("shows the owner-facing first Payroll readiness checklist", () => {
    permissionState.values = new Set(["COMPANY_PAYROLL_REPORTING_READ", "COMPANY_TIMEKEEPING_ADMIN_READ"]);
    vi.mocked(usePayrollOperationsSummary).mockReturnValue(query({ blocker_count: 2, history_ready: false, aggregate_approved_gross: "0.00", aggregate_approved_net: "0.00", reconciliation_state: "attention_required", provider_readiness: { filing: "not_configured", payment: "not_configured", remittance: "not_configured" }, run_counts: {}, member_dispositions: {}, payment_counts: {}, remittance_counts: {}, reporting_counts: {}, statement_counts: {}, adjustment_counts: {} }) as never);
    vi.mocked(usePayrollPeriodOperations).mockReturnValue(query({ contract_version: "v1", pay_period_id: "period-1", period_start: "2026-09-01", period_end: "2026-09-07", policy_readiness: "MISSING_CONFIGURATION", employees: [{ employee_id: "employee-1", employee_number: "E-1", display_name: "Real Employee", home_branch_id: null, accepted_minutes: 0, regular_candidate_minutes: null, overtime_candidate_minutes: null, compensation_readiness: "MISSING", withholding_readiness: "MISSING", gross_pay_readiness: "BLOCKED", exception_codes: ["TIME_EVIDENCE_MISSING"], payroll_review_status: "BLOCKED", time_evidence_revision_ids: [] }], limitations: [] }) as never);
    render(<MemoryRouter><PayrollRoute /></MemoryRouter>);
    expect(screen.getByRole("heading", { name: "Next payroll steps" })).toBeVisible();
    expect(screen.getByText("Approved Payroll policy")).toBeVisible();
    expect(screen.getAllByText("Owner / Payroll admin").length).toBeGreaterThan(0);
    expect(screen.getByText("Employee / accountant")).toBeVisible();
     expect(screen.getByText("Manager / Timekeeper")).toBeVisible();
  });

  it("shows the ordered First Payroll start-here path before a pay period exists", () => {
    permissionState.values = new Set(["COMPANY_PAYROLL_REPORTING_READ"]);
    vi.mocked(usePayrollOperationsSummary).mockReturnValue(query({ blocker_count: 0, history_ready: false, aggregate_approved_gross: "0.00", aggregate_approved_net: "0.00", reconciliation_state: "attention_required", provider_readiness: { filing: "not_configured", payment: "not_configured", remittance: "not_configured" }, run_counts: {}, member_dispositions: {}, payment_counts: {}, remittance_counts: {}, reporting_counts: {}, statement_counts: {}, adjustment_counts: {} }) as never);
    vi.mocked(useCurrentPayPeriod).mockReturnValue(query(null) as never);
    vi.mocked(usePayPeriods).mockReturnValue(query([]) as never);

    render(<MemoryRouter><PayrollRoute /></MemoryRouter>);

    expect(screen.getByRole("heading", { name: "First Payroll: start here" })).toBeVisible();
    expect(screen.getByText("1. Company payroll policy")).toBeVisible();
    expect(screen.getByText("2. Pay period")).toBeVisible();
    expect(screen.getByText("3. Employee pay and tax setup")).toBeVisible();
    expect(screen.getByText("4. Review and accept time")).toBeVisible();
    expect(screen.getByText("5. Calculate → review → approve → close")).toBeVisible();
    expect(screen.getByRole("link", { name: "Open Payroll policy setup" })).toHaveAttribute("href", "/payroll#payroll-policy-setup");
    expect(screen.getByRole("link", { name: "Open pay-period setup" })).toHaveAttribute("href", "/payroll#pay-periods");
    expect(screen.getByRole("link", { name: "Open Employee payroll setup" })).toHaveAttribute("href", "/payroll#payroll-period-review");
    expect(screen.getByRole("link", { name: "Open Time & Attendance" })).toHaveAttribute("href", "/employees#timecard-operations");
    expect(screen.getByText("SETUP REQUIRED")).toBeVisible();
    expect(screen.queryByText("READY TO ASSEMBLE")).not.toBeInTheDocument();
    expect(screen.getByText(/no Payroll is calculated or paid from setup/i)).toBeVisible();
  });

  it("does not require company-wide historical reconciliation to assemble a current period", () => {
    permissionState.values = new Set([
      "COMPANY_PAYROLL_REPORTING_READ",
      "COMPANY_TIMEKEEPING_ADMIN_READ",
      "COMPANY_PAYROLL_RUN_ASSEMBLE",
    ]);
    vi.mocked(usePayrollOperationsSummary).mockReturnValue(query({ blocker_count: 0, history_ready: false, aggregate_approved_gross: "0.00", aggregate_approved_net: "0.00", reconciliation_state: "attention_required", provider_readiness: { filing: "not_configured", payment: "not_configured", remittance: "not_configured" }, run_counts: {}, member_dispositions: {}, payment_counts: {}, remittance_counts: {}, reporting_counts: {}, statement_counts: {}, adjustment_counts: {} }) as never);
    vi.mocked(useCurrentPayPeriod).mockReturnValue(query({ id: "period-1" }) as never);
    vi.mocked(usePayrollPeriodOperations).mockReturnValue(query({
      contract_version: "v1",
      pay_period_id: "period-1",
      period_start: "2026-09-01",
      period_end: "2026-09-07",
      policy_readiness: "READY",
      employees: [{ employee_id: "employee-1", employee_number: "E-1", display_name: "Real Employee", home_branch_id: null, accepted_minutes: 480, regular_candidate_minutes: 480, overtime_candidate_minutes: 0, compensation_readiness: "READY", withholding_readiness: "READY", gross_pay_readiness: "NOT_CALCULATED", exception_codes: [], payroll_review_status: "NOT_STARTED", time_evidence_revision_ids: [] }],
      limitations: [],
    }) as never);

    render(<MemoryRouter><PayrollRoute /></MemoryRouter>);

    expect(screen.getByText("READY TO ASSEMBLE")).toBeVisible();
    expect(screen.getByText(/historical reconciliation: deferred/i)).toBeVisible();
  });

  it("activates same-route payroll sections instead of relying on browser hash scrolling", () => {
    permissionState.values = new Set(["COMPANY_PAYROLL_REPORTING_READ", "COMPANY_PAYROLL_POLICY_READ"]);
    vi.mocked(usePayrollOperationsSummary).mockReturnValue(query({ blocker_count: 0, history_ready: false, aggregate_approved_gross: "0.00", aggregate_approved_net: "0.00", reconciliation_state: "attention_required", provider_readiness: { filing: "not_configured", payment: "not_configured", remittance: "not_configured" }, run_counts: {}, member_dispositions: {}, payment_counts: {}, remittance_counts: {}, reporting_counts: {}, statement_counts: {}, adjustment_counts: {} }) as never);
    const scrollIntoView = vi.fn();
    const originalScrollIntoView = HTMLElement.prototype.scrollIntoView;
    Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: scrollIntoView });
    function LocationProbe() {
      const location = useLocation();
      return <output data-testid="route-location">{location.pathname}{location.hash}</output>;
    }

    try {
      render(<MemoryRouter initialEntries={["/payroll"]}><LocationProbe /><PayrollRoute /></MemoryRouter>);
      fireEvent.click(screen.getByRole("link", { name: "Open Payroll policy setup" }));
      expect(scrollIntoView).toHaveBeenCalledWith({ behavior: "smooth", block: "start" });
      expect(screen.getByTestId("route-location")).toHaveTextContent("/payroll#payroll-policy-setup");
    } finally {
      if (originalScrollIntoView) Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: originalScrollIntoView });
      else delete (HTMLElement.prototype as { scrollIntoView?: unknown }).scrollIntoView;
    }
  });

  it("renders and invokes Approve Payroll for reviewed accepted state", async () => {
    permissionState.values = new Set(["COMPANY_PAYROLL_REPORTING_READ", "COMPANY_PAYROLL_RUN_APPROVE"]);
    const approve = vi.fn();
    vi.mocked(usePayrollRunActions).mockReturnValue({ assemble: { isPending: false, mutateAsync: vi.fn() }, calculate: { isPending: false, mutateAsync: vi.fn() }, review: { isPending: false, mutateAsync: vi.fn() }, acceptReview: { isPending: false, mutateAsync: vi.fn() }, approve: { isPending: false, mutateAsync: approve }, close: { isPending: false, mutateAsync: vi.fn() }, issuePaperCheck: { isPending: false, mutateAsync: vi.fn() }, voidPaperCheck: { isPending: false, mutateAsync: vi.fn() }, reissuePaperCheck: { isPending: false, mutateAsync: vi.fn() } } as never);
    vi.mocked(usePayrollOperationsSummary).mockReturnValue(query({ blocker_count: 0, history_ready: true, aggregate_approved_gross: "100.00", aggregate_approved_net: "80.00", reconciliation_state: "reconciled", provider_readiness: { filing: "not_configured", payment: "not_configured", remittance: "not_configured" }, run_counts: { reviewed: 1 }, member_dispositions: { ready: 1 }, payment_counts: {}, remittance_counts: {}, reporting_counts: {}, statement_counts: {}, adjustment_counts: {} }) as never);
    vi.mocked(usePayrollOperatingRegisters).mockReturnValue(query([{ run_id: "run-2", period_start: "2026-09-01", period_end: "2026-09-07", processing_date: "2026-09-08", payday: "2026-09-09", lifecycle: "reviewed", review_state: "accepted", currency: "USD", members: [], liability_totals: {}, manual_tax_filing_payment_required: true, run_digest: "run" }]) as never);
    render(<MemoryRouter><PayrollRoute /></MemoryRouter>);
    const approveButton = screen.getByRole("button", { name: "Approve Payroll" });
    expect(approveButton).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Calculate" })).not.toBeInTheDocument();
    fireEvent.click(approveButton);
    await waitFor(() => expect(approve).toHaveBeenCalledWith({ runId: "run-2", reason: "Owner approved Payroll register" }));
  });
});
