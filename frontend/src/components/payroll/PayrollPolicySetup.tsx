import { useState, type FormEvent } from "react";
import { useHasPermission } from "../../auth";
import {
  Alert,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "../../ui";
import {
  usePayrollPolicy,
  usePayrollPolicyActions,
} from "../../hooks/usePayroll";

const DAYS = [
  "Sunday",
  "Monday",
  "Tuesday",
  "Wednesday",
  "Thursday",
  "Friday",
  "Saturday",
];
const EARNINGS = [
  ["regular_hours", "Regular hourly wages"],
  ["salary", "Salary"],
  ["overtime", "Overtime"],
  ["commission", "Commission"],
  ["bonus", "Bonuses"],
  ["holiday", "Holiday pay"],
  ["vacation", "Vacation / PTO pay"],
  ["sick", "Sick pay"],
  ["other", "Other authorized earnings"],
] as const;
const LEAVE = [
  ["vacation", "Vacation"],
  ["sick", "Sick leave"],
  ["pto", "Paid time off"],
  ["unpaid", "Unpaid leave"],
] as const;
const field =
  "block w-full rounded-lg border border-stroke bg-surface px-3 py-2";
const scheduleId = (frequency: string, day: number, time: string) =>
  `company.${frequency}.${DAYS[day].toLowerCase()}.${time.replace(":", "")}.v1`;

export function PayrollPolicySetup() {
  const canRead = useHasPermission("COMPANY_PAYROLL_POLICY_READ");
  const canManage = useHasPermission("COMPANY_PAYROLL_POLICY_MANAGE");
  const canApprove = useHasPermission("COMPANY_PAYROLL_POLICY_APPROVE");
  const policy = usePayrollPolicy(canRead);
  const actions = usePayrollPolicyActions();
  const [message, setMessage] = useState("");
  const [frequency, setFrequency] = useState("weekly");
  const [workweekDay, setWorkweekDay] = useState("5");
  const [workweekTime, setWorkweekTime] = useState("00:00");
  const [overtimeEnabled, setOvertimeEnabled] = useState(true);
  const [earnings, setEarnings] = useState<string[]>([
    "regular_hours",
    "overtime",
  ]);
  const [leave, setLeave] = useState<string[]>([]);

  if (!canRead) return null;
  if (policy.isPending)
    return (
      <Card>
        <CardContent>Loading Payroll policy authority…</CardContent>
      </Card>
    );
  if (policy.isError || !policy.data)
    return (
      <Alert variant="danger" title="Payroll policy unavailable">
        No policy value was loaded or changed.
      </Alert>
    );
  const toggle = (values: string[], value: string, checked: boolean) =>
    checked
      ? [...new Set([...values, value])]
      : values.filter((item) => item !== value);
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const day = Number(workweekDay);
    const thresholdHours = Number(data.get("overtime_threshold_hours"));
    try {
      const result = await actions.draft.mutateAsync({
        policy_version: (policy.data.policy?.version ?? 0) + 1,
        effective_start: String(data.get("effective_start")),
        effective_end: String(data.get("effective_end") || "") || null,
        pay_frequency: frequency,
        schedule_definition_id: scheduleId(frequency, day, workweekTime),
        schedule_version: 1,
        regular_earning_categories: earnings,
        overtime: overtimeEnabled
          ? {
              weekly_threshold_minutes: thresholdHours * 60,
              daily_threshold_minutes: null,
              multiplier: String(data.get("overtime_multiplier")),
              double_time_threshold_minutes: null,
              double_time_multiplier: null,
              workweek_start_day: day,
              workweek_start_time: workweekTime,
              included_earning_categories: earnings,
              excluded_earning_categories: leave,
            }
          : null,
        break_treatment: String(data.get("break_treatment")),
        leave_category_refs: leave,
        holiday_policy_ref: String(data.get("holiday_policy") || "") || null,
        pto_policy_ref: String(data.get("pto_policy") || "") || null,
        salaried_time_requirement: String(
          data.get("salaried_time_requirement"),
        ),
        minimum_increment_minutes: null,
        rounding_rule: null,
        pre_finalization_correction_treatment: String(
          data.get("pre_finalization_correction_treatment"),
        ),
        post_finalization_adjustment_treatment: String(
          data.get("post_finalization_adjustment_treatment"),
        ),
        post_payment_adjustment_treatment: String(
          data.get("post_payment_adjustment_treatment"),
        ),
        cutoff_rule: String(data.get("cutoff_rule")),
        required_time_approvals: Number(data.get("required_time_approvals")),
        compensation_authority_required: true,
        payroll_run_approval_mode: String(
          data.get("payroll_run_approval_mode") ||
            "separate_authorized_approver",
        ),
        audit_reason: String(data.get("audit_reason")),
        supersedes_policy_id: policy.data.policy?.id ?? null,
      });
      setMessage(
        `Draft policy version ${String(result.version)} saved. An authorized approver must approve it before use.`,
      );
      event.currentTarget.reset();
    } catch {
      setMessage(
        "Policy draft was not saved. Review the highlighted selections and required dates.",
      );
    }
  };
  return (
    <Card id="payroll-policy-setup">
      <CardHeader>
        <CardTitle>Company payroll setup</CardTitle>
        <CardDescription>
          Choose the rules your company uses. Internal schedule identifiers and
          evidence digests are generated automatically.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        {message && (
          <Alert variant={message.includes("saved") ? "success" : "danger"}>
            {message}
          </Alert>
        )}
        {policy.data.policy && (
          <div className="rounded-lg border border-stroke p-3 text-sm">
            <strong>Approved policy v{policy.data.policy.version}</strong> ·
            effective {policy.data.policy.effective_start}
            {policy.data.policy.effective_end
              ? ` through ${policy.data.policy.effective_end}`
              : ""}
          </div>
        )}
        {policy.data.drafts.length > 0 && (
          <div className="space-y-2">
            <h3 className="font-semibold">Policies awaiting approval</h3>
            {policy.data.drafts.map((draft) => (
              <div
                className="flex flex-wrap items-center justify-between gap-2 rounded border border-stroke p-3 text-sm"
                key={draft.id}
              >
                <span>
                  Version {draft.version} · effective {draft.effective_start} ·{" "}
                  {draft.reason}
                </span>
                {canApprove && (
                  <Button
                    size="small"
                    type="button"
                    disabled={actions.approve.isPending}
                    onClick={() => void actions.approve.mutateAsync(draft.id)}
                  >
                    Approve policy
                  </Button>
                )}
              </div>
            ))}
          </div>
        )}
        {canManage ? (
          <form className="space-y-6" onSubmit={submit}>
            <section className="space-y-3">
              <h3 className="font-semibold">1. Payroll schedule</h3>
              <p className="text-sm text-content-muted">
                Set the recurring schedule. The pay period and payday for a
                specific run are chosen separately.
              </p>
              <div className="grid gap-3 md:grid-cols-2">
                <label>
                  Pay frequency
                  <select
                    className={field}
                    value={frequency}
                    onChange={(event) => setFrequency(event.target.value)}
                  >
                    <option value="weekly">Weekly</option>
                    <option value="biweekly">Biweekly</option>
                    <option value="semimonthly">Semimonthly</option>
                    <option value="monthly">Monthly</option>
                  </select>
                </label>
                <label>
                  Policy effective date
                  <input
                    className={field}
                    name="effective_start"
                    type="date"
                    required
                  />
                </label>
                <label>
                  End date (optional)
                  <input className={field} name="effective_end" type="date" />
                </label>
                <label>
                  Workweek begins
                  <select
                    className={field}
                    value={workweekDay}
                    onChange={(event) => setWorkweekDay(event.target.value)}
                  >
                    {DAYS.map((day, index) => (
                      <option value={index} key={day}>
                        {day}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Workweek begins at
                  <input
                    className={field}
                    type="time"
                    value={workweekTime}
                    onChange={(event) => setWorkweekTime(event.target.value)}
                    required
                  />
                </label>
                <label>
                  Required time approvals
                  <select
                    className={field}
                    name="required_time_approvals"
                    defaultValue="1"
                  >
                    <option value="1">One manager approval</option>
                    <option value="2">Two approvals</option>
                  </select>
                </label>
              </div>
            </section>
            <section className="space-y-3">
              <h3 className="font-semibold">2. Earnings and overtime</h3>
              <p className="text-sm text-content-muted">
                Select every earning type this company may use. This does not
                create employee earnings.
              </p>
              <div className="grid gap-2 sm:grid-cols-2">
                {EARNINGS.map(([value, text]) => (
                  <label className="flex items-center gap-2" key={value}>
                    <input
                      type="checkbox"
                      checked={earnings.includes(value)}
                      onChange={(event) =>
                        setEarnings(
                          toggle(earnings, value, event.target.checked),
                        )
                      }
                    />
                    {text}
                  </label>
                ))}
              </div>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={overtimeEnabled}
                  onChange={(event) => setOvertimeEnabled(event.target.checked)}
                />{" "}
                This company uses overtime rules
              </label>
              {overtimeEnabled && (
                <div className="grid gap-3 rounded-lg border border-stroke p-3 md:grid-cols-2">
                  <label>
                    Weekly threshold (hours)
                    <input
                      className={field}
                      name="overtime_threshold_hours"
                      type="number"
                      min="1"
                      step="0.25"
                      defaultValue="40"
                      required
                    />
                  </label>
                  <label>
                    Overtime multiplier
                    <select
                      className={field}
                      name="overtime_multiplier"
                      defaultValue="1.5"
                    >
                      <option value="1.5">1.5×</option>
                      <option value="2">2×</option>
                    </select>
                  </label>
                  <label>
                    Salary time treatment
                    <select
                      className={field}
                      name="salaried_time_requirement"
                      defaultValue="policy_dependent"
                    >
                      <option value="required">
                        Track time for salaried employees
                      </option>
                      <option value="not_required">
                        Time not required for salaried employees
                      </option>
                      <option value="policy_dependent">
                        Review per employee
                      </option>
                    </select>
                  </label>
                  <p className="text-sm text-content-muted md:col-span-2">
                    Overtime classification is reviewed per employee. Salary or
                    commission alone does not create an exemption.
                  </p>
                </div>
              )}
            </section>
            <section className="space-y-3">
              <h3 className="font-semibold">
                3. Breaks, leave, holidays and PTO
              </h3>
              <div className="grid gap-3 md:grid-cols-2">
                <label>
                  Break treatment
                  <select
                    className={field}
                    name="break_treatment"
                    defaultValue="recorded_breaks_only"
                  >
                    <option value="recorded_breaks_only">
                      Use recorded breaks only; never auto-deduct
                    </option>
                    <option value="paid_rest_unpaid_meal">
                      Paid rest breaks and recorded unpaid meals
                    </option>
                    <option value="paid_meals">Paid meal periods</option>
                  </select>
                </label>
                <label>
                  Holiday policy
                  <select
                    className={field}
                    name="holiday_policy"
                    defaultValue="not_configured"
                  >
                    <option value="not_configured">Not configured yet</option>
                    <option value="company_paid_holidays">
                      Company paid-holiday calendar
                    </option>
                    <option value="company_unpaid_holidays">
                      Company unpaid-holiday calendar
                    </option>
                  </select>
                </label>
                <label>
                  PTO policy
                  <select
                    className={field}
                    name="pto_policy"
                    defaultValue="not_offered"
                  >
                    <option value="not_offered">
                      No company-sponsored PTO plan
                    </option>
                    <option value="annual_allocation">Annual allocation</option>
                    <option value="accrual_by_hours">
                      Accrual by hours worked
                    </option>
                    <option value="accrual_by_period">
                      Accrual by pay period
                    </option>
                  </select>
                </label>
              </div>
              <p className="text-sm text-content-muted">
                An unconfigured policy is not treated as proof that an employee
                has no entitlement.
              </p>
              <div className="grid gap-2 sm:grid-cols-2">
                {LEAVE.map(([value, text]) => (
                  <label className="flex items-center gap-2" key={value}>
                    <input
                      type="checkbox"
                      checked={leave.includes(value)}
                      onChange={(event) =>
                        setLeave(toggle(leave, value, event.target.checked))
                      }
                    />
                    {text}
                  </label>
                ))}
              </div>
            </section>
            <section className="space-y-3">
              <h3 className="font-semibold">
                4. Approval and correction rules
              </h3>
              <div className="grid gap-3 md:grid-cols-2">
                <label>
                  Timecard approval
                  <select
                    className={field}
                    name="cutoff_rule"
                    defaultValue="approved_before_calculation"
                  >
                    <option value="approved_before_calculation">
                      All time must be approved before calculation
                    </option>
                    <option value="block_only_unapproved">
                      Block only employees with unapproved time
                    </option>
                  </select>
                </label>
                <label>
                  Payroll approval
                  <select
                    className={field}
                    name="payroll_run_approval_mode"
                    defaultValue="separate_authorized_approver"
                  >
                    <option value="separate_authorized_approver">
                      Preparation and approval require different authorized users
                    </option>
                    <option value="single_authorized_user">
                      One authorized user may prepare, review and approve
                    </option>
                  </select>
                </label>
                <label>
                  Before finalization
                  <select
                    className={field}
                    name="pre_finalization_correction_treatment"
                    defaultValue="append_only_reapproval"
                  >
                    <option value="append_only_reapproval">
                      Correct, re-review and re-approve
                    </option>
                    <option value="reopen_with_audit">
                      Reopen with audit reason
                    </option>
                  </select>
                </label>
                <label>
                  After finalization
                  <select
                    className={field}
                    name="post_finalization_adjustment_treatment"
                    defaultValue="append_only_adjustment"
                  >
                    <option value="append_only_adjustment">
                      Append an authorized adjustment
                    </option>
                    <option value="owner_review_required">
                      Require owner review
                    </option>
                  </select>
                </label>
                <label>
                  After payment
                  <select
                    className={field}
                    name="post_payment_adjustment_treatment"
                    defaultValue="append_only_post_payment"
                  >
                    <option value="append_only_post_payment">
                      Append a post-payment adjustment
                    </option>
                    <option value="void_and_replace_review">
                      Require void-and-replacement review
                    </option>
                  </select>
                </label>
              </div>
            </section>
            <section className="space-y-3">
              <h3 className="font-semibold">5. Review and save</h3>
              <p className="text-sm text-content-muted">
                Saving creates a draft only. An authorized approver must approve
                it before payroll can be assembled.
              </p>
              <label>
                Why is this policy being drafted?
                <textarea
                  className={`${field} min-h-24`}
                  name="audit_reason"
                  minLength={3}
                  required
                  placeholder="Describe the company decision or correction being recorded."
                />
              </label>
              <Button disabled={actions.draft.isPending} type="submit">
                Save payroll setup draft
              </Button>
            </section>
          </form>
        ) : (
          <p className="text-sm text-content-muted">
            Policy editing requires Payroll policy management authority. An
            authorized approver can approve a saved draft without editing it.
          </p>
        )}
      </CardContent>
    </Card>
  );
}
