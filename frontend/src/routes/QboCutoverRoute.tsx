import { Link, useSearchParams } from "react-router";

import { useHasPermission } from "../auth";
import type {
  QboAccountingEvidenceWorkspace,
  QboAmount,
} from "../api/qboAccountingEvidence";
import type {
  QboAdmissionRun,
  QboApplicationLedger,
  QboReviewItem,
  QboSourceEvidenceReadiness,
} from "../api/qboNativeApplication";
import {
  useQboAccountingEvidence,
  useQboSourceBackedArSummary,
} from "../hooks/useQboAccountingEvidence";
import {
  useQboApplicationLedger,
  useQboReviewQueue,
} from "../hooks/useQboNativeApplication";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Spinner,
} from "../ui";

type Section =
  | "source"
  | "migration"
  | "opening"
  | "ar"
  | "ap"
  | "payroll"
  | "inventory"
  | "reports"
  | "exceptions";

const sections: readonly [Section, string][] = [
  ["source", "Source"],
  ["migration", "Migration Control"],
  ["opening", "Opening Balances"],
  ["ar", "A/R"],
  ["ap", "A/P"],
  ["payroll", "Payroll"],
  ["inventory", "Inventory"],
  ["reports", "Report Parity"],
  ["exceptions", "Exceptions"],
];
const sectionValues = new Set<Section>(sections.map(([value]) => value));
const label = (value: string) =>
  value
    .replaceAll("_", " ")
    .toLowerCase()
    .replace(/^./, (letter) => letter.toUpperCase());
const when = (value: string | null | undefined) =>
  value ? new Date(value).toLocaleString() : "Unavailable";
const money = (value: QboAmount) =>
  value.amount === null || !value.currency
    ? "Unavailable"
    : new Intl.NumberFormat(undefined, {
        style: "currency",
        currency: value.currency,
      }).format(Number(value.amount));

