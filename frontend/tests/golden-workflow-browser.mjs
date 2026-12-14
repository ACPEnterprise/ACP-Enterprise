import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawn } from "node:child_process";

const [baseUrl, ownerCredentialPath, technicianCredentialPath, receiptPath, outputPath] = process.argv.slice(2);
if (!baseUrl || !ownerCredentialPath || !technicianCredentialPath || !receiptPath || !outputPath) {
  throw new Error("usage: node golden-workflow-browser.mjs BASE_URL OWNER_CREDENTIALS TECHNICIAN_CREDENTIALS RECEIPT OUTPUT");
}
for (const path of [ownerCredentialPath, technicianCredentialPath]) {
  if ((statSync(path).mode & 0o077) !== 0) throw new Error(`credential file must be mode 0600: ${path}`);
}
const credentials = JSON.parse(readFileSync(technicianCredentialPath, "utf8"));
const receipt = JSON.parse(readFileSync(receiptPath, "utf8"));
const scenario = receipt.golden_workflow?.scenario_ids ?? receipt;
const jobId = scenario.job_id;
if (!jobId) throw new Error("Golden receipt does not contain scenario_ids.job_id");
const artifactDirectory = `${outputPath}.artifacts`;
mkdirSync(artifactDirectory, { recursive: true, mode: 0o700 });
const profile = mkdtempSync(join(tmpdir(), "twelvehats-golden-chrome-"));
const debuggingPort = Number(process.env.OM2B_CHROME_DEBUG_PORT ?? "19223");
const browserExecutable = process.env.OM2B_CHROME_EXECUTABLE
  ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const servingSha = process.env.OM2B_SERVING_SHA;
