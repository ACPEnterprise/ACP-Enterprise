#!/usr/bin/env node
// Rendered authenticated commercial-onboarding qualification for one disposable
// synthetic tenant. Tenant creation is owned by the disposable runtime; this
// script only logs in and operates the normal browser interface.

import { createHash } from "node:crypto";
import { chmodSync, lstatSync, mkdirSync, mkdtempSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawn } from "node:child_process";
import { assertBrowserRunning, attachDiagnostics, chromiumLaunchArgs, chromiumSpawnOptions, removeDisposableProfile, reserveDebugPort, resolveBrowserExecutable, terminateDisposableProcess } from "./browser-launch.mjs";

const [baseUrl, credentialsPath, outputPath, expectedCompanyName, scenarioId] = process.argv.slice(2);
if (!baseUrl || !credentialsPath || !outputPath || !expectedCompanyName || !scenarioId) {
  throw new Error("usage: node commercial-onboarding-browser.mjs BASE_URL CREDENTIALS OUTPUT EXPECTED_COMPANY_NAME SCENARIO_ID");
}
if (lstatSync(credentialsPath).isSymbolicLink() || (statSync(credentialsPath).mode & 0o077) !== 0) {
  throw new Error("credential file must be a private mode-0600 file");
}
const credentials = JSON.parse(readFileSync(credentialsPath, "utf8"));
if (!credentials.email || !credentials.password) throw new Error("credential file lacks email/password");
const servingSha = process.env.OM2B_SERVING_SHA;
if (!/^[0-9a-f]{40}$/.test(servingSha ?? "")) throw new Error("OM2B_SERVING_SHA must be an exact lowercase Git SHA");

const artifactDirectory = `${outputPath}.artifacts`;
mkdirSync(artifactDirectory, { recursive: true, mode: 0o700 });
chmodSync(artifactDirectory, 0o700);
const profile = mkdtempSync(join(tmpdir(), "twelvehats-commercial-onboarding-"));
const debuggingPort = await reserveDebugPort();
const browserExecutable = resolveBrowserExecutable();
const chrome = spawn(browserExecutable, chromiumLaunchArgs({ debuggingPort, profile }), chromiumSpawnOptions());
const browserDiagnostics = attachDiagnostics(chrome);
const delay = (milliseconds) => new Promise((resolve) => setTimeout(resolve, milliseconds));
async function eventually(callback, timeout = 20_000) {
  const deadline = Date.now() + timeout;
  let lastError;
  while (Date.now() < deadline) {
    try { return await callback(); } catch (error) { lastError = error; await delay(200); }
  }
  throw lastError ?? new Error("browser condition timed out");
}

