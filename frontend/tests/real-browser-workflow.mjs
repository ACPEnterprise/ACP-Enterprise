import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { assertBrowserRunning, attachDiagnostics, chromiumLaunchArgs, chromiumSpawnOptions, removeDisposableProfile, reserveDebugPort, resolveBrowserExecutable, terminateDisposableProcess } from "./browser-launch.mjs";

const [baseUrl, credentialPath, receiptPath, outputPath, phase = "initial"] = process.argv.slice(2);
if (!baseUrl || !credentialPath || !receiptPath || !outputPath) {
  throw new Error("usage: node real-browser-workflow.mjs BASE_URL CREDENTIALS RECEIPT OUTPUT [PHASE]");
}

if ((statSync(credentialPath).mode & 0o077) !== 0) {
  throw new Error("credential file must not be accessible by group or other users (mode 0600 required)");
}

const credentials = JSON.parse(readFileSync(credentialPath, "utf8"));
const receipt = JSON.parse(readFileSync(receiptPath, "utf8"));
const artifactDirectory = `${outputPath}.artifacts`;
mkdirSync(artifactDirectory, { recursive: true, mode: 0o700 });
const profile = mkdtempSync(join(tmpdir(), "om2b-chrome-"));
const debuggingPort = await reserveDebugPort();
const browserExecutable = resolveBrowserExecutable();
const servingSha = process.env.OM2B_SERVING_SHA;
if (!/^[0-9a-f]{40}$/.test(servingSha ?? "")) {
  throw new Error("OM2B_SERVING_SHA must be an exact lowercase Git SHA");
}
const healthResponse = await fetch(new URL("/backend-health", baseUrl), { redirect: "error" });
if (!healthResponse.ok) {
  throw new Error(`runtime health request failed with HTTP ${healthResponse.status}`);
}
const runtimeHealth = await healthResponse.json();
if (
  runtimeHealth?.status !== "healthy"
  || runtimeHealth?.version !== servingSha
  || typeof runtimeHealth?.environment !== "string"
  || runtimeHealth.environment.length === 0
  || runtimeHealth?.environment === "production"
) {
  throw new Error("runtime health does not match the authorized non-production serving SHA");
}
const chrome = spawn(browserExecutable, chromiumLaunchArgs({ debuggingPort, profile }), chromiumSpawnOptions());
const browserDiagnostics = attachDiagnostics(chrome);

const delay = (milliseconds) => new Promise((resolve) => setTimeout(resolve, milliseconds));
async function eventually(callback, timeout = 20_000) {
  const deadline = Date.now() + timeout;
  let lastError;
  while (Date.now() < deadline) {
    try {
      return await callback();
    } catch (error) {
      lastError = error;
      await delay(200);
    }
  }
  throw lastError ?? new Error("browser condition timed out");
}

let socket;
let sequence = 0;
const pending = new Map();
function command(method, params = {}) {
  const id = ++sequence;
  socket.send(JSON.stringify({ id, method, params }));
  return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
}

async function evaluate(expression) {
  const response = await command("Runtime.evaluate", {
    expression,
    awaitPromise: true,
    returnByValue: true,
  });
  if (response.exceptionDetails) throw new Error(response.exceptionDetails.text);
  return response.result?.value;
}

async function navigate(path) {
  await command("Page.navigate", { url: new URL(path, baseUrl).toString() });
  await eventually(async () => {
    const state = await evaluate("document.readyState");
    if (state !== "complete") throw new Error(`page is ${state}`);
    return state;
  });
}

