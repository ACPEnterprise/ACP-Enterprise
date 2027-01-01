#!/usr/bin/env node
// Authenticated, rendered-only qualification for the synthetic Demo tenant.
// This script performs no API setup. All business interactions are initiated
// from rendered controls and the run fails closed without a complete receipt.

import { createHash } from "node:crypto";
import { chmodSync, lstatSync, mkdirSync, mkdtempSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawn } from "node:child_process";
import { assertBrowserRunning, attachDiagnostics, chromiumLaunchArgs, chromiumSpawnOptions, removeDisposableProfile, reserveDebugPort, resolveBrowserExecutable, terminateDisposableProcess } from "./browser-launch.mjs";

const [baseUrl, credentialsPath, outputPath, demoCompanyId, foreignCompanyId, expectedCompanyName] = process.argv.slice(2);
if (!baseUrl || !credentialsPath || !outputPath || !demoCompanyId || !foreignCompanyId || !expectedCompanyName) {
  throw new Error("usage: node synthetic-intelligence-onboarding-browser.mjs BASE_URL CREDENTIALS OUTPUT DEMO_COMPANY_ID FOREIGN_COMPANY_ID DEMO_COMPANY_NAME");
}
if (lstatSync(credentialsPath).isSymbolicLink() || (statSync(credentialsPath).mode & 0o077) !== 0) {
  throw new Error("credential file must be a private mode-0600 file");
}
const credentials = JSON.parse(readFileSync(credentialsPath, "utf8"));
if (!credentials.email || !credentials.password) throw new Error("credential file lacks email/password");
const servingSha = process.env.OM2B_SERVING_SHA;
if (!/^[0-9a-f]{40}$/.test(servingSha ?? "")) throw new Error("OM2B_SERVING_SHA must be an exact lowercase Git SHA");
const liaQuestion = process.env.SYNTHETIC_LIA_QUESTION
  ?? "Explain this Beacon finding using the current evidence and identify the safe next action.";
if (!liaQuestion.trim()) throw new Error("SYNTHETIC_LIA_QUESTION must not be empty");

