import { createHash } from "node:crypto";

const SHA_PATTERN = /^[0-9a-f]{40}$/;
const DIGEST_PATTERN = /^[0-9a-f]{64}$/;
const CANONICAL_MONEY = /^-?(?:0|[1-9]\d{0,15})\.\d{2}$/;
const FINANCIAL_SHAPES = {
  trial_balance: {
    fields: ["beginning_balance", "credits", "debits", "ending_balance"],
    sections: [""],
    totals: ["total_beginning_balance", "total_credits", "total_debits", "total_ending_balance"],
  },
  balance_sheet: {
    fields: ["amount"],
    sections: ["assets", "equity", "liabilities"],
    totals: ["current_earnings", "liabilities_equity_and_current_earnings", "total_assets", "total_equity", "total_liabilities"],
  },
  income_statement: {
    fields: ["amount"],
    sections: ["expenses", "revenue"],
    totals: ["net_income", "total_expenses", "total_revenue"],
  },
  general_ledger: {
    fields: ["credit", "debit", "running_balance"],
    sections: [""],
    totals: ["ending_balance", "total_credits", "total_debits"],
  },
};

export function requireCandidateSha(value) {
  if (!SHA_PATTERN.test(value ?? "")) {
    throw new Error("OM2B_SERVING_SHA must be an exact lowercase Git SHA");
  }
  return value;
}

export function requireRuntimeServingIdentity(expected, observed) {
  requireCandidateSha(expected);
  if (!observed || typeof observed !== "object" || Array.isArray(observed)) {
    throw new Error("the rendered runtime did not expose its serving identity");
  }
  if (!SHA_PATTERN.test(observed.markerSha ?? "")) {
    throw new Error("the rendered runtime did not expose an exact serving SHA");
  }
  if (observed.markerSha !== expected) {
    throw new Error(`rendered runtime SHA ${observed.markerSha} does not match candidate ${expected}`);
  }
  if (observed.markerEnvironment !== "preview") {
    throw new Error("rendered runtime is not the authorized preview environment");
  }
  if (observed.healthStatus !== "alive") {
    throw new Error("runtime health preflight is not alive");
  }
  if (observed.healthSha !== observed.markerSha) {
    throw new Error("runtime marker does not match the health preflight SHA");
  }
  if (observed.healthEnvironment !== observed.markerEnvironment) {
    throw new Error("runtime marker does not match the health preflight environment");
  }
  return {
    environment: observed.markerEnvironment,
    servingSha: observed.markerSha,
  };
}

export function readCredentialsAfterRuntimeIdentity(runtimeIdentity, credentialPath, io) {
  if (!runtimeIdentity || runtimeIdentity.environment !== "preview" || !SHA_PATTERN.test(runtimeIdentity.servingSha ?? "")) {
    throw new Error("credentials cannot be read before exact preview runtime identity is established");
  }
  const mode = io.stat(credentialPath).mode;
  if ((mode & 0o077) !== 0) {
    throw new Error("credential file must not be accessible by group or other users (mode 0600 required)");
  }
  return JSON.parse(io.read(credentialPath, "utf8"));
}

export function requireExactRenderedPath(requested, rendered) {
  if (rendered !== requested) {
    throw new Error(`rendered path ${rendered} does not match requested path ${requested}`);
  }
  return rendered;
}

function canonicalFinancialProjection(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error("financial report projection is unavailable");
  }
  if (typeof value.report_name !== "string" || !Array.isArray(value.rows)) {
    throw new Error("financial report projection is incomplete");
  }
  const shape = FINANCIAL_SHAPES[value.report_name];
  if (!shape) throw new Error("financial report type is unsupported");
  if (typeof value.currency !== "string" || !/^[A-Z]{3}$/.test(value.currency)) {
    throw new Error("financial report currency is invalid");
  }
  if (value.rows.length === 0) throw new Error("financial report projection is empty");
  const rows = value.rows.map((row) => {
    if (!row || typeof row !== "object" || Array.isArray(row)) {
      throw new Error("financial report row is invalid");
    }
    const identity = String(row.identity ?? "");
    if (!identity) throw new Error("financial report row identity is missing");
    const fields = Object.fromEntries(
      Object.entries(row.fields ?? {})
        .map(([key, fieldValue]) => [key, requireCanonicalFinancialDecimal(fieldValue)])
        .sort(([left], [right]) => left.localeCompare(right)),
    );
    if (!shape.sections.includes(String(row.section ?? ""))) {
      throw new Error("financial report row section is invalid");
    }
    if (JSON.stringify(Object.keys(fields)) !== JSON.stringify(shape.fields)) {
      throw new Error("financial report row field labels are incomplete");
    }
    return {
      identity,
      section: String(row.section ?? ""),
      account_code: String(row.account_code ?? ""),
      account_name: String(row.account_name ?? ""),
      fields,
    };
  }).sort((left, right) => `${left.section}:${left.identity}`.localeCompare(`${right.section}:${right.identity}`));
  const rowKeys = rows.map((row) => `${row.section}:${row.identity}`);
  if (new Set(rowKeys).size !== rowKeys.length) {
    throw new Error("financial report projection contains duplicate labeled rows");
  }
  const totals = Object.fromEntries(
    Object.entries(value.totals ?? {})
      .map(([key, total]) => [key, requireCanonicalFinancialDecimal(total)])
      .sort(([left], [right]) => left.localeCompare(right)),
  );
  if (JSON.stringify(Object.keys(totals)) !== JSON.stringify(shape.totals)) {
    throw new Error("financial report total labels are incomplete");
  }
  return { report_name: value.report_name, currency: value.currency, rows, totals };
}

