import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const outputPath = process.argv[2];
if (!outputPath) throw new Error("usage: node tests/pricing-intelligence-browser.mjs OUTPUT_JSON");

const frontendRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const serverPort = Number(process.env.PRICING_VITE_PORT ?? "14219");
const debuggingPort = Number(process.env.PRICING_CDP_PORT ?? "19391");
const baseUrl = `http://127.0.0.1:${serverPort}`;
const browserCandidates = [
  process.env.PRICING_CHROME_EXECUTABLE,
  join(homedir(), "Library/Caches/ms-playwright/chromium_headless_shell-1187/chrome-mac/headless_shell"),
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
].filter(Boolean);
const browserExecutable = browserCandidates.find((candidate) => existsSync(candidate));
if (!browserExecutable) throw new Error("No supported Chromium executable is available");

const artifactsDirectory = `${outputPath}.artifacts`;
mkdirSync(dirname(resolve(outputPath)), { recursive: true });
mkdirSync(artifactsDirectory, { recursive: true });
const browserProfile = mkdtempSync(join(tmpdir(), "om1b-pricing-browser-"));
const vite = spawn(process.execPath, [
  "node_modules/vite/bin/vite.js",
  "--host", "127.0.0.1",
  "--port", String(serverPort),
  "--strictPort",
], { cwd: frontendRoot, stdio: ["ignore", "pipe", "pipe"] });
const chrome = spawn(browserExecutable, [
  "--headless=new",
  "--disable-gpu",
  "--no-first-run",
  "--no-default-browser-check",
  "--remote-allow-origins=*",
  `--remote-debugging-port=${debuggingPort}`,
  `--user-data-dir=${browserProfile}`,
  "about:blank",
], { stdio: ["ignore", "pipe", "pipe"] });
let viteDiagnostics = "";
let browserDiagnostics = "";
vite.stderr.on("data", (chunk) => { viteDiagnostics = `${viteDiagnostics}${chunk}`.slice(-4000); });
chrome.stderr.on("data", (chunk) => { browserDiagnostics = `${browserDiagnostics}${chunk}`.slice(-4000); });

const delay = (milliseconds) => new Promise((resolvePromise) => setTimeout(resolvePromise, milliseconds));
async function eventually(callback, timeout = 25_000) {
  const deadline = Date.now() + timeout;
  let lastError;
  while (Date.now() < deadline) {
    try { return await callback(); }
    catch (error) { lastError = error; await delay(100); }
  }
  throw lastError ?? new Error("condition timed out");
}