export function QboCutoverRoute() {
  const canRead = useHasPermission("COMPANY_ACCOUNTING_REPORT_READ");
  const canReconcile = useHasPermission("COMPANY_ACCOUNTING_RECONCILE");
  const evidence = useQboAccountingEvidence("accrual", canRead);
  const ledger = useQboApplicationLedger(canRead);
  const review = useQboReviewQueue(canReconcile);
  const reportDate = evidence.data?.as_of?.slice(0, 10) ?? "";
  const arSummary = useQboSourceBackedArSummary(
    reportDate,
    canRead && Boolean(reportDate),
  );
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedSection = searchParams.get("section") as Section | null;
  const section =
    requestedSection && sectionValues.has(requestedSection)
      ? requestedSection
      : "source";
  const phaseState = searchParams.get("phaseState") ?? "all";
  const familyState = searchParams.get("familyState") ?? "all";
  const phasePage = Math.max(1, Number(searchParams.get("phasePage") ?? "1") || 1);
  const updateFilter = (name: string, value: string | null) => {
    const next = new URLSearchParams(searchParams);
    if (value === null || value === "all" || (name === "phasePage" && value === "1"))
      next.delete(name);
    else next.set(name, value);
    if (name !== "phasePage") next.delete("phasePage");
    setSearchParams(next);
  };

  if (!canRead)
    return (
      <Alert variant="danger">
        Accounting report permission is required to review QuickBooks cutover
        evidence.
      </Alert>
    );
  if (evidence.isLoading || ledger.isLoading)
    return <Spinner label="Loading QuickBooks cutover evidence" />;
  if (evidence.isError || ledger.isError || !evidence.data || !ledger.data)
    return (
      <Alert variant="danger">
        QuickBooks cutover evidence is unavailable. No missing balance has been
        treated as zero.
      </Alert>
    );
  const source = evidence.data;
  const custody = ledger.data.source_evidence;

  return (
    <div className="mx-auto max-w-7xl space-y-6 pb-12">
      <header>
        <p className="text-sm font-semibold text-action-primary">Accounting</p>
        <h1 className="text-2xl font-bold sm:text-3xl">QuickBooks Cutover</h1>
        <p className="mt-2 text-content-muted">
          Review source custody, opening-state readiness, control differences,
          and accountant exceptions without changing QuickBooks or posting
          Accounting.
        </p>
      </header>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <StatusCard
          title="Source package"
          state={custody.available ? "available" : "unavailable"}
          detail={
            custody.available
              ? `${custody.total_source_records ?? 0} records acquired`
              : (custody.reason ?? "Source package unavailable")
          }
        />
        <StatusCard
          title="Opening balances"
          state="unavailable"
          detail="Opening-package review contract required"
        />
        <StatusCard
          title="A/R control"
          state={arSummary.data ? "source available" : "incomplete"}
          detail="Control-to-subledger result required"
        />
        <StatusCard
          title="A/P control"
          state={source.bills.length ? "source available" : "incomplete"}
          detail="Control-to-subledger result required"
        />
        <StatusCard
          title="Transaction-family readiness"
          state={
            ledger.data.transaction_family_readiness?.state ===
            "NATIVE_APPLICATION_VERIFIED"
              ? "verified"
              : "held"
          }
          detail={
            ledger.data.transaction_family_readiness?.reason ??
            `${ledger.data.transaction_family_readiness?.families.length ?? 0} exact family readiness summaries`
          }
        />
      </div>
      <nav
        aria-label="QuickBooks cutover sections"
        className="flex flex-wrap gap-2"
      >
        {sections.map(([value, text]) => (
          <Button
            key={value}
            variant={section === value ? "primary" : "secondary"}
            onClick={() => updateFilter("section", value)}
          >
            {text}
          </Button>
        ))}
      </nav>
      {section === "source" && (
        <SourceReview
          source={source}
          custody={custody}
          transactionReadiness={ledger.data.transaction_family_readiness}
          familyState={familyState}
          onFamilyStateChange={(value) => updateFilter("familyState", value)}
        />
      )}
      {section === "migration" && (
        <MigrationControlReview
          run={ledger.data.admission_run ?? null}
          readiness={ledger.data.transaction_family_readiness}
          populationAuthorityDigest={custody.population_authority_digest}
          phaseState={phaseState}
          phasePage={phasePage}
          onPhaseStateChange={(value) => updateFilter("phaseState", value)}
          onPhasePageChange={(value) =>
            updateFilter("phasePage", String(value))
          }
        />
      )}
      {section === "opening" && <OpeningReview accounts={source.accounts} />}
      {section === "ar" && (
        <ArReview
          source={source}
          netOpenAr={arSummary.data?.net_open_ar ?? null}
          currency={arSummary.data?.currency ?? null}
          loading={arSummary.isLoading}
        />
      )}
      {section === "ap" && <ApReview source={source} />}
      {section === "payroll" && (
        <GatedSection
          title="Payroll accounting review"
          message="The current QBO cutover contract does not expose Payroll opening-liability reconciliation here."
          destination="/payroll"
          destinationLabel="Open Payroll readiness"
        />
      )}
      {section === "inventory" && (
        <GatedSection
          title="Inventory and Job Cost review"
          message="The current QBO cutover contract does not expose inventory opening-value or Job Cost reconciliation here."
          destination="/inventory"
          destinationLabel="Open Inventory"
        />
      )}
      {section === "reports" && (
        <GatedSection
          title="Report parity"
          message="Use Financial Reports for native posted reports. A cutoff-matched QBO-to-ACP parity result is not yet exposed."
          destination="/financial-reports"
          destinationLabel="Open Financial Reports"
        />
      )}
      {section === "exceptions" && (
        <ExceptionReview
          canReconcile={canReconcile}
          loading={review.isLoading}
          failed={review.isError}
          items={review.data ?? []}
        />
      )}
    </div>
  );
}