export function requireCanonicalFinancialDecimal(value) {
  if (typeof value !== "string" || !CANONICAL_MONEY.test(value) || value === "-0.00") {
    throw new Error("financial value is not canonical Numeric(18,2)");
  }
  return value;
}

export function formatExactFinancialAmount(raw, currency) {
  requireCanonicalFinancialDecimal(raw);
  if (typeof currency !== "string" || !/^[A-Z]{3}$/.test(currency)) {
    throw new Error("financial report currency is invalid");
  }
  const negative = raw.startsWith("-");
  const unsigned = negative ? raw.slice(1) : raw;
  const [integer, fraction] = unsigned.split(".");
  const grouped = BigInt(integer).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  let formatter;
  try {
    formatter = new Intl.NumberFormat("en-US", { style: "currency", currency });
  } catch {
    throw new Error("financial report currency is invalid");
  }
  const options = formatter.resolvedOptions();
  if (options.minimumFractionDigits !== 2 || options.maximumFractionDigits !== 2) {
    throw new Error("financial report currency is unsupported by fixed-cent reporting");
  }
  const parts = formatter.formatToParts(negative ? -0 : 0);
  const integerIndex = parts.findIndex((part) => part.type === "integer");
  const decimalIndex = parts.findIndex((part) => part.type === "decimal");
  const fractionIndex = parts.findIndex((part) => part.type === "fraction");
  if (
    integerIndex < 0 || decimalIndex !== integerIndex + 1 || fractionIndex !== decimalIndex + 1 ||
    parts[fractionIndex]?.value.length !== 2 || parts.filter((part) => part.type === "currency").length !== 1
  ) {
    throw new Error("financial report currency affix contract is invalid");
  }
  const prefix = parts.slice(0, integerIndex).map((part) => part.value).join("");
  const suffix = parts.slice(fractionIndex + 1).map((part) => part.value).join("");
  return `${prefix}${grouped}.${fraction}${suffix}`;
}

export function requireFinancialVisibility(ancestors, rectangle) {
  if (!Array.isArray(ancestors) || ancestors.length === 0) {
    throw new Error("financial visibility evidence is unavailable");
  }
  for (const style of ancestors) {
    if (style.display === "none" || style.visibility === "hidden" || style.visibility === "collapse" || Number(style.opacity) === 0) {
      throw new Error("financial value is not visibly rendered");
    }
  }
  if (!rectangle || rectangle.width <= 0 || rectangle.height <= 0) {
    throw new Error("financial value is not visibly rendered");
  }
  return true;
}

export function requireContributingTextVisibility(nodes) {
  if (!Array.isArray(nodes) || nodes.some((node) => typeof node.text !== "string" || (node.text.trim() && node.visible !== true))) {
    throw new Error("financial semantic text contains a hidden contributor");
  }
  return true;
}

export function requireSingleVisibleFinancialRoot(roots) {
  if (!Array.isArray(roots)) {
    throw new Error("financial report roots are unavailable");
  }
  const visibleRoots = roots.filter((root) => root?.visible === true);
  if (visibleRoots.length !== 1) {
    throw new Error("active route must render exactly one visible financial report root");
  }
  return visibleRoots[0];
}

