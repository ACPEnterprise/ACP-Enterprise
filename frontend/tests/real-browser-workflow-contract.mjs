export function requireServingSha(value) {
  if (!/^[0-9a-f]{40}$/.test(value ?? "")) {
    throw new Error("OM2B_SERVING_SHA must be an exact lowercase Git SHA");
  }
  return value;
}

export function requireFixtureScope(receipt) {
  if (
    typeof receipt?.company_id !== "string"
    || receipt.company_id.length === 0
    || typeof receipt?.branch_id !== "string"
    || receipt.branch_id.length === 0
  ) {
    throw new Error("fixture receipt must identify a Company and Branch");
  }
  return { companyId: receipt.company_id, branchId: receipt.branch_id };
}

export function requireAuthorizedRuntimeHealth(health, servingSha, receiptIdentity) {
  if (
    health?.status !== "healthy"
    || health?.version !== servingSha
    || typeof health?.environment !== "string"
    || health.environment.trim().length === 0
    || health.environment !== health.environment.trim()
    || health.environment.toLowerCase() === "production"
  ) {
    throw new Error("runtime health does not match the authorized non-production serving SHA");
  }
  if (
    receiptIdentity?.status !== health.status
    || receiptIdentity?.version !== health.version
    || receiptIdentity?.environment !== health.environment
  ) {
    throw new Error("runtime health does not match the API fixture receipt");
  }
  return health;
}

export function requireAccountingAuthorization(credentials, receipt, health, servingSha) {
  if (
    credentials?.environment !== "isolated_synthetic"
    || credentials?.allow_financial_fixture_mutation !== true
    || typeof credentials?.company_id !== "string"
    || credentials.company_id.length === 0
    || typeof credentials?.branch_id !== "string"
    || credentials.branch_id.length === 0
    || typeof receipt?.company_id !== "string"
    || receipt.company_id.length === 0
    || typeof receipt?.branch_id !== "string"
    || receipt.branch_id.length === 0
    || credentials?.expected_serving_sha !== servingSha
    || credentials?.expected_runtime_environment !== health.environment
    || credentials?.company_id !== receipt?.company_id
    || credentials?.branch_id !== receipt?.branch_id
    || receipt?.serving_sha !== servingSha
  ) {
    throw new Error("accounting authorization, fixture receipt, and runtime scope do not match");
  }
  return true;
}

export function requireFinancialReportEvidence(receipt) {
  const reports = receipt?.financial_reports;
  const currency = reports?.currency;
  const ledgerIdentity = {
    accountCode: reports?.general_ledger?.account_code,
    accountName: reports?.general_ledger?.account_name,
    sourceType: reports?.general_ledger?.source_type,
    sourceIdentity: reports?.general_ledger?.source_identity,
  };
  const values = {
    trialDebits: reports?.trial_balance?.total_debits,
    trialCredits: reports?.trial_balance?.total_credits,
    totalAssets: reports?.balance_sheet?.total_assets,
    totalLiabilitiesEquity: reports?.balance_sheet?.liabilities_equity_and_current_earnings,
    totalRevenue: reports?.income_statement?.total_revenue,
    totalExpenses: reports?.income_statement?.total_expenses,
    netIncome: reports?.income_statement?.net_income,
    ledgerFixtureDebit: reports?.general_ledger?.fixture_debit,
    ledgerFixtureCredit: reports?.general_ledger?.fixture_credit,
  };
  if (
    !/^[A-Z]{3}$/.test(currency ?? "")
    || Object.values(values).some((value) => !/^-?\d+\.\d{2}$/.test(value ?? ""))
    || Object.values(ledgerIdentity).some((value) => typeof value !== "string" || value.length === 0)
  ) {
    throw new Error("accounting fixture receipt lacks exact rendered financial-report evidence");
  }
  const money = (value) => {
    const sign = value.startsWith("-") ? "-" : "";
    const unsigned = sign ? value.slice(1) : value;
    const [whole, fraction] = unsigned.split(".");
    return `${currency} ${sign}${whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",")}.${fraction}`;
  };
  return {
    ...values,
    ...ledgerIdentity,
    currency,
    rendered: Object.fromEntries(Object.entries(values).map(([key, value]) => [key, money(value)])),
  };
}

export function requireRenderedEvidence(actual, expected, context) {
  for (const item of expected) {
    const observed = actual.find((candidate) => candidate.label === item.label);
    if (!observed || observed.count !== 1 || observed.visible !== true || observed.text !== item.text) {
      throw new Error(`${context} evidence mismatch for ${item.label}`);
    }
  }
  return true;
}

export function requireRenderedLocation(actual, requestedPath, baseUrl, context) {
  const expected = new URL(requestedPath, baseUrl);
  const expectedLocation = expected.pathname + expected.search;
  if (actual !== expectedLocation) {
    throw new Error(`${context}: expected ${expectedLocation}, received ${actual}`);
  }
  return actual;
}