function StatusCard({
  title,
  state,
  detail,
}: {
  title: string;
  state: string;
  detail: string;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
      </CardHeader>
      <CardContent>
        <Badge
          variant={
            state === "available"
              ? "success"
              : state === "unavailable"
                ? "warning"
                : "neutral"
          }
        >
          {label(state)}
        </Badge>
        <p className="mt-2 text-sm text-content-muted">{detail}</p>
      </CardContent>
    </Card>
  );
}

function SourceReview({
  source,
  custody,
  transactionReadiness,
  familyState,
  onFamilyStateChange,
}: {
  source: QboAccountingEvidenceWorkspace;
  custody: QboSourceEvidenceReadiness;
  transactionReadiness: QboApplicationLedger["transaction_family_readiness"];
  familyState: string;
  onFamilyStateChange: (value: string) => void;
}) {
  const families =
    transactionReadiness?.families.filter(
      (family) =>
        familyState === "all" || family.readiness_state === familyState,
    ) ?? [];
  return (
    <Card>
      <CardHeader>
        <CardTitle>Source and cutoff review</CardTitle>
        <CardDescription>
          Sealed, read-only QuickBooks evidence. Credentials and provider
          secrets are never shown.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Fact
            name="Source company"
            value={
              source.company_identity_sha256
                ? `Verified identity ${source.company_identity_sha256.slice(0, 12)}`
                : "Unavailable"
            }
          />
          <Fact
            name="Provider environment"
            value={label(source.provider_environment)}
          />
          <Fact name="Source as of" value={when(source.as_of)} />
          <Fact name="Acquired" value={when(source.acquired_at)} />
          <Fact
            name="Cutoff"
            value={source.as_of?.slice(0, 10) ?? "Unavailable"}
          />
          <Fact
            name="Package status"
            value={custody.available ? "Available" : "Unavailable"}
          />
          <Fact name="Completeness" value={label(source.completeness)} />
          <Fact
            name="Replay / digest"
            value={
              source.snapshot_digest
                ? `Digest verified · ${source.snapshot_digest.slice(0, 12)}`
                : "Unavailable"
            }
          />
        </dl>
        <div>
          <div className="flex flex-wrap items-end justify-between gap-3">
            <h3 className="font-semibold">Transaction evidence progression</h3>
            <label className="text-sm">
              Readiness filter
              <select
                aria-label="Transaction family readiness filter"
                className="ml-2 rounded border border-stroke bg-surface px-2 py-1"
                value={familyState}
                onChange={(event) => onFamilyStateChange(event.target.value)}
              >
                <option value="all">All</option>
                <option value="HOLD">Hold</option>
                <option value="EVIDENCE_ADMISSION_READY">Evidence ready</option>
                <option value="NATIVE_APPLICATION_READY">Application ready</option>
                <option value="NATIVE_APPLICATION_VERIFIED">Verified</option>
              </select>
            </label>
          </div>
          <p className="mt-1 text-sm text-content-muted">
            Exact receipt and dependency digests only; this grants no native
            mutation or posting authority.
          </p>
          {families.length ? (
            <ul className="mt-3 grid gap-2 sm:grid-cols-2">
              {families.map((family) => (
                <li
                  className="rounded border border-stroke p-3"
                  key={family.family}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span>{label(family.family)}</span>
                    <Badge>{label(family.readiness_state)}</Badge>
                  </div>
                  <p className="mt-1 text-xs text-content-muted">
                    {family.source_count} source record(s) · receipt-bound
                    summary {family.family_readiness_digest.slice(0, 12)}
                  </p>
                  <p className="mt-1 text-xs text-content-muted">
                    {label(family.native_application_disposition)} · maximum{" "}
                    {label(family.maximum_readiness_state)}
                  </p>
                </li>
              ))}
            </ul>
          ) : (
            <Alert variant="warning">
              Exact family receipt evidence is unavailable. Every transaction
              family remains held.
            </Alert>
          )}
        </div>
        {source.limitations.length ? (
          <Alert variant="warning" title="Unresolved source gaps">
            <ul className="list-disc pl-5">
              {source.limitations.map((item) => (
                <li key={item}>{label(item)}</li>
              ))}
            </ul>
          </Alert>
        ) : (
          <Alert variant="success">
            No limitation is reported by the current source projection.
          </Alert>
        )}
        <details>
          <summary>Technical provenance</summary>
          <p className="break-all text-xs">
            Manifest {source.source_manifest_sha256 ?? "unavailable"} · Snapshot{" "}
            {source.snapshot_id ?? "unavailable"}
          </p>
        </details>
      </CardContent>
    </Card>
  );
}

