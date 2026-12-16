import { isAxiosError } from "axios";
import { Link, useSearchParams } from "react-router";
import { useEffect, useState } from "react";

import {
  type BalanceSheet,
  type FinancialReport,
  type GeneralLedger,
  type IncomeStatement,
  type ReportName,
  type StatementRow,
  type TrialBalance,
} from "../api/financialReporting";
import { useAuth, useHasPermission } from "../auth";
import { QboHistoricalArchive } from "../components/accounting/QboHistoricalArchive";
import { QboSourceEvidence } from "../components/accounting/QboSourceEvidence";
import { useFinancialReport } from "../hooks/useFinancialReporting";
import {
  Alert,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Input,
  Select,
  Spinner,
} from "../ui";

const today = new Date().toISOString().slice(0, 10);
const yearStart = `${today.slice(0, 4)}-01-01`;

const isTrialBalance = (value: FinancialReport): value is TrialBalance =>
  value.manifest.report_name === "trial_balance";
const isBalanceSheet = (value: FinancialReport): value is BalanceSheet =>
  value.manifest.report_name === "balance_sheet";
const isIncomeStatement = (value: FinancialReport): value is IncomeStatement =>
  value.manifest.report_name === "income_statement";

function reportLabel(value: string): string {
  return value === "income_statement"
    ? "Profit & Loss"
    : value.replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function formatAmount(value: string, currency: string): string {
  if (!/^-?(?:0|[1-9]\d{0,15})\.\d{2}$/.test(value) || value === "-0.00") {
    return "Unavailable";
  }
  let formatter: Intl.NumberFormat;
  try {
    formatter = new Intl.NumberFormat("en-US", { style: "currency", currency });
  } catch {
    return "Unavailable";
  }
  const options = formatter.resolvedOptions();
  if (options.minimumFractionDigits !== 2 || options.maximumFractionDigits !== 2) {
    return "Unavailable";
  }
  const negative = value.startsWith("-");
  const [integer, fraction] = (negative ? value.slice(1) : value).split(".");
  const grouped = BigInt(integer).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const parts = formatter.formatToParts(negative ? -0 : 0);
  const integerIndex = parts.findIndex((part) => part.type === "integer");
  const decimalIndex = parts.findIndex((part) => part.type === "decimal");
  const fractionIndex = parts.findIndex((part) => part.type === "fraction");
  if (
    integerIndex < 0 || decimalIndex !== integerIndex + 1 || fractionIndex !== decimalIndex + 1 ||
    parts[fractionIndex]?.value.length !== 2 || parts.filter((part) => part.type === "currency").length !== 1
  ) {
    return "Unavailable";
  }
  const prefix = parts.slice(0, integerIndex).map((part) => part.value).join("");
  const suffix = parts.slice(fractionIndex + 1).map((part) => part.value).join("");
  return `${prefix}${grouped}.${fraction}${suffix}`;
}

function StatementSection({
  title,
  rows,
  currency,
}: {
  title: string;
  rows: StatementRow[];
  currency: string;
}) {
  return (
    <section data-financial-section={title.toLowerCase()}>
      <h3 className="mb-2 font-semibold">{title}</h3>
      {rows.length === 0 ? (
        <p className="text-sm text-content-muted">
          No posted {title.toLowerCase()} accounts exist for this report scope.
        </p>
      ) : (
      <table className="w-full text-sm">
        <tbody>
          {rows.map((row) => (
            <tr className="border-b border-stroke" data-account-id={row.account_id} data-account-code={row.code} data-account-name={row.name} key={row.account_id}>
              <td className="py-2" data-financial-account-label data-formatted-value={`${row.code} · ${row.name}`}>
                {row.code} · {row.name}
              </td>
              <td className="py-2 text-right tabular-nums" data-financial-field="amount" data-raw-value={row.amount} data-formatted-value={formatAmount(row.amount, currency)}>{formatAmount(row.amount, currency)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      )}
    </section>
  );
}

function ReportBody({ report }: { report: FinancialReport }) {
  if (isTrialBalance(report)) {
    if (report.rows.length === 0) {
      return <p className="text-content-muted">No posted account balances exist for this report scope.</p>;
    }
    return (
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left">
            <th>Account</th>
            <th>Beginning</th>
            <th>Debits</th>
            <th>Credits</th>
            <th>Ending</th>
          </tr>
        </thead>
        <tbody>
          {report.rows.map((row) => (
            <tr className="border-b border-stroke" data-account-id={row.account_id} data-account-code={row.code} data-account-name={row.name} key={row.account_id}>
              <td className="py-2" data-financial-account-label data-formatted-value={`${row.code} · ${row.name}`}>
                {row.code} · {row.name}
              </td>
              <td data-financial-field="beginning_balance" data-raw-value={row.beginning_balance} data-formatted-value={formatAmount(row.beginning_balance, report.manifest.currency)}>{formatAmount(row.beginning_balance, report.manifest.currency)}</td>
              <td data-financial-field="debits" data-raw-value={row.debits} data-formatted-value={formatAmount(row.debits, report.manifest.currency)}>{formatAmount(row.debits, report.manifest.currency)}</td>
              <td data-financial-field="credits" data-raw-value={row.credits} data-formatted-value={formatAmount(row.credits, report.manifest.currency)}>{formatAmount(row.credits, report.manifest.currency)}</td>
              <td data-financial-field="ending_balance" data-raw-value={row.ending_balance} data-formatted-value={formatAmount(row.ending_balance, report.manifest.currency)}>{formatAmount(row.ending_balance, report.manifest.currency)}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr className="font-semibold">
            <td>Total</td>
            {[
              ["total_beginning_balance", report.total_beginning_balance],
              ["total_debits", report.total_debits],
              ["total_credits", report.total_credits],
              ["total_ending_balance", report.total_ending_balance],
            ].map(([label, value]) => (
              <td key={label} data-financial-total={label} data-raw-value={value} data-formatted-value={formatAmount(value, report.manifest.currency)}>{formatAmount(value, report.manifest.currency)}</td>
            ))}
          </tr>
        </tfoot>
      </table>
    );
  }
  if (isBalanceSheet(report)) {
    return (
      <div className="grid gap-6 md:grid-cols-2">
        <StatementSection title="Assets" rows={report.assets} currency={report.manifest.currency} />
        <div className="space-y-6">
          <StatementSection title="Liabilities" rows={report.liabilities} currency={report.manifest.currency} />
          <StatementSection title="Equity" rows={report.equity} currency={report.manifest.currency} />
          <p className="font-semibold">
            Current earnings{" "}
            <span className="float-right tabular-nums" data-financial-total="current_earnings" data-raw-value={report.current_earnings} data-formatted-value={formatAmount(report.current_earnings, report.manifest.currency)}>
              {formatAmount(report.current_earnings, report.manifest.currency)}
            </span>
          </p>
        </div>
        <p className="font-bold">
          Total assets{" "}
          <span className="float-right tabular-nums" data-financial-total="total_assets" data-raw-value={report.total_assets} data-formatted-value={formatAmount(report.total_assets, report.manifest.currency)}>
            {formatAmount(report.total_assets, report.manifest.currency)}
          </span>
        </p>
        <div className="space-y-1 text-sm">
          <p>Total liabilities <span className="float-right tabular-nums" data-financial-total="total_liabilities" data-raw-value={report.total_liabilities} data-formatted-value={formatAmount(report.total_liabilities, report.manifest.currency)}>{formatAmount(report.total_liabilities, report.manifest.currency)}</span></p>
          <p>Total equity <span className="float-right tabular-nums" data-financial-total="total_equity" data-raw-value={report.total_equity} data-formatted-value={formatAmount(report.total_equity, report.manifest.currency)}>{formatAmount(report.total_equity, report.manifest.currency)}</span></p>
        </div>
        <p className="font-bold">
          Liabilities, equity, and current earnings{" "}
          <span className="float-right tabular-nums" data-financial-total="liabilities_equity_and_current_earnings" data-raw-value={report.liabilities_equity_and_current_earnings} data-formatted-value={formatAmount(report.liabilities_equity_and_current_earnings, report.manifest.currency)}>
            {formatAmount(report.liabilities_equity_and_current_earnings, report.manifest.currency)}
          </span>
        </p>
      </div>
    );
  }
  if (isIncomeStatement(report)) {
    return (
      <div className="space-y-6">
        <StatementSection title="Revenue" rows={report.revenue} currency={report.manifest.currency} />
        <StatementSection title="Expenses" rows={report.expenses} currency={report.manifest.currency} />
        <p className="font-bold">
          Net income{" "}
          <span className="float-right tabular-nums" data-financial-total="net_income" data-raw-value={report.net_income} data-formatted-value={formatAmount(report.net_income, report.manifest.currency)}>{formatAmount(report.net_income, report.manifest.currency)}</span>
        </p>
        <div className="space-y-1 text-sm">
          <p>Total revenue <span className="float-right tabular-nums" data-financial-total="total_revenue" data-raw-value={report.total_revenue} data-formatted-value={formatAmount(report.total_revenue, report.manifest.currency)}>{formatAmount(report.total_revenue, report.manifest.currency)}</span></p>
          <p>Total expenses <span className="float-right tabular-nums" data-financial-total="total_expenses" data-raw-value={report.total_expenses} data-formatted-value={formatAmount(report.total_expenses, report.manifest.currency)}>{formatAmount(report.total_expenses, report.manifest.currency)}</span></p>
        </div>
      </div>
    );
  }
  const ledger = report as GeneralLedger;
  if (ledger.rows.length === 0) {
    return <p className="text-content-muted">No posted General Ledger lines exist for this report period and scope.</p>;
  }
  return (
    <table className="w-full text-sm">
      <thead>
        <tr className="text-left">
          <th>Date</th>
          <th>Account</th>
          <th>Source</th>
          <th>Debit</th>
          <th>Credit</th>
          <th>Running</th>
        </tr>
      </thead>
      <tbody>
        {ledger.rows.map((row) => (
          <tr className="border-b border-stroke" data-line-id={row.line_id} data-account-code={row.account_code} data-account-name={row.account_name} key={row.line_id}>
            <td className="py-2">{row.effective_date}</td>
            <td data-financial-account-label data-formatted-value={`${row.account_code} · ${row.account_name}`}>
              {row.account_code} · {row.account_name}
            </td>
            <td>
              {row.source_type} · {row.source_identity}
            </td>
            <td data-financial-field="debit" data-raw-value={row.debit} data-formatted-value={formatAmount(row.debit, report.manifest.currency)}>{formatAmount(row.debit, report.manifest.currency)}</td>
            <td data-financial-field="credit" data-raw-value={row.credit} data-formatted-value={formatAmount(row.credit, report.manifest.currency)}>{formatAmount(row.credit, report.manifest.currency)}</td>
            <td data-financial-field="running_balance" data-raw-value={row.running_balance} data-formatted-value={formatAmount(row.running_balance, report.manifest.currency)}>{formatAmount(row.running_balance, report.manifest.currency)}</td>
          </tr>
        ))}
      </tbody>
      <tfoot>
        <tr className="font-semibold">
          <td colSpan={3}>Total</td>
          {[
            ["total_debits", ledger.total_debits],
            ["total_credits", ledger.total_credits],
            ["ending_balance", ledger.ending_balance],
          ].map(([label, value]) => (
            <td key={label} data-financial-total={label} data-raw-value={value} data-formatted-value={formatAmount(value, report.manifest.currency)}>{formatAmount(value, report.manifest.currency)}</td>
          ))}
        </tr>
      </tfoot>
    </table>
  );
}

export function FinancialReportsRoute() {
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedReport = searchParams.get("report");
  const initialReport: ReportName =
    requestedReport === "trial-balance" ||
    requestedReport === "balance-sheet" ||
    requestedReport === "income-statement" ||
    requestedReport === "general-ledger"
      ? requestedReport
      : "trial-balance";
  const accountId = searchParams.get("account") ?? "";
  const committedStartDate = searchParams.get("start") ?? yearStart;
  const committedEndDate = searchParams.get("end") ?? today;
  const committedBranchId = searchParams.get("branch") ?? "";
  const { activeCompany } = useAuth();
  const canRead = useHasPermission("COMPANY_ACCOUNTING_REPORT_READ");
  const [reportName, setReportName] = useState<ReportName>(initialReport);
  const [startDate, setStartDate] = useState(committedStartDate);
  const [endDate, setEndDate] = useState(committedEndDate);
  const [branchId, setBranchId] = useState(committedBranchId);
  useEffect(() => {
    setReportName(initialReport);
    setStartDate(committedStartDate);
    setEndDate(committedEndDate);
    setBranchId(committedBranchId);
  }, [initialReport, committedStartDate, committedEndDate, committedBranchId]);
  const request = {
    report: initialReport,
    startDate: committedStartDate,
    endDate: committedEndDate,
    branchId: committedBranchId,
    accountId: initialReport === "general-ledger" ? accountId : "",
  };
  const invalidPeriod = !endDate || Boolean(startDate && startDate > endDate);
  const invalidCommittedPeriod =
    !committedEndDate ||
    Boolean(committedStartDate && committedStartDate > committedEndDate);
  const report = useFinancialReport(request, canRead && !invalidCommittedPeriod);
  const nativeEvidenceNotAdmitted =
    report.isError &&
    isAxiosError(report.error) &&
    report.error.response?.status === 404;
  if (!canRead)
    return (
      <Alert variant="danger">
        You are not authorized to read financial statements.
      </Alert>
    );
  return (
    <div className="mx-auto max-w-7xl space-y-8 pb-12">
      <header>
        <p className="text-sm font-semibold text-action-primary">
          Accounting
        </p>
        <h1 className="mt-1 text-2xl font-bold sm:text-3xl">
          Financial reports
        </h1>
        <p className="mt-2 text-content-muted">
          Run Profit & Loss, Balance Sheet, and other reports across any date range. Canonical migrated and TwelveHats accounting data is included together when available.
        </p>
      </header>
      <section
        aria-label="Financial statements"
        className="space-y-6"
      >
        <div>
          <h2 className="text-xl font-semibold">
            Financial statements
          </h2>
          <p className="text-sm text-content-muted">
            Derived from canonical posted General Ledger entries.
          </p>
        </div>
        <Card>
          <CardHeader>
              <CardTitle>Statement of Cash Flows</CardTitle>
            <CardDescription>
              Review operating, investing, and financing cash movement with
              reconciliation evidence.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Link
              className="font-semibold text-action-primary"
              to="/accounting/banking?section=cash-flow"
            >
              Open Cash Flow
            </Link>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Report scope</CardTitle>
            <CardDescription>
              Branch reports exclude unassigned Company lines and are labeled as
              workpapers.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form
              className="grid gap-3 md:grid-cols-5"
              onSubmit={(event) => {
                event.preventDefault();
                if (invalidPeriod) return;
                const next = new URLSearchParams({
                  report: reportName,
                  start: startDate,
                  end: endDate,
                });
                if (branchId) next.set("branch", branchId);
                if (reportName === "general-ledger" && accountId) {
                  next.set("account", accountId);
                }
                setSearchParams(next);
              }}
            >
              <Select
                aria-label="Report"
                value={reportName}
                onChange={(event) =>
                  setReportName(event.target.value as ReportName)
                }
              >
                <option value="trial-balance">Trial Balance</option>
                <option value="balance-sheet">Balance Sheet</option>
                <option value="income-statement">Income Statement</option>
                <option value="general-ledger">General Ledger</option>
              </Select>
              <Input
                aria-label="Start date"
                type="date"
                value={startDate}
                onChange={(event) => setStartDate(event.target.value)}
              />
              <Input
                aria-label="End date"
                type="date"
                required
                value={endDate}
                onChange={(event) => setEndDate(event.target.value)}
              />
              <Select
                aria-label="Branch"
                value={branchId}
                onChange={(event) => setBranchId(event.target.value)}
              >
                <option value="">Company-wide</option>
                {(activeCompany?.branches ?? []).map((branch) => (
                  <option key={branch.id} value={branch.id}>
                    {branch.name}{branch.code ? ` (${branch.code})` : ""}
                  </option>
                ))}
              </Select>
              <Button type="submit">Generate</Button>
            </form>
            {invalidPeriod ? (
              <p className="mt-3 text-sm text-status-danger" role="alert">
                Choose a start date on or before the end date. No financial report was requested.
              </p>
            ) : null}
            {request.report === "general-ledger" && request.accountId ? (
              <p className="mt-3 text-sm text-content-muted">
                Account drilldown is active.{" "}
                <Link
                  className="font-semibold text-action-primary"
                  to={`/financial-reports?${(() => {
                    const next = new URLSearchParams(searchParams);
                    next.delete("account");
                    return next.toString();
                  })()}`}
                >
                  Clear account filter
                </Link>
              </p>
            ) : null}
          </CardContent>
        </Card>
        {report.isPending ? (
          <Spinner label="Generating financial report" />
        ) : report.isError ? (
          nativeEvidenceNotAdmitted ? (
            <Alert variant="warning" title="Native accounting evidence is not admitted">
              No posted TwelveHats General Ledger reporting context exists for
              this company and scope. Historical QuickBooks source evidence is
              available separately below, but it remains read-only evidence and
              is not substituted for native Accounting records.
            </Alert>
          ) : (
            <Alert variant="danger">
              The authoritative report could not be generated. Review Accounting
              reconciliation evidence.
            </Alert>
          )
        ) : report.data ? (
          <Card data-financial-report={report.data.manifest.report_name} data-financial-currency={report.data.manifest.currency}>
            <CardHeader>
              <CardTitle>
                {reportLabel(report.data.manifest.report_name)}
              </CardTitle>
              <CardDescription>
                {report.data.scope.scope_label} ·{" "}
                {report.data.manifest.currency} ·{" "}
                {report.data.manifest.accounting_basis} · cutoff{" "}
                {report.data.manifest.ledger_cutoff.slice(0, 12)}
              </CardDescription>
            </CardHeader>
            <CardContent>
              <div className="mb-5 grid gap-2 text-sm sm:grid-cols-5">
                <span>Integrity: {report.data.quality.integrity}</span>
                <span>Complete: {report.data.quality.completeness}</span>
                <span>Freshness: {report.data.quality.freshness}</span>
                <span>
                  Reconciliation: {report.data.quality.reconciliation}
                </span>
                <span>Review: {report.data.quality.review}</span>
              </div>
              <div className="overflow-x-auto">
                <ReportBody report={report.data} />
              </div>
              <p className="mt-5 break-all text-xs text-content-muted">
                Definition {report.data.manifest.definition_version} · checksum{" "}
                {report.data.manifest.checksum}
              </p>
            </CardContent>
          </Card>
        ) : null}
      </section>
      <section aria-label="QuickBooks historical accounting" className="space-y-4">
        <div>
          <h2 className="text-xl font-semibold">QuickBooks historical accounting</h2>
          <p className="text-sm text-content-muted">
            Read-only source-backed financial history, separate from TwelveHats posted accounting.
          </p>
        </div>
        <QboHistoricalArchive enabled={canRead} />
      </section>
      <details className="space-y-4">
        <summary className="cursor-pointer text-lg font-semibold">Audit &amp; source evidence</summary>
        <QboSourceEvidence enabled={canRead} includeHistoricalArchive={false} />
      </details>
    </div>
  );
}
