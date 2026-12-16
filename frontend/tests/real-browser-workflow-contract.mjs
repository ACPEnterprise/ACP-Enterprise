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

export function requireRenderedLocation(actual, requestedPath, baseUrl, context) {
  const expected = new URL(requestedPath, baseUrl);
  const expectedLocation = expected.pathname + expected.search;
  if (actual !== expectedLocation) {
    throw new Error(`${context}: expected ${expectedLocation}, received ${actual}`);
  }
  return actual;
}
