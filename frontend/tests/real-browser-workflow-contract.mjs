const SHA_PATTERN = /^[0-9a-f]{40}$/;

export function requireCandidateSha(value) {
  if (!SHA_PATTERN.test(value ?? "")) {
    throw new Error("OM2B_SERVING_SHA must be an exact lowercase Git SHA");
  }
  return value;
}

export function requireRuntimeServingSha(expected, observed) {
  requireCandidateSha(expected);
  if (!SHA_PATTERN.test(observed ?? "")) {
    throw new Error("the rendered runtime did not expose an exact serving SHA");
  }
  if (observed !== expected) {
    throw new Error(`rendered runtime SHA ${observed} does not match candidate ${expected}`);
  }
  return observed;
}

export function requireExactRenderedPath(requested, rendered) {
  if (rendered !== requested) {
    throw new Error(`rendered path ${rendered} does not match requested path ${requested}`);
  }
  return rendered;
}

export function accountingAcceptanceChecks(receipt) {
  if (!receipt?.receivable_account_id) {
    throw new Error("accounting acceptance receipt lacks receivable_account_id");
  }
  return [
    {
      name: "accounting-command-center",
      path: "/accounting",
      viewport: { width: 1440, height: 1000 },
      expected: ["Accounting command center", "Chart of Accounts", "Journal detail and workflow", "Trial Balance"],
    },
    {
      name: "account-scoped-general-ledger",
      path: `/financial-reports?report=general-ledger&account=${receipt.receivable_account_id}`,
      viewport: { width: 1440, height: 1000 },
      expected: ["Financial reports", "General Ledger", "Account drilldown is active", "Synthetic receivable", "USD 125.25"],
    },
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