function MigrationControlReview({
  run,
  readiness,
  populationAuthorityDigest,
  phaseState,
  phasePage,
  onPhaseStateChange,
  onPhasePageChange,
}: {
  run: QboAdmissionRun | null;
  readiness: QboApplicationLedger["transaction_family_readiness"];
  populationAuthorityDigest: string | undefined;
  phaseState: string;
  phasePage: number;
  onPhaseStateChange: (value: string) => void;
  onPhasePageChange: (value: number) => void;
}) {
  const pageSize = 10;
  const phases =
    run?.phases.filter(
      (phase) => phaseState === "all" || phase.state === phaseState,
    ) ?? [];
  const pageCount = Math.max(1, Math.ceil(phases.length / pageSize));
  const currentPage = Math.min(phasePage, pageCount);
  const page = phases.slice(
    (currentPage - 1) * pageSize,
    currentPage * pageSize,
  );
  const verification = run?.native_verification;
  const controls = verification?.controls ?? [];
  const reviewer = verification?.reviewer;
  const familyHoldCount =
    readiness?.families.reduce(
      (total, family) => total + (family.state_counts.HOLD ?? 0),
      0,
    ) ?? 0;

  if (!run)
    return (
      <Alert variant="warning" title="Migration run evidence unavailable">
        No tenant- and Branch-scoped admission run is available. The browser
        cannot infer a plan, execution, readback, reviewer, or zero-variance
        result.
      </Alert>
    );

  return (
    <div className="space-y-4">
      <Alert variant="warning" title="Browser execution is disabled">
        Native application requires the separately reviewed, owner-only CLI,
        exact disposable-environment authorization, and approved service
        adapters. This page is read-only and cannot execute or post Accounting.
      </Alert>
      <Card>
        <CardHeader>
          <CardTitle>Governed migration identity</CardTitle>
          <CardDescription>
            Exact tenant-scoped receipts. Full digests are shown for independent
            verification; credentials and source bytes are never returned.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <Fact name="Run" value={run.id} />
            <Fact name="Branch" value={run.branch_id} />
            <Fact name="Source run" value={run.source_run_id} />
            <Fact name="Package digest" value={run.package_digest} />
            <Fact name="Authority digest" value={run.authority_digest} />
            <Fact
              name="Population authority"
              value={populationAuthorityDigest ?? "Unavailable"}
            />
            <Fact
              name="Candidate SHA"
              value="Unavailable in current ledger readback"
            />
            <Fact name="Disposition" value={label(run.disposition_state)} />
            <Fact
              name="Phase graph"
              value={`Version ${run.native_verification.phase_graph_version}`}
            />
          </dl>
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>Phase checkpoints</CardTitle>
          <CardDescription>
            Independently committed phase facts. A later failure does not imply
            rollback of earlier phases.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <label className="text-sm">
            Phase state
            <select
              aria-label="Migration phase state filter"
              className="ml-2 rounded border border-stroke bg-surface px-2 py-1"
              value={phaseState}
              onChange={(event) => onPhaseStateChange(event.target.value)}
            >
              <option value="all">All</option>
              <option value="STARTED">Started</option>
              <option value="COMPLETED">Completed</option>
              <option value="FAILED">Failed</option>
            </select>
          </label>
          {page.length ? (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[64rem] text-left text-sm">
                <thead>
                  <tr>
                    <th>Order</th>
                    <th>Phase</th>
                    <th>State</th>
                    <th>Attempt</th>
                    <th>Counts</th>
                    <th>Result / reason digest</th>
                    <th>Recorded</th>
                  </tr>
                </thead>
                <tbody>
                  {page.map((phase) => (
                    <tr
                      className="border-t border-stroke align-top"
                      key={`${phase.phase_name}-${phase.attempt}-${phase.recorded_at}`}
                    >
                      <td>{phase.phase_order}</td>
                      <td>{label(phase.phase_name)}</td>
                      <td><Badge>{label(phase.state)}</Badge></td>
                      <td>{phase.attempt}</td>
                      <td className="break-all">
                        {phase.result_counts
                          ? Object.entries(phase.result_counts)
                              .map(([name, count]) => `${label(name)}: ${count}`)
                              .join(" · ")
                          : "Unavailable"}
                      </td>
                      <td className="max-w-xs break-all text-xs">
                        {phase.result_digest ?? phase.reason_digest ?? "Unavailable"}
                      </td>
                      <td>{when(phase.recorded_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <Alert variant="warning">No phase evidence matches this filter.</Alert>
          )}
          <div className="flex items-center justify-between gap-3 text-sm">
            <Button
              variant="secondary"
              disabled={currentPage === 1}
              onClick={() => onPhasePageChange(currentPage - 1)}
            >
              Previous phases
            </Button>
            <span>Page {currentPage} of {pageCount} · {phases.length} phase fact(s)</span>
            <Button
              variant="secondary"
              disabled={currentPage === pageCount}
              onClick={() => onPhasePageChange(currentPage + 1)}
            >
              Next phases
            </Button>
          </div>
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>Readback and zero-variance verification</CardTitle>
          <CardDescription>
            Authenticated readback, report controls, and independent reviewer
            evidence must all be present before migration is verified.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            <Badge
              variant={
                verification?.state === "NATIVE_MIGRATION_VERIFIED"
                  ? "success"
                  : "warning"
              }
            >
              {label(verification?.state ?? "REVIEW_REQUIRED")}
            </Badge>
            <span className="text-sm text-content-muted">
              {verification?.reason
                ? label(verification.reason)
                : verification?.receipt_digest
                  ? `Receipt ${verification.receipt_digest}`
                  : "Verification receipt unavailable"}
            </span>
          </div>
          {verification?.missing_phases?.length ? (
            <Alert variant="warning" title="Missing governed phases">
              {verification.missing_phases.map(label).join(" · ")}
            </Alert>
          ) : null}
          {controls.length ? (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[52rem] text-left text-sm">
                <thead><tr><th>Control</th><th>State</th><th>Source</th><th>Native</th><th>Variance</th><th>Checksum</th></tr></thead>
                <tbody>
                  {controls.map((control) => (
                    <tr className="border-t border-stroke" key={control.control_id}>
                      <td>{label(control.control_id)}</td>
                      <td>{label(control.state)}</td>
                      <td>{control.source_total ?? "Unavailable"} {control.currency ?? ""}</td>
                      <td>{control.native_total ?? "Unavailable"} {control.currency ?? ""}</td>
                      <td>{control.variance ?? "Unavailable"}</td>
                      <td className="max-w-xs break-all text-xs">{control.report_checksum ?? "Unavailable"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <Alert variant="warning">
              Detailed report-control totals are not exposed by this ledger
              response. No zero variance is inferred.
            </Alert>
          )}
          <dl className="grid gap-3 sm:grid-cols-3">
            <Fact name="Family holds" value={String(familyHoldCount)} />
            <Fact
              name="Independent reviewer"
              value={reviewer ? label(reviewer.state) : "Unavailable"}
            />
            <Fact
              name="Reviewer attestation"
              value={reviewer?.attestation_digest ?? "Unavailable"}
            />
          </dl>
        </CardContent>
      </Card>
    </div>
  );
}

function OpeningReview({
  accounts,
}: {
  accounts: QboAccountingEvidenceWorkspace["accounts"];
}) {
  return (
    <div className="space-y-4">
      <Alert
        variant="warning"
        title="Opening Trial Balance review is not yet authoritative"
      >
        The server does not expose a cutoff-scoped opening package with debit,
        credit, equity classification, exceptions, balance status, or approval
        state. Approval remains unavailable.
      </Alert>
      <Card>
        <CardHeader>
          <CardTitle>Source account balances</CardTitle>
          <CardDescription>
            Reference-only QBO balances. These are not an opening Trial Balance
            and are not converted into debits or credits in the browser.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[42rem] text-left text-sm">
              <thead>
                <tr>
                  <th>Account</th>
                  <th>Type</th>
                  <th>Source balance</th>
                  <th>Evidence state</th>
                </tr>
              </thead>
              <tbody>
                {accounts.map((account) => (
                  <tr
                    className="border-t border-stroke"
                    key={account.source_id}
                  >
                    <td>{account.name}</td>
                    <td>
                      {account.account_type}
                      {account.account_subtype
                        ? ` · ${account.account_subtype}`
                        : ""}
                    </td>
                    <td>{money(account.balance)}</td>
                    <td>{label(account.balance.state)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!accounts.length && (
            <p className="py-6 text-content-muted">
              Account evidence is unavailable. No zero balance was inferred.
            </p>
          )}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>Opening equity</CardTitle>
          <CardDescription>
            Retained earnings, owner equity, legitimate opening-balance equity,
            and unexplained difference require canonical classification.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Badge variant="warning">Needs server projection</Badge>
          <p className="mt-2 text-sm">
            No plug or unexplained difference is hidden or calculated locally.
          </p>
        </CardContent>
      </Card>
    </div>
  );
}

function ArReview({
  source,
  netOpenAr,
  currency,
  loading,
}: {
  source: QboAccountingEvidenceWorkspace;
  netOpenAr: string | null;
  currency: string | null;
  loading: boolean;
}) {
  return (
    <div className="space-y-4">
      <Alert variant="warning" title="A/R control reconciliation is incomplete">
        QBO source invoices and net aged A/R are available, but the server does
        not expose the native A/R control balance, Customer subledger total,
        difference, or canonical exception dispositions.
      </Alert>
      <div className="grid gap-3 sm:grid-cols-3">
        <Metric
          name="QBO net open A/R"
          value={
            loading
              ? "Loading…"
              : netOpenAr !== null && currency
                ? new Intl.NumberFormat(undefined, {
                    style: "currency",
                    currency,
                  }).format(Number(netOpenAr))
                : "Unavailable"
          }
        />
        <Metric
          name="Open source invoices"
          value={String(source.ar.open_invoice_count)}
        />
        <Metric
          name="Source evidence count"
          value={String(source.ar.invoice_evidence_count)}
        />
      </div>
      <Card>
        <CardHeader>
          <CardTitle>Customer invoice evidence</CardTitle>
          <CardDescription>
            Source drill-down only; this is not an ACP control-account tie.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[58rem] text-left text-sm">
              <thead>
                <tr>
                  <th>Customer</th>
                  <th>Invoice</th>
                  <th>Date</th>
                  <th>Due</th>
                  <th>Total</th>
                  <th>Open balance</th>
                  <th>Source status</th>
                </tr>
              </thead>
              <tbody>
                {source.invoices.map((row) => (
                  <tr className="border-t border-stroke" key={row.source_id}>
                    <td>{row.customer_label ?? "Unavailable"}</td>
                    <td>{row.document_number ?? "Unavailable"}</td>
                    <td>{row.transaction_date ?? "Unavailable"}</td>
                    <td>{row.due_date ?? "Unavailable"}</td>
                    <td>{money(row.total)}</td>
                    <td>{money(row.open_balance)}</td>
                    <td>{row.source_status ?? "Unavailable"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!source.invoices.length && (
            <p className="py-6 text-content-muted">
              Invoice evidence is unavailable. No receivable was inferred.
            </p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function ApReview({
  source,
}: {
  source: QboAccountingEvidenceWorkspace;
}) {
  return (
    <div className="space-y-4">
      <Alert
        variant="warning"
        title="A/P control reconciliation is unavailable"
      >
        The source projection includes bills, but no canonical A/P control
        balance, Vendor subledger total, difference, or exception result.
      </Alert>
      <Card>
        <CardHeader>
          <CardTitle>Vendor bill evidence</CardTitle>
          <CardDescription>
            Source drill-down only; no missing bill or balance is treated as
            zero.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[58rem] text-left text-sm">
              <thead>
                <tr>
                  <th>Vendor</th>
                  <th>Bill</th>
                  <th>Date</th>
                  <th>Due</th>
                  <th>Total</th>
                  <th>Open balance</th>
                  <th>Source status</th>
                </tr>
              </thead>
              <tbody>
                {source.bills.map((row) => (
                  <tr className="border-t border-stroke" key={row.source_id}>
                    <td>{row.vendor_label ?? "Unavailable"}</td>
                    <td>{row.document_number ?? "Unavailable"}</td>
                    <td>{row.transaction_date ?? "Unavailable"}</td>
                    <td>{row.due_date ?? "Unavailable"}</td>
                    <td>{money(row.total)}</td>
                    <td>{money(row.open_balance)}</td>
                    <td>{row.source_status ?? "Unavailable"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!source.bills.length && (
            <p className="py-6 text-content-muted">
              Bill evidence is unavailable. No payable was inferred.
            </p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function ExceptionReview({
  canReconcile,
  loading,
  failed,
  items,
}: {
  canReconcile: boolean;
  loading: boolean;
  failed: boolean;
  items: QboReviewItem[];
}) {
  if (!canReconcile)
    return (
      <Alert variant="warning">
        Accounting reconciliation permission is required to inspect the
        accountant exception queue.
      </Alert>
    );
  if (loading) return <Spinner label="Loading accountant exceptions" />;
  if (failed)
    return <Alert variant="danger">The exception queue is unavailable.</Alert>;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Accountant review queue</CardTitle>
        <CardDescription>
          Specific source conflicts from the canonical review service. Approval
          and resolution remain in the governed QuickBooks Migration workflow.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {items.map((item) => (
          <article
            className="rounded-lg border border-stroke p-3"
            key={item.id}
          >
            <div className="flex flex-wrap justify-between gap-2">
              <strong>
                {label(item.source_family)} ·{" "}
                {item.reference_number ?? item.provider_record_id}
              </strong>
              <Badge variant="warning">{label(item.state)}</Badge>
            </div>
            <p className="mt-2 text-sm">{item.exact_conflict}</p>
            <p className="mt-1 text-xs text-content-muted">
              Required authority:{" "}
              {item.allowed_actions
                .map((action) => label(action.required_authority))
                .join(", ") || "Unavailable"}{" "}
              · unlocks {item.unlocks} records
            </p>
          </article>
        ))}
        {!items.length && (
          <p>No source reconciliation exceptions are currently reported.</p>
        )}
        <Link
          className="inline-flex font-semibold text-action-primary"
          to="/accounting/quickbooks-migration"
        >
          Open governed exception decisions
        </Link>
      </CardContent>
    </Card>
  );
}

function GatedSection({
  title,
  message,
  destination,
  destinationLabel,
}: {
  title: string;
  message: string;
  destination: string;
  destinationLabel: string;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
      </CardHeader>
      <CardContent>
        <Alert variant="warning">{message}</Alert>
        <Link
          className="mt-4 inline-flex font-semibold text-action-primary"
          to={destination}
        >
          {destinationLabel}
        </Link>
      </CardContent>
    </Card>
  );
}
function Fact({ name, value }: { name: string; value: string }) {
  return (
    <div>
      <dt className="text-content-muted">{name}</dt>
      <dd className="font-medium">{value}</dd>
    </div>
  );
}
function Metric({ name, value }: { name: string; value: string }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{name}</CardTitle>
      </CardHeader>
      <CardContent>
        <p className="text-2xl font-bold tabular-nums">{value}</p>
      </CardContent>
    </Card>
  );
}
