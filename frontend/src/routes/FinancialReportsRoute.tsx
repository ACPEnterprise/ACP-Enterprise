import { accountingDate } from "../presentation/accountingDate";
import { isAxiosError } from "axios";
import { Link, useSearchParams } from "react-router";
import { useState } from "react";

import {
  type BalanceSheet,
  type FinancialReport,
  financialReportEvidenceJson,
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
import { exactMoney } from "../presentation/decimalMoney";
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

const controlMessages: Record<string, string> = {
  matched: "All posted movements in this scope match the approved source ledger.",
  difference: "The posted movements differ from the approved source ledger. Review the source mapping and line amounts.",
  held: "An active exception affects this source ledger. Review the exception before relying on these balances.",
  invalid_source: "The source export failed its integrity check.",
  invalid_manifest: "The source ledger failed its integrity check.",
  unsupported_precision: "A movement exceeds the supported decimal precision.",
  unavailable: "The approved source ledger is unavailable or no longer current.",
};


function downloadCanonicalEvidence(report: FinancialReport) {
  const blob = new Blob([financialReportEvidenceJson(report)], {
    type: "application/json;charset=utf-8",
  });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `${report.manifest.report_name}-${report.manifest.as_of_date}-${report.manifest.checksum.slice(0, 12)}.json`;
  anchor.click();
  URL.revokeObjectURL(url);
}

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
  try {
    return exactMoney(value, currency);
  } catch {
    return "Unavailable";
  }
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
    <section>
      <h3 className="mb-2 font-semibold">{title}</h3>
      {rows.length === 0 ? (
        <p className="text-sm text-content-muted">
          No posted {title.toLowerCase()} accounts exist for this report scope.
        </p>
      ) : (
      <table className="w-full text-sm">
        <tbody>
          {rows.map((row) => (
            <tr className="border-b border-stroke" key={row.account_id}>
              <td className="py-2">
                {row.code} · {row.name}
              </td>
              <td className="py-2 text-right tabular-nums">{formatAmount(row.amount, currency)}</td>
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
            <tr className="border-b border-stroke" key={row.account_id}>
              <td className="py-2">
                {row.code} · {row.name}
              </td>
              <td>{formatAmount(row.beginning_balance, report.manifest.currency)}</td>
              <td>{formatAmount(row.debits, report.manifest.currency)}</td>
              <td>{formatAmount(row.credits, report.manifest.currency)}</td>
              <td>{formatAmount(row.ending_balance, report.manifest.currency)}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr className="border-t-2 border-stroke font-bold">
            <th className="py-2 text-left">Total</th>
            <td />
            <td aria-label="Trial Balance total debits">{formatAmount(report.total_debits, report.manifest.currency)}</td>
            <td aria-label="Trial Balance total credits">{formatAmount(report.total_credits, report.manifest.currency)}</td>
            <td />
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
            <span className="float-right tabular-nums">
              {formatAmount(report.current_earnings, report.manifest.currency)}
            </span>
          </p>
        </div>
        <p className="font-bold">
          Total assets{" "}
          <span aria-label="Balance Sheet total assets" className="float-right tabular-nums">
            {formatAmount(report.total_assets, report.manifest.currency)}
          </span>
        </p>
        <p className="font-bold">
          Liabilities, equity, and current earnings{" "}
          <span aria-label="Balance Sheet liabilities, equity, and current earnings" className="float-right tabular-nums">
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
        <p className="font-semibold">
          Total revenue{" "}
          <span aria-label="Profit and Loss total revenue" className="float-right tabular-nums">{formatAmount(report.total_revenue, report.manifest.currency)}</span>
        </p>
        <p className="font-semibold">
          Total expenses{" "}
          <span aria-label="Profit and Loss total expenses" className="float-right tabular-nums">{formatAmount(report.total_expenses, report.manifest.currency)}</span>
        </p>
        <p className="font-bold">
          Net income{" "}
          <span aria-label="Profit and Loss net income" className="float-right tabular-nums">{formatAmount(report.net_income, report.manifest.currency)}</span>
        </p>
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
          <tr className="border-b border-stroke" key={row.line_id}>
            <td className="py-2">{row.effective_date}</td>
            <td aria-label={`Account for ${row.account_code} source ${row.source_identity}`}>
              {row.account_code} · {row.account_name}
            </td>
            <td aria-label={`Source for ${row.account_code} source ${row.source_identity}`}>
              {row.source_system} · {row.source_type} · {row.source_identity}
              <details className="mt-1 max-w-xl text-xs text-content-muted">
                <summary className="cursor-pointer font-semibold text-action-primary">
                  Canonical audit evidence
                </summary>
                <dl className="mt-2 grid grid-cols-[max-content_1fr] gap-x-2 gap-y-1 break-all">
                  <dt>Line</dt><dd>{row.line_id} · ordinal {row.ordinal}</dd>
                  <dt>Account ID</dt><dd>{row.account_id}</dd>
                  <dt>Journal</dt><dd>{row.journal_id} · version {row.journal_version} · {row.journal_type}</dd>
                  <dt>Period</dt><dd>{row.period_name} · {row.period_id}</dd>
                  <dt>Branch</dt><dd>{row.branch_id ?? "Company unassigned"}</dd>
                  <dt>Posted</dt><dd>{row.posted_at}</dd>
                  <dt>Prepared by</dt><dd>{row.prepared_by_user_id}</dd>
                  <dt>Approved by</dt><dd>{row.approved_by_user_id}</dd>
                  <dt>Posting rule</dt><dd>{row.posting_rule_version}</dd>
                  <dt>Source digest</dt><dd>{row.source_digest}</dd>
                  <dt>Correlation</dt><dd>{row.correlation_id}</dd>
                  <dt>Journal description</dt><dd>{row.journal_description || "None"}</dd>
                  <dt>Line description</dt><dd>{row.line_description || "None"}</dd>
                  <dt>Reversal of</dt><dd>{row.reversal_of_id ?? "Not a reversal"}</dd>
                </dl>
              </details>
            </td>
            <td aria-label={`Debit for ${row.account_code} source ${row.source_identity}`}>{formatAmount(row.debit, report.manifest.currency)}</td>
            <td aria-label={`Credit for ${row.account_code} source ${row.source_identity}`}>{formatAmount(row.credit, report.manifest.currency)}</td>
            <td>{formatAmount(row.running_balance, report.manifest.currency)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function FinancialReportsRoute() {
  const { activeCompany } = useAuth();
  const today = accountingDate(activeCompany?.timezone);
  const canRead = useHasPermission("COMPANY_ACCOUNTING_REPORT_READ");
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedReport = searchParams.get("report");
  const initialReport: ReportName =
    requestedReport === "general-ledger" ||
    requestedReport === "trial-balance" ||
    requestedReport === "balance-sheet" ||
    requestedReport === "income-statement"
      ? requestedReport
      : "trial-balance";
  const accountId = searchParams.get("account") ?? "";
  const committedEndDate = searchParams.get("end") ?? today;
  const committedStartDate = searchParams.get("start") ?? `${committedEndDate.slice(0, 4)}-01-01`;
  const committedBranchId = searchParams.get("branch") ?? "";
  const [reportName, setReportName] = useState<ReportName>(initialReport);
  const [startDate, setStartDate] = useState(committedStartDate);
  const [endDate, setEndDate] = useState(committedEndDate);
  const [branchId, setBranchId] = useState(committedBranchId);
  const committedScope = [
    initialReport,
    committedStartDate,
    committedEndDate,
    committedBranchId,
  ].join("\u0000");
  const [renderedScope, setRenderedScope] = useState(committedScope);
  if (renderedScope !== committedScope) {
    setRenderedScope(committedScope);
    setReportName(initialReport);
    setStartDate(committedStartDate);
    setEndDate(committedEndDate);
    setBranchId(committedBranchId);
  }
  const request = {
    report: initialReport,
    startDate: committedStartDate,
    endDate: committedEndDate,
    branchId: committedBranchId,
    accountId: initialReport === "general-ledger" ? accountId : "",
  };
  const effectiveRequest = accountId
    ? { ...request, report: "general-ledger" as const, accountId }
    : request;
  const invalidPeriod = !endDate || Boolean(startDate && startDate > endDate);
  const invalidCommittedPeriod =
    !committedEndDate ||
    Boolean(committedStartDate && committedStartDate > committedEndDate);
  const report = useFinancialReport(
    effectiveRequest,
    canRead && !invalidCommittedPeriod,
  );
  const selectedAccountHasNoActivity =
    Boolean(effectiveRequest.accountId) &&
    report.isError &&
    isAxiosError(report.error) &&
    report.error.response?.status === 404;
  const nativeEvidenceNotAdmitted =
    !selectedAccountHasNoActivity &&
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
                value={accountId ? "general-ledger" : reportName}
                onChange={(event) => {
                  setReportName(event.target.value as ReportName);
                  if (accountId) {
                    const next = new URLSearchParams(searchParams);
                    next.set("report", event.target.value);
                    next.delete("account");
                    setSearchParams(next);
                  }
                }}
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
            <p className="mt-3 text-xs text-content-muted">
              Default date inputs are based on UTC. Generated evidence is labeled
              with the authoritative report timezone.
            </p>
            {effectiveRequest.report === "general-ledger" &&
            effectiveRequest.accountId ? (
              <p className="mt-3 text-sm text-content-muted">
                Account drilldown is active for the selected Chart of Accounts
                record.{" "}
                <Link
                  className="font-semibold text-action-primary"
                  to={`/financial-reports?${(() => {
                    const next = new URLSearchParams(searchParams);
                    next.set("report", "general-ledger");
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
          selectedAccountHasNoActivity ? (
            <Alert variant="warning" title="No report available for this account and scope">
              No General Ledger detail is available for the selected account,
              tenant, Branch, and date range. Clear the account filter or choose
              another authorized scope; this response does not establish a zero
              balance or the absence of a company ledger.
            </Alert>
          ) : nativeEvidenceNotAdmitted ? (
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
          <Card>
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
              <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
                <p className="text-sm text-content-muted">
                  Report timezone: {report.data.manifest.timezone} · generated {report.data.manifest.generated_at}
                </p>
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => downloadCanonicalEvidence(report.data!)}
                >
                  Download canonical JSON evidence
                </Button>
              </div>
              <div className="mb-5 grid gap-2 text-sm sm:grid-cols-5">
                <span>Integrity: {report.data.quality.integrity}</span>
                <span>Complete: {report.data.quality.completeness}</span>
                <span>Freshness: {report.data.quality.freshness}</span>
                <span>
                  Reconciliation: {report.data.quality.reconciliation}
                </span>
                <span>Review: {report.data.quality.review}</span>
              </div>
              {report.data.quality.control_state && (
                <div className="mb-4">
                  <Alert
                    variant={report.data.quality.control_state === "matched" ? "success" : "warning"}
                    title={report.data.quality.control_state === "matched" ? "Source ledger verified" : "Source review required"}
                  >
                    {controlMessages[report.data.quality.control_state] ?? "Source verification is incomplete."}
                    {report.data.quality.control_digest && (
                      <p className="mt-1 break-all text-xs">
                        Control v{report.data.quality.control_version} · SHA-256 {report.data.quality.control_digest}
                      </p>
                    )}
                    {report.data.quality.active_exception_count > 0 && (
                      <p className="mt-1 text-xs">
                        Active exceptions across the company · {report.data.quality.active_exception_count}
                      </p>
                    )}
                  </Alert>
                </div>
              )}
              <div className="overflow-x-auto">
                <ReportBody report={report.data} />
              </div>
              <div className="mt-5 space-y-1 break-all text-xs text-content-muted">
                <p>
                  Definition {report.data.manifest.definition_version} · checksum{" "}
                  {report.data.manifest.checksum}
                </p>
                <p>
                  Ledger cutoff {report.data.manifest.ledger_cutoff} · chart {report.data.manifest.chart_version_id} v{report.data.manifest.chart_version}
                </p>
                <p>
                  Accounting policies {report.data.manifest.accounting_policy_versions.join(", ") || "No contributing policy version"} · contributing lines {report.data.manifest.contributing_line_count}
                </p>
              </div>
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
