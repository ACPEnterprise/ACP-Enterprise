import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { assertBrowserRunning, attachDiagnostics, chromiumLaunchArgs, removeDisposableProfile, reserveDebugPort, resolveBrowserExecutable } from "./browser-launch.mjs";
import {
  accountingAcceptanceChecks,
  readCredentialsAfterRuntimeIdentity,
  requireCandidateSha,
  requireExactRenderedPath,
  requireRenderedFinancialProjection,
  requireRuntimeServingIdentity,
} from "./real-browser-workflow-contract.mjs";

const [baseUrl, credentialPath, receiptPath, outputPath, phase = "initial"] = process.argv.slice(2);
if (!baseUrl || !credentialPath || !receiptPath || !outputPath) {
  throw new Error("usage: node real-browser-workflow.mjs BASE_URL CREDENTIALS RECEIPT OUTPUT [PHASE]");
}

const receipt = JSON.parse(readFileSync(receiptPath, "utf8"));
const artifactDirectory = `${outputPath}.artifacts`;
mkdirSync(artifactDirectory, { recursive: true, mode: 0o700 });
const profile = mkdtempSync(join(tmpdir(), "om2b-chrome-"));
const debuggingPort = await reserveDebugPort();
const browserExecutable = resolveBrowserExecutable();
const servingSha = requireCandidateSha(process.env.OM2B_SERVING_SHA);
const chrome = spawn(browserExecutable, chromiumLaunchArgs({ debuggingPort, profile }), {
  stdio: ["ignore", "pipe", "pipe"],
});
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
  const runtimeIdentity = await eventually(async () => requireRuntimeServingIdentity(
    servingSha,
    await evaluate(`(async () => {
      const response = await fetch('/health/live', {
        cache: 'no-store',
        credentials: 'same-origin',
        headers: { Accept: 'application/json' },
      });
      if (!response.ok) throw new Error('runtime health preflight failed');
      const health = await response.json();
      const meta = document.querySelector('meta[name="application-sha"]')?.content;
      const dataset = document.documentElement.dataset.servingSha;
      return {
        markerSha: meta || dataset || null,
        markerEnvironment: document.documentElement.dataset.servingEnvironment || null,
        healthSha: health.version,
        healthEnvironment: health.environment,
        healthStatus: health.status,
      };
    })()`),
  ));
  const accountingChecks = process.env.ACCOUNTING_ACCEPTANCE === "true"
    ? accountingAcceptanceChecks(receipt, {
      candidate_sha: servingSha,
      serving_sha: runtimeIdentity.servingSha,
      environment: runtimeIdentity.environment,
      company_id: process.env.OM2B_EXPECTED_COMPANY_ID,
      branch_id: process.env.OM2B_EXPECTED_BRANCH_ID,
    })
    : null;
  const credentials = readCredentialsAfterRuntimeIdentity(
    runtimeIdentity,
    credentialPath,
    { read: readFileSync, stat: statSync },
  );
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
  if (accountingChecks) {
    const activeCompany = await evaluate("window.sessionStorage.getItem('acp.auth.active-company')");
    if (activeCompany !== process.env.OM2B_EXPECTED_COMPANY_ID) {
      throw new Error("authenticated browser company does not match the sealed accounting scope");
    }
  }
  const runtimeServingSha = runtimeIdentity.servingSha;

  const revenue = receipt.revenue_cycle;
  const checks = process.env.ACCOUNTING_ACCEPTANCE === "true"
    ? accountingChecks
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
  for (const check of checks) {
    await setViewport(check.viewport);
    await navigate(check.path);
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
    let financialProjection = null;
    if (check.financialExpectation) {
      financialProjection = requireRenderedFinancialProjection(
        check.financialExpectation,
        await evaluate(`(() => {
          const visible = (element) => {
            for (let current = element; current; current = current.parentElement) {
              const style = getComputedStyle(current);
              if (style.display === 'none' || style.visibility === 'hidden' || style.visibility === 'collapse' || Number(style.opacity) === 0) return false;
            }
            const rect = element.getBoundingClientRect();
            return rect.width > 0 && rect.height > 0;
          };
          const roots = [...document.querySelectorAll('[data-financial-report]')].filter(visible);
          if (roots.length !== 1) {
            throw new Error('active route must render exactly one visible financial report root');
          }
          const root = roots[0];
          const currency = root.dataset.financialCurrency;
          const exactMoney = (raw) => {
            if (typeof raw !== 'string' || !/^-?(?:0|[1-9]\\d{0,15})\\.\\d{2}$/.test(raw) || raw === '-0.00') {
              throw new Error('financial value is not canonical Numeric(18,2)');
            }
            const negative = raw.startsWith('-');
            const [integer, fraction] = (negative ? raw.slice(1) : raw).split('.');
            const grouped = BigInt(integer).toString().replace(/\\B(?=(\\d{3})+(?!\\d))/g, ',');
            let formatter;
            try {
              formatter = new Intl.NumberFormat('en-US', { style: 'currency', currency });
            } catch {
              throw new Error('financial report currency is invalid');
            }
            const options = formatter.resolvedOptions();
            if (options.minimumFractionDigits !== 2 || options.maximumFractionDigits !== 2) {
              throw new Error('financial report currency is unsupported by fixed-cent reporting');
            }
            const parts = formatter.formatToParts(negative ? -0 : 0);
            const integerIndex = parts.findIndex((part) => part.type === 'integer');
            const decimalIndex = parts.findIndex((part) => part.type === 'decimal');
            const fractionIndex = parts.findIndex((part) => part.type === 'fraction');
            if (integerIndex < 0 || decimalIndex !== integerIndex + 1 || fractionIndex !== decimalIndex + 1 || parts[fractionIndex]?.value.length !== 2 || parts.filter((part) => part.type === 'currency').length !== 1) {
              throw new Error('financial report currency affix contract is invalid');
            }
            return parts.slice(0, integerIndex).map((part) => part.value).join('') + grouped + '.' + fraction + parts.slice(fractionIndex + 1).map((part) => part.value).join('');
          };
          const requireVisibleTextContributors = (element) => {
            const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
            for (let node = walker.nextNode(); node; node = walker.nextNode()) {
              if (node.textContent.trim() && !visible(node.parentElement)) {
                throw new Error('financial semantic text contains a hidden contributor');
              }
            }
          };
          const labeledValues = (nodes, labelAttribute) => {
            const entries = nodes.map((value) => {
              const label = value.dataset[labelAttribute];
              if (!label) throw new Error('financial value lacks its semantic label');
              if (!visible(value)) throw new Error('financial value is not visibly rendered');
              requireVisibleTextContributors(value);
              const independentlyFormatted = exactMoney(value.dataset.rawValue);
              if (value.textContent.trim() !== independentlyFormatted) {
                throw new Error('visible financial value conflicts with its raw amount and currency');
              }
              return [label, value.dataset.rawValue];
            });
            if (new Set(entries.map(([label]) => label)).size !== entries.length) {
              throw new Error('financial projection contains duplicate labels');
            }
            return Object.fromEntries(entries);
          };
          const rowElements = [...root.querySelectorAll('tr[data-account-id], tr[data-line-id]')];
          const rows = rowElements.map((row) => {
            const accountLabel = row.querySelector('[data-financial-account-label]');
            if (!accountLabel || !visible(accountLabel)) {
              throw new Error('financial account label is not visibly rendered');
            }
            requireVisibleTextContributors(accountLabel);
            if (accountLabel.textContent.trim() !== row.dataset.accountCode + ' · ' + row.dataset.accountName) {
              throw new Error('financial account label is bound to the wrong account');
            }
            return ({
              identity: row.dataset.accountId || row.dataset.lineId || '',
              section: row.closest('[data-financial-section]')?.dataset.financialSection || '',
              account_code: row.dataset.accountCode || '',
              account_name: row.dataset.accountName || '',
              fields: labeledValues([...row.querySelectorAll('[data-financial-field]')], 'financialField'),
            });
          });
          const rowLabels = rows.map((row) => row.section + ':' + row.identity);
          if (new Set(rowLabels).size !== rowLabels.length) {
            throw new Error('financial projection contains duplicate labeled rows');
          }
          const totals = labeledValues([...root.querySelectorAll('[data-financial-total]')], 'financialTotal');
          return { report_name: root.dataset.financialReport, currency, rows, totals };
        })()`),
      );
    }
    const location = requireExactRenderedPath(
      check.path,
      await evaluate("location.pathname + location.search"),
    );
    artifacts.push(await screenshot(`${phase}-${check.name}`));
    results.push({ name: check.name, requested_path: check.path, rendered_path: location, expected_text: check.expected, financial_projection: financialProjection ? { report_name: financialProjection.report_name, row_count: financialProjection.rows.length, total_labels: Object.keys(financialProjection.totals) } : null, text_length: body.length, status: "PASS" });
  }
  const output = {
    schema: "twelvehats.om2b.real-browser-workflow.v1",
    phase,
    browser: process.env.OM2B_BROWSER_LABEL ?? "Chromium-compatible browser",
    base_url: baseUrl,
    serving_sha: runtimeServingSha,
    serving_environment: runtimeIdentity.environment,
    expected_serving_sha: servingSha,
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
    results,
    payroll_entry_points: payrollEntryPoints,
    artifacts,
    all_county_operational_acceptance: false,
  };
  writeFileSync(outputPath, `${JSON.stringify(output, null, 2)}\n`, { mode: 0o600 });
  console.log(JSON.stringify({ status: "PASS", phase, checks: results.length, output: outputPath }));
} finally {
  socket?.close();
  chrome.kill("SIGTERM");
  await delay(300);
  await removeDisposableProfile(profile);
}