async function screenshot(name) {
  const capture = await command("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
  const bytes = Buffer.from(capture.data, "base64");
  const path = join(artifactDirectory, `${name}.png`);
  writeFileSync(path, bytes, { mode: 0o600 });
  return { name, sha256: createHash("sha256").update(bytes).digest("hex"), bytes: bytes.length };
}

try {
  const target = await eventually(async () => {
    assertBrowserRunning(chrome, browserDiagnostics);
    const response = await fetch(`http://127.0.0.1:${debuggingPort}/json/list`);
    const targets = await response.json();
    const page = targets.find((item) => item.type === "page");
    if (!page?.webSocketDebuggerUrl) throw new Error("Chrome page target unavailable");
    return page;
  });
  socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener("open", resolve, { once: true });
    socket.addEventListener("error", reject, { once: true });
  });
  socket.addEventListener("message", (event) => {
    const message = JSON.parse(event.data);
    if (!message.id || !pending.has(message.id)) return;
    const waiter = pending.get(message.id);
    pending.delete(message.id);
    if (message.error) waiter.reject(new Error(message.error.message));
    else waiter.resolve(message.result);
  });
  await command("Page.enable");
  await command("Runtime.enable");
  const setViewport = (viewport) => command("Emulation.setDeviceMetricsOverride", {
    width: viewport.width,
    height: viewport.height,
    deviceScaleFactor: 1,
    mobile: viewport.mobile ?? false,
  });
  await setViewport({ width: 1440, height: 1000 });

  await navigate("/login");
  await eventually(async () => {
    const ready = await evaluate("Boolean(document.querySelector('#login-email') && document.querySelector('#login-password'))");
    if (!ready) throw new Error("login form unavailable");
  });
  await evaluate(`(() => {
    const set = (selector, value) => {
      const element = document.querySelector(selector);
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
      setter.call(element, value);
      element.dispatchEvent(new Event('input', { bubbles: true }));
    };
    set('#login-email', ${JSON.stringify(credentials.email)});
    set('#login-password', ${JSON.stringify(credentials.password)});
    document.querySelector('form').requestSubmit();
  })()`);
  await eventually(async () => {
    const location = await evaluate("location.pathname");
    if (location === "/login") throw new Error("login has not completed");
  });
  const authenticatedCompanyId = await evaluate("sessionStorage.getItem('acp.auth.active-company')");
  if (receipt.company_id && authenticatedCompanyId !== receipt.company_id) {
    throw new Error("authenticated company scope conflicts with the qualification receipt");
  }

  const revenue = receipt.revenue_cycle;
  const checks = process.env.ACCOUNTING_ACCEPTANCE === "true"
    ? [
      {
        name: "accounting-command-center",
        path: "/accounting",
        viewport: { width: 1440, height: 1000 },
        expected: ["Accounting command center", "Chart of Accounts", "Journal detail and workflow", "Trial Balance", "inventory valuation", receipt.inventory.accounting_operation_reference, "Reverse synthetic accepted service for correction qualification"],
      },
      {
        name: "account-scoped-general-ledger",
        path: `/financial-reports?report=general-ledger&account=${receipt.receivable_account_id}`,
        viewport: { width: 1440, height: 1000 },
        expected: ["Financial reports", "General Ledger", "Account drilldown is active", "Synthetic receivable", "USD 125.25"],
      },
      {
        name: "trial-balance",
        path: "/financial-reports?report=trial-balance",
        viewport: { width: 1440, height: 1000 },
        expected: ["Financial reports", "Trial Balance", "Integrity: passed", "Reconciliation: reconciled", "Debits", "Credits"],
      },
      {
        name: "balance-sheet",
        path: "/financial-reports?report=balance-sheet",
        viewport: { width: 1440, height: 1000 },
        expected: ["Financial reports", "Balance Sheet", "Assets", "Liabilities", "Total assets", "Liabilities, equity, and current earnings"],
      },
      {
        name: "profit-and-loss",
        path: "/financial-reports?report=income-statement",
        viewport: { width: 1440, height: 1000 },
        expected: ["Financial reports", "Profit & Loss", "Revenue", "Expenses", "Net income", "Integrity: passed"],
      },
      {
        name: "accounts-payable",
        path: "/accounts-payable",
        viewport: { width: 1440, height: 1000 },
        expected: ["Accounts Payable", "Bill review queue", "Enter vendor bill", "Apply vendor credit", "Record settlement evidence", "AP is fail-closed", receipt.accounts_payable.bill_number],
      },
      {
        name: "banking",
        path: "/accounting/banking",
        viewport: { width: 1440, height: 1000 },
        expected: ["Banking", "Import statements", "Reconciliation", receipt.banking.account_name],
      },
      {
        name: "inventory",
        path: "/inventory",
        viewport: { width: 1440, height: 1000 },
        expected: ["Inventory control", "Material cost and valuation readiness", receipt.inventory.item_name, `${receipt.inventory.inventory_value} ${receipt.inventory.currency}`],
      },
    ]
    : process.env.PAYROLL_ACCEPTANCE === "true"
    ? [{
      name: "payroll-administration",
      path: "/payroll",
      viewport: { width: 1440, height: 1000 },
      expected: [
        "Payroll Administration",
        "Historical Payroll",
        "Open Payroll policy setup",
        "Open pay-period setup",
        "Open Employee readiness",
        "Open Time & Attendance",
        "Record reviewed manual payroll",
      ],
    }]
    : process.env.QBO_HISTORICAL_ACCEPTANCE === "true"
    ? [{
      name: "qbo-historical-accounting",
      path: "/financial-reports",
      viewport: { width: 1440, height: 1000 },
      expected: [
        "Complete QuickBooks historical archive",
        "20,702",
        "97,093",
        "46,405",
        "Unresolved financial exceptions",
      ],
    }]
    : process.env.REVENUE_CYCLE_ACCEPTANCE === "true"
      ? [
        {
          name: "estimate-desktop",
          path: `/estimates?id=${revenue.estimate_id}`,
          viewport: { width: 1440, height: 1000 },
          expected: [revenue.estimate_number, "Synthetic leak diagnostic — revised", "approved", "Immutable revision 2", "Total"],
        },
        {
          name: "invoice-tablet",
          path: `/invoices/${revenue.invoice_id}`,
          viewport: { width: 820, height: 1180 },
          expected: [revenue.invoice_number, "Office payment history", "Cash", "Check", "settlement not confirmed"],
        },
        {
          name: "direct-invoice-desktop",
          path: `/invoices/${revenue.direct_invoice_id}`,
          viewport: { width: 1440, height: 1000 },
          expected: [
            revenue.direct_invoice_number,
            "Customer-facing Invoice document",
            "Accounting posting preview",
            "No journal has been posted.",
          ],
        },
        {
          name: "revenue-cycle-mobile",
          path: "/revenue-cycle",
          viewport: { width: 390, height: 844, mobile: true },
          expected: ["Revenue cycle", "Open Invoices", "Payment receipts"],
        },
      ]
    : [
      { name: "customer", path: `/customers/${receipt.customer_id}`, viewport: { width: 1440, height: 1000 }, expected: ["Integration Acceptance", "History completeness", "Service locations"] },
      { name: "job", path: `/jobs/${receipt.job_id}`, viewport: { width: 1440, height: 1000 }, expected: ["Integration acceptance service request", "Customer", "Service Location", "Appointments"] },
      { name: "scheduling", path: "/scheduling", viewport: { width: 1440, height: 1000 }, expected: ["Service Board", "Schedule", "Dispatch"] },
      { name: "dispatch", path: "/dispatch", viewport: { width: 1440, height: 1000 }, expected: ["Service Board", "Schedule", "Dispatch"] },
      { name: "employees", path: "/employees", viewport: { width: 1440, height: 1000 }, expected: ["Employees"] },
      { name: "price-book", path: "/price-book", viewport: { width: 1440, height: 1000 }, expected: ["Price Book"] },
      { name: "estimates", path: "/estimates", viewport: { width: 1440, height: 1000 }, expected: ["Estimates"] },
      { name: "invoices", path: "/invoices", viewport: { width: 1440, height: 1000 }, expected: ["Invoices"] },
    ];
  const results = [];
  const artifacts = [];
  const payrollEntryPoints = [];
  const payrollCycleObservations = [];
  for (const check of checks) {
    await setViewport(check.viewport);
    await navigate(check.path);
    const expectedLocation = new URL(check.path, baseUrl);
    let renderedLocation = await evaluate("location.pathname + location.search");
    if (renderedLocation !== expectedLocation.pathname + expectedLocation.search) {
      throw new Error(`${check.name} rendered unexpected scope: expected ${expectedLocation.pathname + expectedLocation.search}, received ${renderedLocation}`);
    }
    if (check.name === "payroll-administration") {
      await eventually(async () => {
        const body = await evaluate("document.body.innerText");
        if (!body.includes("Payroll Administration")) {
          throw new Error("authenticated Payroll Administration route has not rendered");
        }
        return body;
      });
      const entries = [
        { label: "Open Payroll policy setup", path: "/payroll", target: "payroll-policy-setup" },
        { label: "Open pay-period setup", path: "/payroll", target: "pay-periods" },
        { label: "Open Employee readiness", path: "/payroll", target: "payroll-period-review" },
        { label: "Open Time & Attendance", path: "/payroll", target: "timecard-operations", expectedPath: "/employees" },
        { label: "Record reviewed manual payroll", path: "/payroll", target: "manual-bridge-payroll" },
      ];
      for (const entry of entries) {
        await navigate(entry.path);
        const activation = await eventually(async () => {
          const result = await evaluate(`(() => {
            const label = ${JSON.stringify(entry.label)};
            const link = [...document.querySelectorAll('a')].find((candidate) => candidate.textContent?.trim() === label);
            if (!link) return { ok: false, reason: 'rendered entry point is unavailable', label };
            link.click();
            return { ok: true, href: link.getAttribute('href') };
          })()`);
          if (!result?.ok) throw new Error(`${entry.label}: ${result?.reason ?? "link unavailable"}`);
          return result;
        });
        const destination = await eventually(async () => {
          const result = await evaluate(`(() => {
            const targetId = ${JSON.stringify(entry.target)};
            const target = document.getElementById(targetId);
            const visible = (element) => {
              const style = getComputedStyle(element);
              const rect = element.getBoundingClientRect();
              return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            };
            if (!target) return { ok: false, reason: 'destination is not mounted', target: targetId };
            if (!visible(target)) return { ok: false, reason: 'destination is not visible', target: targetId };
            const destinationText = target.innerText?.trim() ?? '';
            if (!destinationText) return { ok: false, reason: 'destination has no rendered content', target: targetId };
            const controls = [...target.querySelectorAll('button, input, select, textarea, a[href]')]
              .filter(visible)
              .map((control) => ({
                label: control.textContent?.trim() || control.getAttribute('aria-label') || control.getAttribute('name') || control.tagName.toLowerCase(),
                disabled: Boolean(control.disabled) || control.getAttribute('aria-disabled') === 'true',
              }));
            const usableControls = controls.filter((control) => !control.disabled);
            // Employee readiness is a truthful empty-state when no pay period
            // exists yet. The destination must render its explanation, but it
            // cannot expose controls until a period is configured. Other
            // entrypoints must expose at least one usable control.
            if (!usableControls.length && targetId !== 'payroll-period-review') {
              return {
                ok: false,
                reason: 'destination has no usable controls',
                target: targetId,
                controls,
                url: location.href,
                target_text: destinationText.slice(0, 500),
                target_html: target.outerHTML.slice(0, 4000),
              };
            }
            const expectedPath = ${JSON.stringify(entry.expectedPath ?? entry.path)};
            if (location.pathname !== expectedPath || location.hash !== '#' + targetId) {
              return { ok: false, reason: 'activation did not reach destination', expectedPath, expectedHash: '#' + targetId, actualPath: location.pathname, actualHash: location.hash };
            }
            return { ok: true, target: targetId, path: location.pathname, hash: location.hash, controls, usable_control_count: usableControls.length, destination_text_length: destinationText.length };
          })()`);
          if (!result?.ok) throw new Error(`${entry.label}: ${result?.reason ?? "destination unavailable"} ${JSON.stringify(result)}`);
          return result;
        });
        payrollEntryPoints.push({ label: entry.label, requested_path: entry.path, ...activation, ...destination });
      }
    }
    if (check.name === "qbo-historical-accounting") {
      await eventually(async () => {
        const opened = await evaluate(`(() => {
          const details = document.querySelector('details');
          if (!details) return false;
          if (!details.open) details.querySelector('summary')?.click();
          return details.open;
        })()`);
        if (!opened) throw new Error("accounting source-evidence drawer unavailable");
      });
    }
    const body = await eventually(async () => {
      const text = await evaluate("document.body.innerText");
      const missing = check.expected.filter((value) => !text.includes(value));
      if (missing.length > 0) {
        throw new Error(`${check.name} missing expected operator text: ${missing.join(", ")}`);
      }
      return text;
    }, check.name === "qbo-historical-accounting" ? 60_000 : 20_000);
    if (check.name === "payroll-administration" && Array.isArray(receipt.payroll_cycles)) {
      if (receipt.payroll_cycles.length < 1 || receipt.payroll_cycles.length > 6) {
        throw new Error("payroll cycle browser input must contain one through six cycles");
      }
      const payrollReadbacks = await evaluate(`(async () => {
        const refreshToken = sessionStorage.getItem('acp.auth.refresh-token');
        const companyId = sessionStorage.getItem('acp.auth.active-company');
        if (!refreshToken || !companyId) return { error: 'authenticated browser session scope is unavailable' };
        const refresh = await fetch('/api/v1/auth/refresh', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ refresh_token: refreshToken }),
        });
        if (!refresh.ok) return { error: 'browser session refresh failed with HTTP ' + refresh.status };
        const authentication = await refresh.json();
        sessionStorage.setItem('acp.auth.refresh-token', authentication.refresh_token);
        const headers = {
          Authorization: 'Bearer ' + authentication.access_token,
          'X-Company-ID': companyId,
        };
        const read = async (path) => {
          const response = await fetch(path, { headers });
          const text = await response.text();
          let body;
          try { body = JSON.parse(text); } catch { body = { non_json_response: true }; }
          return { status: response.status, body };
        };
        return {
          registers: await read('/api/v1/payroll/operations/registers'),
          paper_checks: await read('/api/v1/payroll/operator/paper-checks?limit=200&offset=0'),
          pay_statements: await read('/api/v1/payroll/pay-statements?limit=200&offset=0'),
        };
      })()`);
      if (payrollReadbacks?.error) throw new Error(payrollReadbacks.error);
      const registerResponse = payrollReadbacks?.registers;
      if (registerResponse?.status !== 200 || !Array.isArray(registerResponse.body)) {
        throw new Error("authenticated payroll register readback failed");
      }
      const paperCheckResponse = payrollReadbacks?.paper_checks;
      const statementResponse = payrollReadbacks?.pay_statements;
      if (paperCheckResponse?.status !== 200 || !Array.isArray(paperCheckResponse.body) || statementResponse?.status !== 200 || !Array.isArray(statementResponse.body)) {
        throw new Error("authenticated payroll payment-document readback failed");
      }
      for (const expected of receipt.payroll_cycles) {
        const periodLabel = `${expected.period_start} – ${expected.period_end}`;
        const rendered = await evaluate(`(() => {
          const period = ${JSON.stringify(periodLabel)};
          const heading = [...document.querySelectorAll('h3')].find((item) => item.textContent?.includes(period));
          const section = heading?.closest('section');
          return section ? { text: section.innerText, html: section.outerHTML } : null;
        })()`);
        if (!rendered?.text) throw new Error(`cycle ${expected.sequence} register is not rendered`);
        const apiRegister = registerResponse.body.find((item) => item.run_id === expected.run_id);
        if (!apiRegister) throw new Error(`cycle ${expected.sequence} authenticated register is unavailable`);
        const normalizedRenderedText = rendered.text.replace(/[,$]/g, '');
        const renderedMemberValues = apiRegister.members.flatMap((member) => [
          member.employee_name,
          member.employee_number,
          member.gross,
          member.net_pay,
          member.employer_liabilities,
        ]).filter((value) => value !== null && value !== undefined && String(value).length > 0);
        const missing = [periodLabel, ...renderedMemberValues]
          .filter((value) => !normalizedRenderedText.includes(String(value).replace(/[,$]/g, '')));
        if (missing.length) throw new Error(`cycle ${expected.sequence} rendered register is missing ${missing.join(', ')}`);
        const apiMemberGross = apiRegister.members.reduce((sum, member) => sum + Number(member.gross ?? 0), 0).toFixed(2);
        const apiMemberNet = apiRegister.members.reduce((sum, member) => sum + Number(member.net_pay ?? 0), 0).toFixed(2);
        const apiEmployerTaxes = apiRegister.members.reduce((sum, member) => sum + Number(member.employer_liabilities ?? 0), 0).toFixed(2);
        const expectedGross = Number(expected.gross).toFixed(2);
        const expectedNet = Number(expected.net).toFixed(2);
        const expectedEmployerTaxes = Number(expected.employer_taxes).toFixed(2);
        if (apiMemberGross !== expectedGross || apiMemberNet !== expectedNet || apiEmployerTaxes !== expectedEmployerTaxes) {
          throw new Error(`cycle ${expected.sequence} authenticated register totals conflict: expected gross=${expected.gross} net=${expected.net} employer=${expected.employer_taxes}; observed gross=${apiMemberGross} net=${apiMemberNet} employer=${apiEmployerTaxes}`);
        }
        const paperChecks = paperCheckResponse.body.filter((item) => expected.paper_check_ids.includes(item.id));
        const payStatements = statementResponse.body.filter((item) => expected.pay_statement_ids.includes(item.id));
        if (paperChecks.length !== expected.paper_check_ids.length || payStatements.length !== expected.pay_statement_ids.length) {
          throw new Error(`cycle ${expected.sequence} payment-document coverage conflicts`);
        }
        const pageText = await evaluate("document.body.innerText");
        const missingChecks = paperChecks.filter((item) => !pageText.includes(String(item.check_number)) || !pageText.includes(String(item.employee_name)));
        const missingStatements = payStatements.filter((item) => !pageText.includes(String(item.employee_name)) || !pageText.includes(String(item.content?.gross_pay)) || !pageText.includes(String(item.content?.net_pay)));
        if (missingChecks.length || missingStatements.length) {
          throw new Error(`cycle ${expected.sequence} payment documents are not rendered`);
        }
        const observation = {
          cycle: expected.sequence,
          run_id: expected.run_id,
          period_start: expected.period_start,
          period_end: expected.period_end,
          gross: String(expected.gross),
          net: String(expected.net),
          employer_taxes: String(expected.employer_taxes),
          rendered: true,
          authenticated_api: true,
          paper_checks_rendered: paperChecks.length,
          pay_statements_rendered: payStatements.length,
          serving_sha: servingSha,
        };
        payrollCycleObservations.push({
          ...observation,
          evidence_digest: createHash('sha256').update(JSON.stringify(observation)).digest('hex'),
        });
      }
    }
    if (check.name !== "payroll-administration") {
      renderedLocation = await evaluate("location.pathname + location.search");
      if (renderedLocation !== expectedLocation.pathname + expectedLocation.search) {
        throw new Error(`${check.name} left its requested scope after rendering: expected ${expectedLocation.pathname + expectedLocation.search}, received ${renderedLocation}`);
      }
    }
    artifacts.push(await screenshot(`${phase}-${check.name}`));
    results.push({ name: check.name, requested_path: check.path, rendered_path: renderedLocation, expected_text: check.expected, text_length: body.length, status: "PASS" });
  }
  const output = {
    schema: "twelvehats.om2b.real-browser-workflow.v1",
    phase,
    browser: process.env.OM2B_BROWSER_LABEL ?? "Chromium-compatible browser",
    base_url: baseUrl,
    serving_sha: servingSha,
    scenario_id: process.env.GOLDEN_SCENARIO_ID ?? null,
    fixture: process.env.ACCOUNTING_ACCEPTANCE === "true"
      ? "SYNTHETIC_DISPOSABLE_ACCOUNTING"
      : process.env.PAYROLL_ACCEPTANCE === "true"
      ? "SYNTHETIC_DISPOSABLE_PAYROLL"
      : process.env.QBO_HISTORICAL_ACCEPTANCE === "true"
      ? "ISOLATED_QBO_HISTORICAL_CUSTODY"
      : process.env.REVENUE_CYCLE_ACCEPTANCE === "true"
        ? "SYNTHETIC_REVENUE_CYCLE_DISPOSABLE"
        : "SYNTHETIC_DISPOSABLE",
    authenticated: true,
    authenticated_company_id: authenticatedCompanyId,
    results,
    payroll_entry_points: payrollEntryPoints,
    payroll_cycle_observations: payrollCycleObservations,
    artifacts,
    all_county_operational_acceptance: false,
  };
  writeFileSync(outputPath, `${JSON.stringify(output, null, 2)}\n`, { mode: 0o600 });
  console.log(JSON.stringify({ status: "PASS", phase, checks: results.length, output: outputPath }));
} finally {
  socket?.close();
  await terminateDisposableProcess(chrome);
  await removeDisposableProfile(profile);
}