if (!servingSha) throw new Error("OM2B_SERVING_SHA is required");
const chrome = spawn(browserExecutable, [
  "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
  "--remote-allow-origins=*", `--remote-debugging-port=${debuggingPort}`,
  `--user-data-dir=${profile}`, "about:blank",
], { stdio: "ignore" });

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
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
let lastApiFailure = null;
let lastApiRequest = null;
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
async function navigate(path) {
  await command("Page.navigate", { url: new URL(path, baseUrl).toString() });
  await eventually(async () => {
    if (await evaluate("document.readyState") !== "complete") throw new Error("document is not ready");
  });
}
async function bodyText() { return evaluate("document.body.innerText"); }
async function expectText(text, label) {
  return eventually(async () => {
    const body = await bodyText();
    if (!body.includes(text)) throw new Error(`${label} missing rendered text: ${text}${lastApiFailure ? `; last API failure=${JSON.stringify(lastApiFailure)}` : ""}`);
    return body;
  });
}
async function clickButton(label) {
  return eventually(async () => {
    const result = await evaluate(`(() => {
      const button = [...document.querySelectorAll('button')].find((item) => item.innerText.trim() === ${JSON.stringify(label)});
      if (!button) return { ok: false, reason: 'button not found' };
      if (button.disabled) return { ok: false, reason: 'button disabled' };
      button.click();
      return { ok: true };
    })()`);
    if (!result?.ok) throw new Error(`${label}: ${result?.reason ?? "not clickable"}`);
    return result;
  });
}
async function screenshot(name) {
  const capture = await command("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
  const bytes = Buffer.from(capture.data, "base64");
  const path = join(artifactDirectory, `${name}.png`);
  writeFileSync(path, bytes, { mode: 0o600 });
  return { name, path, sha256: createHash("sha256").update(bytes).digest("hex"), bytes: bytes.length };
}

try {
  const target = await eventually(async () => {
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
      if (request?.url?.includes("/api/v1/timekeeping/me/job-clock") && request.method === "POST") {
        lastApiRequest = { url: request.url, postData: request.postData ?? null };
      }
    }
    if (message.method === "Network.responseReceived") {
      const response = message.params?.response;
      if (response?.url?.includes("/api/v1/timekeeping/me/job-clock") && response.status >= 400) {
        lastApiFailure = { status: response.status, url: response.url, request: lastApiRequest };
        void command("Network.getResponseBody", { requestId: message.params.requestId })
          .then((body) => { lastApiFailure.body = body.body; })
          .catch(() => undefined);
      }
    }
    if (!message.id || !pending.has(message.id)) return;
    const waiter = pending.get(message.id);
    pending.delete(message.id);
    if (message.error) waiter.reject(new Error(message.error.message)); else waiter.resolve(message.result);
  });
  await command("Page.enable");
  await command("Runtime.enable");
  await command("Network.enable");
  await command("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });

  await navigate("/login");
  await eventually(async () => {
    if (!await evaluate("Boolean(document.querySelector('#login-email') && document.querySelector('#login-password'))")) throw new Error("login form unavailable");
  });
  await evaluate(`(() => {
    const set = (selector, value) => { const element = document.querySelector(selector); const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set; setter.call(element, value); element.dispatchEvent(new Event('input', { bubbles: true })); };
    set('#login-email', ${JSON.stringify(credentials.email)}); set('#login-password', ${JSON.stringify(credentials.password)}); document.querySelector('form').requestSubmit();
  })()`);
  await eventually(async () => { if (await evaluate("location.pathname") === "/login") throw new Error("technician login has not completed"); });

  await navigate(`/technician/jobs/${encodeURIComponent(jobId)}`);
  const initial = await expectText("Paid time on this Job", "technician job route");
  await expectText("Work and completion", "technician job route");
  await expectText("Ask LIA about this Job", "LIA job context");
  await expectText("Open profitability readback", "profitability readback");
  const controls = await evaluate(`(() => ({
    clockStart: [...document.querySelectorAll('button')].some((item) => item.innerText.trim() === 'Start paid Job time'),
    clockStop: [...document.querySelectorAll('button')].some((item) => item.innerText.trim() === 'Stop paid Job time'),
    materialCard: document.body.innerText.includes('Materials for this Job'),
    materialIssue: [...document.querySelectorAll('button')].some((item) => item.innerText.includes('Issue ') && item.innerText.includes('to Job')),
    completion: [...document.querySelectorAll('button')].some((item) => item.innerText.trim() === 'Complete Job'),
  }))()`);
  const artifacts = [await screenshot("technician-job-initial")];

  if (!controls.clockStart) throw new Error("rendered Start paid Job time control is unavailable");
  await clickButton("Start paid Job time");
  await expectText("Clocked onto this Job", "job clock-on readback");
  artifacts.push(await screenshot("technician-job-clocked-on"));
  // The backend records whole elapsed seconds and rejects sub-second stops;
  // wait for a real measurable interval rather than manufacturing duration.
  await delay(1100);
  await clickButton("Stop paid Job time");
  await expectText("Not clocked onto this Job", "job clock-off readback");
  artifacts.push(await screenshot("technician-job-clocked-off"));

  await navigate(`/lia?contextDomain=jobs&contextId=${encodeURIComponent(jobId)}`);
  await expectText("LIA", "LIA job context route");
  artifacts.push(await screenshot("technician-job-lia-context"));
  await navigate("/business-economics");
  await eventually(async () => {
    const text = await evaluate("document.body.innerText");
    if (!/Business Economics|profitability|economics/i.test(text)) throw new Error("profitability workspace did not render");
  });
  artifacts.push(await screenshot("profitability-readback"));

  const output = {
    schema: "twelvehats.golden-workflow.browser.v1",
    contract: "twelvehats.golden-workflow-001/v1",
    serving_sha: servingSha,
    authenticated: true,
    synthetic_only: true,
    scenario_ids: scenario,
    rendered_controls: controls,
    browser: process.env.OM2B_BROWSER_LABEL ?? "Chromium-compatible browser",
    results: {
      technician_job_route: "PASS",
      job_clock_on_off: "PASS",
      lia_job_context: "PASS",
      profitability_readback: "PASS",
      material_issue_control: controls.materialIssue ? "PASS" : "BLOCKED_OR_NO_ALLOCATED_RESERVATION",
      completion_control: controls.completion ? "PASS" : "BLOCKED_BY_JOB_COMPLETION_READINESS",
    },
    screenshots: artifacts,
    initial_text_length: initial.length,
  };
  writeFileSync(outputPath, `${JSON.stringify(output, null, 2)}\n`, { mode: 0o600 });
  console.log(JSON.stringify({ status: "PASS", phase: "golden-workflow", output: outputPath, screenshots: artifacts.length }));
} finally {
  socket?.close();
  chrome.kill("SIGTERM");
  await delay(300);
  rmSync(profile, { recursive: true, force: true });
}