const artifactDirectory = `${outputPath}.artifacts`;
mkdirSync(artifactDirectory, { recursive: true, mode: 0o700 });
chmodSync(artifactDirectory, 0o700);
const profile = mkdtempSync(join(tmpdir(), "twelvehats-demo-browser-"));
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
let bearer;
let companiesResponse;
let liaAskStatus;
let liaAskResponse;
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
  await command("Page.navigate", { url: new URL(path, baseUrl).toString() });
  await eventually(async () => {
    if (await evaluate("document.readyState") !== "complete") throw new Error("document is not ready");
  });
  const text = await eventually(async () => {
    const value = await bodyText();
    // CSS transforms may change presentation casing without changing the
    // semantic content being qualified.
    const renderedText = value.toLocaleLowerCase();
    const missing = expected.filter((item) => !renderedText.includes(item.toLocaleLowerCase()));
    if (missing.length) throw new Error(`${name} missing rendered text: ${missing.join(", ")}`);
    return value;
  });
  return { name, path, renderedPath: await evaluate("location.pathname + location.search"), textLength: text.length, screenshot: await screenshot(name) };
}
async function clickButton(label) {
  await eventually(async () => {
    const result = await evaluate(`(() => {
      const button = [...document.querySelectorAll('button')].find((item) => [item.innerText.trim(), item.getAttribute("aria-label")].includes(${JSON.stringify(label)}));
      if (!button) return { ok: false, reason: 'button not found' };
      if (button.disabled) return { ok: false, reason: 'button disabled' };
      button.click(); return { ok: true };
    })()`);
    if (!result?.ok) throw new Error(`${label}: ${result?.reason ?? "not clickable"}`);
  });
}
async function acceptRequiredAgreementIfShown() {
  await command("Page.navigate", { url: new URL("/access-agreement", baseUrl).toString() });
  await eventually(async () => {
    if (await evaluate("document.readyState") !== "complete") throw new Error("agreement route is not ready");
  });
  const initialPath = await eventually(async () => {
    const path = await evaluate("location.pathname");
    if (path !== "/access-agreement") return path;
    const text = await bodyText();
    if (!text.toLocaleLowerCase().includes("required before demo access")) throw new Error(`agreement view is still loading at ${path}: ${text.slice(0, 400)}`);
    return path;
  }, 20_000);
  if (initialPath !== "/access-agreement") return;
  await eventually(async () => {
    const agreement = await evaluate(`(() => ({
      title: document.querySelector("#agreement-title")?.innerText ?? "",
      checkboxes: document.querySelectorAll('input[type="checkbox"]').length,
      button: [...document.querySelectorAll("button")].find((item) => item.innerText.includes("I Agree"))?.innerText ?? "",
    }))()`);
    if (!agreement.title || agreement.checkboxes !== 2 || !agreement.button) {
      throw new Error("required Demo agreement did not render its acceptance controls");
    }
    await evaluate(`(() => {
      const boxes = [...document.querySelectorAll('input[type="checkbox"]')];
      for (const box of boxes) if (!box.checked) box.click();
      const button = [...document.querySelectorAll("button")].find((item) => item.innerText.includes("I Agree"));
      if (!button) throw new Error("required Demo agreement acceptance button is unavailable");
      if (button.disabled) throw new Error("required Demo agreement acceptance is not enabled");
      button.click();
    })()`);
  }, 20_000);
  await eventually(async () => {
    if (await evaluate("location.pathname") === "/access-agreement") throw new Error("Demo agreement acceptance did not complete");
  });
}
async function setInput(selector, value) {
  await evaluate(`(() => {
    const element = document.querySelector(${JSON.stringify(selector)});
    if (!element) throw new Error('input not found: ' + ${JSON.stringify(selector)});
    const prototype = element instanceof HTMLSelectElement ? HTMLSelectElement.prototype : element instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(prototype, 'value').set;
    setter.call(element, ${JSON.stringify(value)});
    element.dispatchEvent(new Event('input', { bubbles: true }));
    element.dispatchEvent(new Event('change', { bubbles: true }));
  })()`);
}
async function setIndexedInput(selector, index, value) {
  await evaluate(`(() => {
    const elements = [...document.querySelectorAll(${JSON.stringify(selector)})];
    const element = elements[${index}];
    if (!element) throw new Error('input not found: ' + ${JSON.stringify(selector)} + '[' + ${index} + ']');
    const prototype = element instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(prototype, 'value').set;
    setter.call(element, ${JSON.stringify(value)});
    element.dispatchEvent(new Event('input', { bubbles: true }));
    element.dispatchEvent(new Event('change', { bubbles: true }));
  })()`);
}
async function setLabeledInput(labelText, value) {
  await evaluate(`(() => {
    const label = [...document.querySelectorAll("label")].find((item) => item.innerText.trim().startsWith(${JSON.stringify(labelText)}));
    const element = label?.querySelector("input,select");
    if (!element) throw new Error("control not found for label: " + ${JSON.stringify(labelText)});
    const prototype = element instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(prototype, "value").set;
    setter.call(element, ${JSON.stringify(value)});
    element.dispatchEvent(new Event("input", { bubbles: true }));
    element.dispatchEvent(new Event("change", { bubbles: true }));
  })()`);
}
async function authenticatedFetch(path, companyId) {
  if (!bearer) throw new Error("browser Authorization header was not observed");
  const branchId = companyId === demoCompanyId
    ? (companiesResponse?.[0]?.default_branch_id ?? companiesResponse?.[0]?.branches?.[0]?.id ?? null)
    : null;
  return evaluate(`fetch(${JSON.stringify(path)}, { headers: { Authorization: ${JSON.stringify(bearer)}, 'X-Company-ID': ${JSON.stringify(companyId)}, ...( ${JSON.stringify(branchId)} ? { 'X-Branch-ID': ${JSON.stringify(branchId)} } : {} ), Accept: 'application/json' } }).then(async (response) => ({ status: response.status, body: await response.text() }))`);
}
function parseJsonResponse(response, label) {
  if (![200, 201].includes(response.status)) throw new Error(`${label} returned HTTP ${response.status}`);
  try { return JSON.parse(response.body); } catch { throw new Error(`${label} returned invalid JSON`); }
}
async function clickLinkContaining(fragment) {
  return eventually(async () => {
    const result = await evaluate(`(() => {
      const link = [...document.querySelectorAll('a[href]')].find((item) => item.getAttribute('href')?.includes(${JSON.stringify(fragment)}));
      if (!link) return { ok: false, reason: 'link not found' };
      link.click(); return { ok: true, href: link.getAttribute('href') };
    })()`);
    if (!result?.ok) throw new Error(`${fragment}: ${result?.reason ?? "not clickable"}`);
    return result.href;
  });
}
async function clickLinkExact(href) {
  return eventually(async () => {
    const result = await evaluate(`(() => {
      const link = [...document.querySelectorAll('a[href]')].find((item) => item.getAttribute('href') === ${JSON.stringify(href)});
      if (!link) return { ok: false, reason: 'link not found' };
      link.click(); return { ok: true };
    })()`);
    if (!result?.ok) throw new Error(`exact link ${href}: ${result?.reason ?? "not clickable"}`);
  });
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
    if (message.method === "Network.requestWillBeSent") {
      const request = message.params?.request;
      if (request?.url?.includes("/api/v1/authorization/context")) {
        const authorizationHeader = Object.entries(request.headers ?? {})
          .find(([key]) => key.toLowerCase() === "authorization")?.[1];
        bearer = authorizationHeader ?? bearer;
      }
    }
    if (message.method === "Network.responseReceived") {
      const response = message.params?.response;
      if (!response?.url?.includes("/api/v1/")) return;
      apiObservations.push({ path: new URL(response.url).pathname, status: response.status });
      if (response.url.includes("/api/v1/authorization/companies")) {
        void command("Network.getResponseBody", { requestId: message.params.requestId }).then((value) => {
          try { companiesResponse = JSON.parse(value.body); } catch { companiesResponse = null; }
        }).catch(() => undefined);
      }
      if (response.url.includes("/api/v1/lia/ask")) {
        liaAskStatus = response.status;
        void command("Network.getResponseBody", { requestId: message.params.requestId }).then((value) => {
          try { liaAskResponse = JSON.parse(value.body); } catch { liaAskResponse = null; }
        }).catch(() => undefined);
      }
    }
    if (!message.id || !pending.has(message.id)) return;
    const waiter = pending.get(message.id); pending.delete(message.id);
    if (message.error) waiter.reject(new Error(message.error.message)); else waiter.resolve(message.result);
  });
  await command("Page.enable"); await command("Runtime.enable"); await command("Network.enable");
  await command("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });

  await navigate("/login", ["Sign in"], "login");
  await evaluate(`(() => {
    const set = (selector, value) => { const element = document.querySelector(selector); const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set; setter.call(element, value); element.dispatchEvent(new Event('input', { bubbles: true })); };
    set('#login-email', ${JSON.stringify(credentials.email)}); set('#login-password', ${JSON.stringify(credentials.password)}); document.querySelector('form').requestSubmit();
  })()`);
  await eventually(async () => { if (await evaluate("location.pathname") === "/login") throw new Error("login has not completed"); });
  await acceptRequiredAgreementIfShown();
  await eventually(async () => { if (!companiesResponse) throw new Error("authenticated company response was not observed"); });
  if (!Array.isArray(companiesResponse) || companiesResponse.length !== 1 || companiesResponse[0]?.id !== demoCompanyId || companiesResponse[0]?.name !== expectedCompanyName) {
    throw new Error("authenticated account does not expose exactly the expected synthetic Demo tenant");
  }
  const demoContext = await authenticatedFetch("/api/v1/authorization/context", demoCompanyId);
  if (![200].includes(demoContext.status)) throw new Error(`Demo authorization context returned ${demoContext.status}`);
  const foreignContext = await authenticatedFetch("/api/v1/authorization/context", foreignCompanyId);
  if (![401, 403].includes(foreignContext.status)) throw new Error(`foreign tenant context was not denied: ${foreignContext.status}`);

  const routes = [];
  routes.push(await navigate("/sales-demo", ["Intelligent contractor operations", "Live service", "Beacon", "Luminary", "LIA"], "sales-demo"));
  await clickButton("Build estimate");
  await eventually(async () => {
    const text = await bodyText();
    const estimateLinkCount = await evaluate("document.querySelectorAll('a[href^=\"/estimates/\"]').length");
    if (!text.includes("Evidence used:") || !estimateLinkCount) throw new Error("LIA estimate did not render evidence-backed draft links");
  });
  routes.push({ name: "sales-demo-estimate", renderedPath: await evaluate("location.pathname"), textLength: (await bodyText()).length, screenshot: await screenshot("sales-demo-estimate") });
  routes.push(await navigate("/command-center", ["Command Center", "Beacon"], "command-center"));
  const beaconPage = parseJsonResponse(
    await authenticatedFetch("/api/v1/beacon/signals", demoCompanyId),
    "Beacon signals",
  );
  const beaconSignal = beaconPage.items?.find((item) =>
    item?.id && /^[a-f0-9]{64}$/.test(item.evidence_digest ?? "") && item.supporting_facts?.length,
  );
  if (!beaconSignal) throw new Error("Beacon did not expose a nonempty evidence-backed finding");
  const beaconDrilldown = await eventually(async () => {
    const href = await evaluate(`(() => [...document.querySelectorAll('a[href]')]
      .map((item) => item.getAttribute('href'))
      .find((href) => href?.includes('/lia?contextDomain=beacon') && (href.includes('contextRecord=') || href.includes('contextMetric='))))()`);
    if (!href) throw new Error("Beacon finding did not expose an evidence-bound LIA drilldown");
    return href;
  });
  // The synthetic enrichment contract is intentionally bounded to this
  // historical period; using the host clock would silently request a period
  // with no synthetic evidence after the fixture ages.
  const today = "2026-11-30";
  const monthStart = "2025-12-01";
  routes.push(await navigate("/luminary", ["Luminary", "Where the business stands"], "luminary"));
  await setInput('input[aria-label="Start date"]', monthStart);
  await setInput('input[aria-label="End date"]', today);
  await delay(300);
  await clickButton("View briefing");
  await delay(300);
  if ((await bodyText()).includes("Analyze accepted evidence")) await clickButton("Analyze accepted evidence");
  await eventually(async () => {
    const text = await bodyText();
    if (!/Evidence\s+(?:complete|partial|conflicting|stale|unavailable)/i.test(text)) {
      throw new Error("Luminary analysis did not settle");
    }
  });
  const luminaryBriefing = parseJsonResponse(
    await authenticatedFetch(`/api/v1/luminary/briefing?start=${monthStart}&end=${today}`, demoCompanyId),
    "Luminary briefing",
  );
  const luminaryFinding = luminaryBriefing.findings?.find((finding) =>
    finding?.id && Array.isArray(finding.evidence) && finding.evidence.length > 0,
  );
  if (!luminaryFinding) throw new Error("Luminary did not analyze the synthetic evidence for the selected period");
  const luminaryEvidence = luminaryFinding.evidence[0];
  routes.push(await navigate("/command-center", ["Command Center", "Beacon"], "command-center-chain"));
  await clickLinkExact(beaconDrilldown);
  await eventually(async () => { if (await evaluate("location.pathname") !== "/lia") throw new Error("Beacon LIA drilldown did not open LIA"); });
  await eventually(async () => {
    const text = await bodyText();
    if (!(await evaluate("Boolean(document.querySelector('textarea[aria-label=\\\"Ask LIA a question\\\"]'))"))) throw new Error(`LIA drilldown did not render the question control: ${text.slice(0, 500)}`);
  });
  await setInput('textarea[aria-label="Ask LIA a question"]', liaQuestion);
  await clickButton("Ask");
  await eventually(async () => {
    if (liaAskStatus !== 200 || !liaAskResponse || !(await evaluate('document.querySelector("#main-workspace article summary")?.textContent === "Sources and limitations"'))) throw new Error("LIA did not render a successful evidence-backed answer");
    if (!/^[a-f0-9]{64}$/.test(liaAskResponse.evidence_digest ?? "")) throw new Error("LIA response omitted its evidence digest");
    if (liaAskResponse.subject_domain !== "beacon" || !liaAskResponse.evidence?.some((item) => item.domain === "beacon")) throw new Error("LIA response did not preserve the Beacon context and evidence domain");
    if (!liaAskResponse.navigation?.some((item) => item.internal_path)) throw new Error("LIA response omitted a safe drilldown");
    for (const item of liaAskResponse.navigation ?? []) {
      if (item.available && (!item.internal_path || !item.required_permission)) {
        throw new Error("LIA exposed an available navigation item without a server permission and destination");
      }
      if (!item.available && item.internal_path) {
        throw new Error("LIA exposed a usable destination for an unavailable navigation item");
      }
    }
  });
  routes.push({ name: "lia-answer", renderedPath: await evaluate("location.pathname"), textLength: (await bodyText()).length, screenshot: await screenshot("lia-answer") });
  routes.push(await navigate("/onboarding?manage=1", ["Set up your company", "Tell us about your company"], "commercial-onboarding-company"));
  await setLabeledInput("Company name", "TwelveHats Demo Services");
  await delay(250);
  await setLabeledInput("Business type", "Plumbing");
  await delay(250);
  await setLabeledInput("Primary location", "Synthetic City, NY");
  await delay(250);
  await clickButton("Continue to systems");
  routes.push({ name: "commercial-onboarding-systems", renderedPath: await evaluate("location.pathname"), textLength: (await bodyText()).length, screenshot: await screenshot("commercial-onboarding-systems") });
  if (!(await bodyText()).includes("What do you use today?")) throw new Error("commercial onboarding systems step did not render");
  await setLabeledInput("Service business system", "Housecall Pro"); await delay(250); await setLabeledInput("Accounting", "QuickBooks"); await delay(250);
  await clickButton("See import progress");
  routes.push(await navigate("/onboarding?manage=1", ["Set up your company", "We are bringing your business over"], "commercial-onboarding-import"));

  const receipt = {
    schema: "twelvehats.synthetic-demo-intelligence-browser.v1",
    contract: "synthetic-demo-beacon-luminary-lia-commercial-onboarding/v1",
    serving_sha: servingSha,
    authenticated: true,
    synthetic_only: true,
    company_id: demoCompanyId,
    company_name: expectedCompanyName,
    tenant_isolation: { expected_foreign_company_id: foreignCompanyId, demo_context_status: demoContext.status, foreign_context_status: foreignContext.status, status: "PASS" },
    intelligence_chain: {
      beacon: { signal_id: beaconSignal.id, condition_key: beaconSignal.condition_key, title: beaconSignal.title, evidence_digest: beaconSignal.evidence_digest, drilldown_path: beaconDrilldown },
      luminary: { briefing_id: luminaryBriefing.id, briefing_digest: luminaryBriefing.briefing_digest, finding_id: luminaryFinding.id, finding_digest: luminaryFinding.finding_digest, evidence: luminaryEvidence },
      lia: { request_id: liaAskResponse.request_id, conversation_id: liaAskResponse.conversation_id, evidence_digest: liaAskResponse.evidence_digest, beacon_context_evidence_count: liaAskResponse.evidence.filter((item) => item.domain === "beacon").length, navigation: liaAskResponse.navigation },
      question: liaQuestion,
      status: "PASS",
    },
    routes,
    api_observations: apiObservations,
    all_county_operational_acceptance: false,
  };
  writeFileSync(outputPath, `${JSON.stringify(receipt, null, 2)}\n`, { mode: 0o600 });
  chmodSync(outputPath, 0o600);
  console.log(JSON.stringify({ status: "PASS", output: outputPath, routes: routes.length }));
} catch (error) {
  const failure = {
    schema: "twelvehats.synthetic-demo-intelligence-browser.v1",
    status: "FAIL",
    authenticated: false,
    synthetic_only: true,
    failure: String(error?.message ?? error),
    browser_diagnostics: browserDiagnostics(),
  };
  writeFileSync(outputPath, `${JSON.stringify(failure, null, 2)}\n`, { mode: 0o600 });
  chmodSync(outputPath, 0o600);
  throw error;
} finally {
  socket?.close(); await terminateDisposableProcess(chrome); await removeDisposableProfile(profile);
}