export function requireVisibleFinancialValue({ raw, text, visible }, currency) {
  if (visible !== true) throw new Error("financial value is not visibly rendered");
  const expected = formatExactFinancialAmount(raw, currency);
  if (text !== expected) throw new Error("visible financial value does not match its raw amount and currency");
  return String(raw);
}

export function requireRenderedFinancialProjection(expected, observed) {
  const expectedProjection = canonicalFinancialProjection(expected);
  const observedProjection = canonicalFinancialProjection(observed);
  if (JSON.stringify(observedProjection) !== JSON.stringify(expectedProjection)) {
    throw new Error(`rendered ${expectedProjection.report_name} projection does not match its labeled receipt`);
  }
  return observedProjection;
}

function canonicalJson(value) {
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(",")}]`;
  if (value && typeof value === "object") {
    return `{${Object.keys(value).sort().map((key) => `${JSON.stringify(key)}:${canonicalJson(value[key])}`).join(",")}}`;
  }
  return JSON.stringify(value);
}

function canonicalDigest(value) {
  return createHash("sha256").update(canonicalJson(value), "utf8").digest("hex");
}

export function financialExpectationsDigest(scope, expectations) {
  return canonicalDigest({ scope, expectations });
}

export function requireSealedFinancialExpectations(receipt, runtime) {
  const expectations = receipt?.financial_report_expectations;
  const seal = receipt?.financial_report_expectations_seal;
  if (!expectations || !seal || typeof seal !== "object" || Array.isArray(seal)) {
    throw new Error("accounting acceptance receipt lacks sealed financial expectations");
  }
  const expectedReports = ["balance_sheet", "general_ledger", "income_statement", "trial_balance"];
  if (JSON.stringify(Object.keys(expectations).sort()) !== JSON.stringify(expectedReports)) {
    throw new Error("sealed financial expectation report set is incomplete");
  }
  const exactSealKeys = [
    "as_of", "branch_id", "candidate_sha", "canonicalization", "company_id", "contract",
    "environment", "expectations_digest", "ledger_cutoffs", "manifest_checksums", "receivable_account_id", "serving_sha", "start_date",
  ];
  if (JSON.stringify(Object.keys(seal).sort()) !== JSON.stringify(exactSealKeys.sort())) {
    throw new Error("financial expectation seal shape is invalid");
  }
  if (seal.contract !== "twelvehats.accounting-financial-expectations-seal/v1" || seal.canonicalization !== "json-sort-keys-compact-utf8-sha256") {
    throw new Error("financial expectation seal contract is invalid");
  }
  for (const field of ["candidate_sha", "serving_sha"]) {
    if (!SHA_PATTERN.test(seal[field] ?? "") || seal[field] !== receipt[field] || seal[field] !== runtime[field]) {
      throw new Error(`financial expectation seal ${field} is not bound to the runtime receipt`);
    }
  }
  if (seal.environment !== "preview" || receipt.environment !== "preview" || runtime.environment !== "preview") {
    throw new Error("financial expectation seal environment is unauthorized");
  }
  for (const field of ["company_id", "branch_id"]) {
    if (typeof seal[field] !== "string" || !seal[field] || seal[field] !== receipt[field] || seal[field] !== runtime[field]) {
      throw new Error(`financial expectation seal ${field} is not bound to the acceptance scope`);
    }
  }
  if (typeof seal.receivable_account_id !== "string" || !seal.receivable_account_id || seal.receivable_account_id !== receipt.receivable_account_id) {
    throw new Error("financial expectation seal receivable account is not bound to the receipt");
  }
  if (!/^\d{4}-\d{2}-\d{2}$/.test(seal.as_of ?? "") || !/^\d{4}-\d{2}-\d{2}$/.test(seal.start_date ?? "") || seal.start_date > seal.as_of) {
    throw new Error("financial expectation seal period is invalid");
  }
  const scope = {
    candidate_sha: seal.candidate_sha,
    serving_sha: seal.serving_sha,
    environment: seal.environment,
    company_id: seal.company_id,
    branch_id: seal.branch_id,
    receivable_account_id: seal.receivable_account_id,
    as_of: seal.as_of,
    start_date: seal.start_date,
    manifest_checksums: seal.manifest_checksums,
    ledger_cutoffs: seal.ledger_cutoffs,
  };
  for (const [label, values] of [
    ["manifest checksums", seal.manifest_checksums],
    ["ledger cutoffs", seal.ledger_cutoffs],
    ["receipt statement checksums", receipt.statement_checksums],
  ]) {
    if (!values || typeof values !== "object" || Array.isArray(values) || JSON.stringify(Object.keys(values).sort()) !== JSON.stringify(expectedReports)) {
      throw new Error(`financial expectation ${label} are incomplete`);
    }
  }
  for (const reportName of expectedReports) {
    const expectation = expectations[reportName];
    canonicalFinancialProjection(expectation);
    const manifest = expectation.source_manifest;
    if (!manifest || typeof manifest !== "object" || Array.isArray(manifest)) {
      throw new Error("financial expectation source manifest is unavailable");
    }
    if (!DIGEST_PATTERN.test(manifest.checksum ?? "") || seal.manifest_checksums?.[reportName] !== manifest.checksum || receipt.statement_checksums?.[reportName] !== manifest.checksum) {
      throw new Error("financial expectation checksum binding is invalid");
    }
    if (seal.ledger_cutoffs?.[reportName] !== manifest.ledger_cutoff || !DIGEST_PATTERN.test(manifest.ledger_cutoff ?? "")) {
      throw new Error("financial expectation cutoff binding is invalid");
    }
    const expectedStart = reportName === "income_statement" || reportName === "general_ledger" ? seal.start_date : null;
    if (manifest.as_of_date !== seal.as_of || manifest.start_date !== expectedStart || manifest.currency !== expectation.currency) {
      throw new Error("financial expectation manifest period or currency is invalid");
    }
    if (manifest.company_id !== seal.company_id || manifest.branch_id !== seal.branch_id || manifest.scope?.company_id !== seal.company_id || manifest.scope?.branch_id !== seal.branch_id) {
      throw new Error("financial expectation manifest tenant scope is invalid");
    }
    const expectedAccountId = reportName === "general_ledger" ? seal.receivable_account_id : null;
    if (manifest.account_id !== expectedAccountId) {
      throw new Error("financial expectation manifest account scope is invalid");
    }
    if (typeof manifest.scope.scope_label !== "string" || !manifest.scope.scope_label || manifest.scope.includes_company_unassigned !== false) {
      throw new Error("financial expectation manifest branch scope is invalid");
    }
    if (typeof manifest.accounting_basis !== "string" || !manifest.accounting_basis) {
      throw new Error("financial expectation accounting basis is invalid");
    }
  }
  if (!DIGEST_PATTERN.test(seal.expectations_digest ?? "") || seal.expectations_digest !== financialExpectationsDigest(scope, expectations)) {
    throw new Error("financial expectation canonical seal is invalid");
  }
  return expectations;
}

export function accountingAcceptanceChecks(receipt, runtime) {
  if (!receipt?.receivable_account_id) {
    throw new Error("accounting acceptance receipt lacks receivable_account_id");
  }
  const expectations = requireSealedFinancialExpectations(receipt, runtime);
  const seal = receipt.financial_report_expectations_seal;
  for (const report of ["trial_balance", "balance_sheet", "income_statement", "general_ledger"]) {
    if (!expectations?.[report]) {
      throw new Error(`accounting acceptance receipt lacks ${report} labeled expectations`);
    }
  }
  const financialChecks = [
    ["trial-balance", "trial_balance", "Trial Balance"],
    ["balance-sheet", "balance_sheet", "Balance Sheet"],
    ["income-statement", "income_statement", "Profit & Loss"],
    ["general-ledger", "general_ledger", "General Ledger"],
  ].map(([queryName, reportName, title]) => ({
    name: `financial-${queryName}`,
    path: `/financial-reports?report=${queryName}&branch=${encodeURIComponent(seal.branch_id)}${queryName === "general-ledger" ? `&account=${receipt.receivable_account_id}` : ""}`,
    viewport: { width: 1440, height: 1000 },
    expected: ["Financial reports", title],
    financialExpectation: expectations[reportName],
  }));
  return [
    {
      name: "accounting-command-center",
      path: "/accounting",
      viewport: { width: 1440, height: 1000 },
      expected: ["Accounting command center", "Chart of Accounts", "Journal detail and workflow", "Trial Balance"],
    },
    ...financialChecks,
    {
      name: "accounts-payable",
      path: "/accounts-payable",
      viewport: { width: 1440, height: 1000 },
      expected: ["Accounts Payable", "vendor liabilities", "AP is fail-closed"],
    },
    {
      name: "banking",
      path: "/accounting/banking",
      viewport: { width: 1440, height: 1000 },
      expected: ["Banking"],
    },
    {
      name: "inventory",
      path: "/inventory",
      viewport: { width: 1440, height: 1000 },
      expected: ["Inventory control"],
    },
  ];
}