let socket;
let sequence = 0;
const pending = new Map();
function command(method, params = {}) {
  const id = ++sequence;
  socket.send(JSON.stringify({ id, method, params }));
  return new Promise((resolvePromise, reject) => pending.set(id, { resolve: resolvePromise, reject }));
}
async function evaluate(expression) {
  const response = await command("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
  if (response.exceptionDetails) throw new Error(response.exceptionDetails.text);
  return response.result?.value;
}
async function screenshot(name) {
  const metrics = await command("Page.getLayoutMetrics");
  const size = metrics.cssContentSize;
  const capture = await command("Page.captureScreenshot", {
    format: "png",
    captureBeyondViewport: true,
    clip: { x: 0, y: 0, width: Math.ceil(size.width), height: Math.ceil(size.height), scale: 1 },
  });
  const bytes = Buffer.from(capture.data, "base64");
  const path = join(artifactsDirectory, `${name}.png`);
  writeFileSync(path, bytes, { mode: 0o600 });
  return { name, bytes: bytes.length, sha256: createHash("sha256").update(bytes).digest("hex") };
}

const companyId = "10000000-0000-4000-8000-000000000001";
const userId = "20000000-0000-4000-8000-000000000001";
const baseAssumptions = {
  annual_operating_overhead: "300000",
  owner_salary_burden_rate: "0.10",
  direct_cost_ratio: "0.35",
  payment_processing_ratio: "0.03",
  annual_productive_hours: "4000",
  historical_revenue_per_productive_hour: "175",
  non_operating_cash_requirement: "25000",
  overhead_excludes_owner_compensation: true,
};
let objectives = [{
  id: "30000000-0000-4000-8000-000000000001",
  revision: 1,
  desired_owner_salary: "100000.00",
  target_net_operating_margin: "0.100000",
  currency: "USD",
  advanced_assumptions: baseAssumptions,
  methodology_classification: "newly_designed",
  methodology_notes: "Synthetic browser qualification objective.",
  status: "draft",
  version: 1,
  supersedes_objective_id: null,
  created_by_user_id: userId,
  approved_by_user_id: null,
  approved_at: null,
  approval_reason: null,
  created_at: "2026-11-29T12:00:00Z",
}];
let runs = [];
let authenticatedCalls = 0;

function responseBody(value) { return Buffer.from(JSON.stringify(value)).toString("base64"); }
function authenticationResult() {
  return {
    token_type: "bearer",
    user: { id: userId, normalized_email: "pricing-browser@example.invalid", first_name: "Pricing", last_name: "Reviewer", display_name: "Pricing Reviewer", email_verified_at: "2026-11-29T12:00:00Z" },
    session_id: "40000000-0000-4000-8000-000000000001",
    access_token: "synthetic-access-token",
    refresh_token: "synthetic-refresh-token",
    access_token_expires_at: "2026-11-29T17:00:00Z",
    refresh_token_expires_at: "2026-11-30T17:00:00Z",
    session_absolute_expires_at: null,
    session_idle_expires_at: null,
  };
}
function financialResult(objective) {
  const salary = Number(objective.desired_owner_salary);
  const margin = Number(objective.target_net_operating_margin);
  const fixed = 300000 + salary * 1.10;
  const annual = fixed / (1 - 0.35 - 0.03 - margin);
  const supported = 4000 * 175;
  return {
    break_even_revenue: (fixed / (1 - 0.35 - 0.03)).toFixed(2),
    required_annual_revenue: annual.toFixed(2),
    required_monthly_revenue: (annual / 12).toFixed(2),
    cash_flow_required_revenue: ((fixed + 25000) / (1 - 0.35 - 0.03 - margin)).toFixed(2),
    fixed_accounting_requirement: fixed.toFixed(2),
    required_contribution: (fixed + annual * margin).toFixed(2),
    required_revenue_per_productive_hour: (annual / 4000).toFixed(2),
    supported_annual_revenue: supported.toFixed(2),
    capacity_gap: (annual - supported).toFixed(2),
    missing_inputs: [],
    warnings: annual > supported ? ["Owner objectives exceed revenue supported by current productive capacity and historical pace."] : [],
    management_alternatives: annual > supported ? ["Improve productive utilization or review the objective with management."] : [],
  };
}

async function fulfill(requestId, status, body) {
  await command("Fetch.fulfillRequest", {
    requestId,
    responseCode: status,
    responseHeaders: [{ name: "Content-Type", value: "application/json" }],
    body: responseBody(body),
  });
}

try {
  await eventually(async () => {
    if (vite.exitCode !== null) throw new Error(`Vite exited with ${vite.exitCode}: ${viteDiagnostics}`);
    if (chrome.exitCode !== null) throw new Error(`Chromium exited with ${chrome.exitCode}: ${browserDiagnostics}`);
    const response = await fetch(baseUrl);
    if (!response.ok) throw new Error(`Vite returned ${response.status}`);
  });
  const target = await eventually(async () => {
    const response = await fetch(`http://127.0.0.1:${debuggingPort}/json/list`);
    const targets = await response.json();
    const page = targets.find((item) => item.type === "page");
    if (!page?.webSocketDebuggerUrl) throw new Error("Chromium target unavailable");
    return page;
  });
  socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolvePromise, reject) => {
    socket.addEventListener("open", resolvePromise, { once: true });
    socket.addEventListener("error", reject, { once: true });
  });
  socket.addEventListener("message", async (event) => {
    const message = JSON.parse(event.data);
    if (message.method === "Fetch.requestPaused") {
      try {
        const { requestId, request } = message.params;
        const url = new URL(request.url);
        const path = url.pathname;
        const method = request.method;
        if (path === "/api/v1/auth/refresh") await fulfill(requestId, 200, authenticationResult());
        else if (path === "/api/v1/authorization/companies") {
          authenticatedCalls += 1;
          await fulfill(requestId, 200, [{ id: companyId, code: "PRQUAL", name: "Pricing Qualification", membership_id: "50000000-0000-4000-8000-000000000001", default_branch_id: null, has_all_branch_access: true, branches: [] }]);
        } else if (path === "/api/v1/authorization/context") {
          authenticatedCalls += 1;
          await fulfill(requestId, 200, { permission_codes: ["COMPANY_ECONOMICS_POLICY_READ", "COMPANY_ECONOMICS_POLICY_DRAFT", "COMPANY_ECONOMICS_POLICY_APPROVE", "COMPANY_ECONOMICS_MEASUREMENT_READ", "COMPANY_PRICE_BOOK_READ"] });
        } else if (path === "/api/v1/pricing-intelligence/objectives" && method === "GET") {
          authenticatedCalls += 1; await fulfill(requestId, 200, objectives);
        } else if (path === "/api/v1/pricing-intelligence/objectives" && method === "POST") {
          const input = JSON.parse(request.postData ?? "{}");
          const created = { ...objectives[0], ...input, id: "30000000-0000-4000-8000-000000000002", revision: 2, advanced_assumptions: { ...baseAssumptions, ...(input.advanced_assumptions ?? {}) }, supersedes_objective_id: objectives[0].id, created_at: "2026-11-29T13:00:00Z" };
          objectives = [created, ...objectives]; authenticatedCalls += 1; await fulfill(requestId, 201, created);
        } else if (path.match(/^\/api\/v1\/pricing-intelligence\/objectives\/[^/]+\/approve$/) && method === "POST") {
          const objectiveId = path.split("/").at(-2);
          objectives = objectives.map((item) => item.id === objectiveId ? { ...item, status: "approved", version: item.version + 1, approved_by_user_id: userId, approved_at: "2026-11-29T13:02:00Z", approval_reason: "Synthetic governed approval." } : item);
          authenticatedCalls += 1;
          await fulfill(requestId, 200, objectives.find((item) => item.id === objectiveId));
        } else if (path === "/api/v1/pricing-intelligence/previews" && method === "GET") {
          authenticatedCalls += 1; await fulfill(requestId, 200, runs);
        } else if (path === "/api/v1/pricing-intelligence/previews" && method === "POST") {
          const input = JSON.parse(request.postData ?? "{}");
          const objective = objectives.find((item) => item.id === input.objective_id);
          const financial = financialResult(objective);
          const created = { id: "60000000-0000-4000-8000-000000000001", objective_id: objective.id, service_item_id: input.service_item_id, input_snapshot: input, result_snapshot: { financial, service_name: "Water heater replacement", service_price_band: { minimum_price: "9000.00", recommended_price: "9950.00", upper_supported_price: "10555.00", management_strategies: [
            { key: "market_competitive", name: "Market competitive", price: "10555.00", achieved_service_margin: "0.18", status: "evidence_bound_scenario", consequence: "Uses governed comparable-scope evidence; conversion effects remain unknown." },
            { key: "balanced_profitability", name: "Balanced profitability", price: "9475.00", achieved_service_margin: "0.13", status: "modeled_management_scenario", consequence: "Recovers costs without the complete target margin." },
            { key: "target_profitability", name: "Target profitability", price: "9950.00", achieved_service_margin: "0.15", status: "modeled_management_scenario", consequence: "Meets the deterministic target; market acceptance is not assumed." },
          ] }, historical_workbook_candidate: { standard_candidate: "9300.00" }, benchmark_comparisons: [], methodology_classification: "newly_designed", publication_authority: "none_draft_only" }, input_digest: "a".repeat(64), result_digest: "b".repeat(64), status: "draft_only", created_at: "2026-11-29T13:01:00Z" };
          runs = [created, ...runs]; authenticatedCalls += 1; await fulfill(requestId, 201, created);
        } else if (path === "/api/v1/pricing-intelligence/benchmarks") {
          authenticatedCalls += 1; await fulfill(requestId, 200, [{ id: "80000000-0000-4000-8000-000000000001", metric_key: "direct_cost_ratio", value: "0.35", unit: "ratio", source_title: "Qualified synthetic benchmark fixture", publisher: "Laptop Reviewer", source_uri: null, source_digest: "c".repeat(64), published_on: "2026-11-01", retrieved_on: "2026-11-29", definition: "Direct cost divided by admitted revenue.", methodology: "Synthetic acceptance fixture only.", applicability: { trade: "plumbing", geography: "qualification", company_size: "synthetic", business_segment: "residential service", service_mix: "synthetic" }, status: "approved", created_at: "2026-11-29T12:00:00Z" }]);
        } else if (path === "/api/v1/price-book") {
          authenticatedCalls += 1; await fulfill(requestId, 200, { categories: [], tax_classifications: [], service_items: [
            { id: "70000000-0000-4000-8000-000000000001", code: "HCP-NAME-001", name: "Water heater replacement", current_version_id: "71000000-0000-4000-8000-000000000001" },
            { id: "70000000-0000-4000-8000-000000000002", code: "HCP-NAME-002", name: "Sewer redrain", current_version_id: null },
          ], versions: [{ id: "71000000-0000-4000-8000-000000000001", service_item_id: "70000000-0000-4000-8000-000000000001", components: [
            { id: "72000000-0000-4000-8000-000000000001", component_type: "labor", label: "Installation labor", quantity: "8", unit_cost: "55", position: 1 },
            { id: "72000000-0000-4000-8000-000000000002", component_type: "material", label: "Water heater assembly", quantity: "1", unit_cost: "1800", position: 2 },
          ] }], option_groups: [], options: [], total_service_items: 2, limit: 500, offset: 0, costs_visible: true });
        } else if (path === "/api/v1/business-economics/workspace") {
          authenticatedCalls += 1; await fulfill(requestId, 200, { period: { start: "2025-11-29", end: "2026-11-29" }, prior_period: { start: "2024-11-29", end: "2025-11-28" }, quality_state: "complete", currency: "USD", source_result_count: 40, excluded_job_count: 0, job_count: 40, complete_job_count: 40, unclassified_job_count: 0, totals: { revenue: 70000000, labor: 21000000, materials: 14000000, equipment: 0, truck: 0, overhead: null, gross_profit: 35000000, net_profit: null }, jobs: [], service_categories: [], customers: [], branches: [], fully_allocated_available: false, explanation: "Synthetic admitted direct-contribution evidence.", comparison: { state: "unavailable" }, readiness: { evidence: "ready", allocation_policy: "unconfigured", attribution: "ready", allocation_authority: { state: "unconfigured", pool_policy: "unconfigured", basis_policy: "unconfigured", source_evidence: "insufficient_source", supported_basis_types: [], owner_decision: null, callback_economics: "external_gate" }, policy_gaps: [] }, beacon_conditions: [], owner_question_acceptance: { version: "1", matrix_digest: "d".repeat(64), mutation_authority: "none", questions: [] } });
        } else if (path.startsWith("/api/")) await fulfill(requestId, 404, { detail: "Synthetic browser qualification route not configured." });
        else await command("Fetch.continueRequest", { requestId });
      } catch (error) {
        browserDiagnostics = `${browserDiagnostics}\ninterception: ${error.message}`;
      }
      return;
    }
    if (!message.id || !pending.has(message.id)) return;
    const waiter = pending.get(message.id); pending.delete(message.id);
    if (message.error) waiter.reject(new Error(message.error.message)); else waiter.resolve(message.result);
  });
  await command("Page.enable");
  await command("Runtime.enable");
  await command("Fetch.enable", { patterns: [{ urlPattern: "*/api/*", requestStage: "Request" }] });
  await command("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
  await command("Page.navigate", { url: baseUrl });
  await eventually(async () => {
    if (await evaluate("document.readyState") !== "complete") throw new Error("initial page not ready");
  });
  await evaluate("sessionStorage.setItem('acp.auth.refresh-token','synthetic-refresh-token')");
  await command("Page.navigate", { url: `${baseUrl}/price-book/pricing-intelligence` });
  await eventually(async () => {
    const text = await evaluate("document.body.innerText");
    if (!text.includes("Owner-directed pricing")) throw new Error("authenticated pricing route unavailable");
  });
  const initialRevenue = await evaluate("document.body.innerText.includes('$788,461.54')");

  await evaluate(`(() => {
    const set = (label, value) => {
      const input = [...document.querySelectorAll('input')].find((item) => item.getAttribute('aria-label') === label);
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
      setter.call(input, value); input.dispatchEvent(new Event('input', { bubbles: true }));
    };
    set('Desired annual owner salary', '150000');
    set('Desired net operating profit margin', '0.15');
    [...document.querySelectorAll('button')].find((item) => item.innerText.includes('Save versioned draft')).click();
  })()`);
  await eventually(async () => {
    const text = await evaluate("document.body.innerText");
    if (!text.includes("Draft revision 2 saved")) throw new Error("objective revision was not saved");
  });
  await evaluate(`([...document.querySelectorAll('button')].find((item) => item.innerText.includes('Approve selected objective'))).click()`);
  await eventually(async () => {
    const text = await evaluate("document.body.innerText");
    if (!text.includes("Management objective approved; no selling price was activated.")) throw new Error("governed approval evidence is incomplete");
  });
  await evaluate(`(() => {
    const select = [...document.querySelectorAll('select')].find((item) => [...item.options].some((option) => option.text.includes('Water heater replacement')));
    const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set;
    setter.call(select, '70000000-0000-4000-8000-000000000001');
    select.dispatchEvent(new Event('change', { bubbles: true }));
    const market = document.querySelector('input[aria-label="Market-supported upper price"]');
    const inputSetter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    inputSetter.call(market, '10555');
    market.dispatchEvent(new Event('input', { bubbles: true }));
  })()`);
  await eventually(async () => {
    if (!await evaluate("Boolean(document.querySelector('input[aria-label=\"Market evidence reference\"]'))")) throw new Error("market evidence input unavailable");
  });
  await evaluate(`(() => {
    const evidence = document.querySelector('input[aria-label="Market evidence reference"]');
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    setter.call(evidence, 'governed comparable-scope fixture');
    evidence.dispatchEvent(new Event('input', { bubbles: true }));
  })()`);
  await evaluate(`([...document.querySelectorAll('button')].find((item) => item.innerText.includes('Calculate draft recommendation'))).click()`);
  await eventually(async () => {
    const text = await evaluate("document.body.innerText");
    if (!text.includes("$989,361.70") || !text.includes("Publication authority: none") || !text.includes("Market competitive") || !text.includes("Balanced profitability") || !text.includes("Target profitability") || !text.includes("$700,000.00") || !text.includes("Sewer redrain") || !text.includes("No zero substitution")) throw new Error("management acceptance evidence is incomplete");
  });
  const results = [];
  const artifacts = [];
  for (const viewport of [
    { name: "desktop", width: 1440, height: 1000, mobile: false },
    { name: "tablet", width: 768, height: 1024, mobile: true },
    { name: "mobile", width: 390, height: 844, mobile: true },
  ]) {
    await command("Emulation.setDeviceMetricsOverride", { width: viewport.width, height: viewport.height, deviceScaleFactor: viewport.mobile ? 2 : 1, mobile: viewport.mobile });
    await delay(150);
    const layout = await evaluate(`({ viewportWidth: innerWidth, documentWidth: document.documentElement.scrollWidth, heading: document.querySelector('h1')?.innerText, salaryVisible: Boolean(document.querySelector('input[aria-label="Desired annual owner salary"]')), resultVisible: document.body.innerText.includes('$989,361.70') })`);
    const status = layout.documentWidth <= layout.viewportWidth && layout.heading?.toLowerCase() === "owner-directed pricing" && layout.salaryVisible && layout.resultVisible ? "PASS" : "FAIL";
    results.push({ viewport, layout, status });
    artifacts.push(await screenshot(`pricing-${viewport.name}`));
  }
  if (results.some((item) => item.status !== "PASS")) throw new Error("responsive browser acceptance failed");
  const output = {
    schema: "twelvehats.om1b.pricing-intelligence-browser.v1",
    date: "2026-11-29",
    browser: readFileSync("/Applications/Google Chrome.app/Contents/Info.plist", "utf8").includes("Google Chrome") ? "Google Chrome system installation" : "Chromium-compatible browser",
    authenticated: authenticatedCalls >= 5,
    fixture: "ISOLATED_SYNTHETIC_FINANCIAL_SCENARIO",
    initial_required_revenue_observed: initialRevenue,
    changed_owner_salary: "150000",
    changed_net_operating_margin: "0.15",
    changed_required_revenue_observed: "989361.70",
    publication_authority: "none_draft_only",
    protected_acceptance: false,
    results,
    artifacts,
  };
  writeFileSync(outputPath, `${JSON.stringify(output, null, 2)}\n`, { mode: 0o600 });
  console.log(JSON.stringify({ status: "PASS", checks: results.length, authenticatedCalls, output: outputPath }));
} finally {
  socket?.close();
  vite.kill("SIGTERM");
  chrome.kill("SIGTERM");
  await delay(300);
  rmSync(browserProfile, { recursive: true, force: true });
}
