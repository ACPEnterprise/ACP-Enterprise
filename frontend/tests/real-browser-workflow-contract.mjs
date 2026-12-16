const SHA_PATTERN = /^[0-9a-f]{40}$/;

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
  const rows = value.rows.map((row) => {
    if (!row || typeof row !== "object" || Array.isArray(row)) {
      throw new Error("financial report row is invalid");
    }
    const identity = String(row.identity ?? "");
    if (!identity) throw new Error("financial report row identity is missing");
    const fields = Object.fromEntries(
      Object.entries(row.fields ?? {})
        .map(([key, fieldValue]) => [key, String(fieldValue)])
        .sort(([left], [right]) => left.localeCompare(right)),
    );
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
      .map(([key, total]) => [key, String(total)])
      .sort(([left], [right]) => left.localeCompare(right)),
  );
  return { report_name: value.report_name, rows, totals };
}

export function requireRenderedFinancialProjection(expected, observed) {
  const expectedProjection = canonicalFinancialProjection(expected);
  const observedProjection = canonicalFinancialProjection(observed);
  if (JSON.stringify(observedProjection) !== JSON.stringify(expectedProjection)) {
    throw new Error(`rendered ${expectedProjection.report_name} projection does not match its labeled receipt`);
  }
  return observedProjection;
}

export function accountingAcceptanceChecks(receipt) {
  if (!receipt?.receivable_account_id) {
    throw new Error("accounting acceptance receipt lacks receivable_account_id");
  }
  const expectations = receipt.financial_report_expectations;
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
    path: `/financial-reports?report=${queryName}${queryName === "general-ledger" ? `&account=${receipt.receivable_account_id}` : ""}`,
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