let socket;
let sequence = 0;
const pending = new Map();
const apiObservations = [];
let companiesResponse;
function command(method, params = {}) {
  const id = ++sequence;
  socket.send(JSON.stringify({ id, method, params }));
  return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
}
async function evaluate(expression) {
  const response = await command("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
  if (response.exceptionDetails) throw new Error(response.exceptionDetails.text);
  return response.result?.value;
}
async function bodyText() { return evaluate("document.body.innerText"); }
async function screenshot(name) {
  const capture = await command("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
  const bytes = Buffer.from(capture.data, "base64");
  const path = join(artifactDirectory, `${name}.png`);
  writeFileSync(path, bytes, { mode: 0o600 });
  return { name, sha256: createHash("sha256").update(bytes).digest("hex"), bytes: bytes.length };
}
async function navigate(path, expected, name) {
  const targetUrl = new URL(path, baseUrl);
  await command("Page.navigate", { url: targetUrl.toString() });
  await eventually(async () => {
    const actual = await evaluate("location.pathname + location.search");
    const expectedPath = targetUrl.pathname + targetUrl.search;
    if (actual !== expectedPath) throw new Error(`${name} route has not committed: ${actual}`);
  });
  await eventually(async () => { if (await evaluate("document.readyState") !== "complete") throw new Error("document is not ready"); });
  const text = await eventually(async () => {
    const value = await bodyText();
    const missing = expected.filter((item) => !value.includes(item));
    if (missing.length) throw new Error(`${name} missing rendered text: ${missing.join(", ")}`);
    return value;
  });
  return { name, path, renderedPath: await evaluate("location.pathname + location.search"), textLength: text.length, screenshot: await screenshot(name) };
}
async function clickButton(label) {
  await eventually(async () => {
    const result = await evaluate(`(() => {
      const button = [...document.querySelectorAll('button')].find((item) => item.innerText.trim() === ${JSON.stringify(label)});
      if (!button) return { ok: false, reason: 'button not found' };
      if (button.disabled) return { ok: false, reason: 'button disabled' };
      button.click(); return { ok: true };
    })()`);
    if (!result?.ok) throw new Error(`${label}: ${result?.reason ?? "not clickable"}`);
  });
}
async function setLabelValue(labelText, value) {
  await evaluate(`(() => {
    const label = [...document.querySelectorAll('label')].find((item) => item.innerText.trim().startsWith(${JSON.stringify(labelText)}));
    const element = label?.querySelector('input, select');
    if (!element) throw new Error('field not found: ' + ${JSON.stringify(labelText)});
    const prototype = element instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(prototype, 'value').set;
    setter.call(element, ${JSON.stringify(value)});
    element.dispatchEvent(new Event('input', { bubbles: true }));
    element.dispatchEvent(new Event('change', { bubbles: true }));
  })()`);
}

try {
  const target = await eventually(async () => {
    assertBrowserRunning(chrome, browserDiagnostics);
    const response = await fetch(`http://127.0.0.1:${debuggingPort}/json/list`);
    const page = (await response.json()).find((item) => item.type === "page");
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
    if (message.method === "Network.responseReceived") {
      const response = message.params?.response;
      if (!response?.url?.includes("/api/v1/")) return;
      apiObservations.push({ path: new URL(response.url).pathname, status: response.status });
      if (response.url.includes("/api/v1/authorization/companies")) {
        void command("Network.getResponseBody", { requestId: message.params.requestId }).then((value) => {
          try { companiesResponse = JSON.parse(value.body); } catch { companiesResponse = null; }
        }).catch(() => undefined);
      }
    }
    if (!message.id || !pending.has(message.id)) return;
    const waiter = pending.get(message.id); pending.delete(message.id);
    if (message.error) waiter.reject(new Error(message.error.message)); else waiter.resolve(message.result);
  });
  await command("Page.enable"); await command("Runtime.enable"); await command("Network.enable");
  await command("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });

  const routes = [];
  routes.push(await navigate("/login", ["Sign in"], "login"));
  await evaluate(`(() => {
    const set = (selector, value) => { const element = document.querySelector(selector); const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set; setter.call(element, value); element.dispatchEvent(new Event('input', { bubbles: true })); };
    set('#login-email', ${JSON.stringify(credentials.email)}); set('#login-password', ${JSON.stringify(credentials.password)}); document.querySelector('form').requestSubmit();
  })()`);
  await eventually(async () => { if (await evaluate("location.pathname") === "/login") throw new Error("login has not completed"); });
  await eventually(async () => { if (!companiesResponse) throw new Error("authenticated company response was not observed"); });
  if (!Array.isArray(companiesResponse) || companiesResponse.length !== 1 || companiesResponse[0]?.name !== expectedCompanyName) {
    throw new Error("authenticated account does not expose exactly its expected synthetic company");
  }

  routes.push(await navigate("/onboarding?manage=1", ["Set up your company", "Tell us about your company"], "company"));
  await setLabelValue("Company name", expectedCompanyName);
  await setLabelValue("Business type", "Plumbing");
  await setLabelValue("Primary location", `Synthetic City ${scenarioId}, NY`);
  await clickButton("Continue to systems");
  routes.push(await navigate("/onboarding?manage=1", ["What do you use today?", "Service business system", "Accounting"], "systems"));
  await setLabelValue("Service business system", "Housecall Pro");
  await setLabelValue("Accounting", "QuickBooks");
  await setLabelValue("Payroll", "Separate payroll provider");
  await clickButton("See import progress");
  routes.push(await navigate("/onboarding?manage=1", ["We are bringing your business over"], "import"));
  await clickButton("Review what needs attention");
  routes.push(await navigate("/onboarding?manage=1", ["Review a few exceptions"], "review"));
  await clickButton("See readiness");
  routes.push(await navigate("/onboarding?manage=1", ["Here is the honest status of your TwelveHats setup"], "ready"));
  const persisted = await evaluate(`(() => {
    const key = Object.keys(localStorage).find((item) => item.startsWith('twelvehats.commercial-onboarding.'));
    if (!key) return null;
    try { return JSON.parse(localStorage.getItem(key)); } catch { return null; }
  })()`);
  if (!persisted || persisted.companyName !== expectedCompanyName || persisted.crm !== "Housecall Pro" || persisted.accounting !== "QuickBooks" || persisted.step !== "ready") {
    throw new Error("onboarding draft did not persist the completed rendered workflow");
  }
  const receipt = {
    schema: "twelvehats.synthetic-commercial-onboarding-browser.v1",
    contract: "commercial-onboarding-ten-company/v1",
    scenario_id: scenarioId,
    serving_sha: servingSha,
    authenticated: true,
    synthetic_only: true,
    company_name: expectedCompanyName,
    company_id: companiesResponse[0].id,
    tenant_isolation: { exactly_one_company: true, expected_company_name: expectedCompanyName },
    routes,
    persisted_draft: { company_name: persisted.companyName, crm: persisted.crm, accounting: persisted.accounting, step: persisted.step },
    api_observations: apiObservations,
    status: "PASS",
  };
  mkdirSync(join(outputPath, ".."), { recursive: true, mode: 0o700 });
  writeFileSync(outputPath, `${JSON.stringify(receipt, null, 2)}\n`, { mode: 0o600 });
} catch (error) {
  const receipt = {
    schema: "twelvehats.synthetic-commercial-onboarding-browser.v1",
    contract: "commercial-onboarding-ten-company/v1",
    scenario_id: scenarioId,
    serving_sha: servingSha,
    authenticated: Boolean(companiesResponse),
    synthetic_only: true,
    company_name: expectedCompanyName,
    api_observations: apiObservations,
    status: "FAIL",
    error: error instanceof Error ? error.message : String(error),
  };
  mkdirSync(join(outputPath, ".."), { recursive: true, mode: 0o700 });
  writeFileSync(outputPath, `${JSON.stringify(receipt, null, 2)}\n`, { mode: 0o600 });
  process.exitCode = 1;
} finally {
  socket?.close();
  await terminateDisposableProcess(chrome);
  await removeDisposableProfile(profile);
}
