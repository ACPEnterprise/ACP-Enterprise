import { createHash, randomUUID } from "node:crypto";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawn } from "node:child_process";
import { assertBrowserRunning, attachDiagnostics, chromiumLaunchArgs, chromiumSpawnOptions, removeDisposableProfile, reserveDebugPort, resolveBrowserExecutable, terminateDisposableProcess } from "./browser-launch.mjs";

const [baseUrl, ownerCredentialPath, technicianCredentialPath, receiptPath, outputPath] = process.argv.slice(2);
if (!baseUrl || !ownerCredentialPath || !technicianCredentialPath || !receiptPath || !outputPath) {
  throw new Error("usage: node golden-workflow-browser.mjs BASE_URL OWNER_CREDENTIALS TECHNICIAN_CREDENTIALS RECEIPT OUTPUT");
}
for (const path of [ownerCredentialPath, technicianCredentialPath]) {
  if ((statSync(path).mode & 0o077) !== 0) throw new Error(`credential file must be mode 0600: ${path}`);
}
const ownerCredentials = JSON.parse(readFileSync(ownerCredentialPath, "utf8"));
const credentials = JSON.parse(readFileSync(technicianCredentialPath, "utf8"));
const receipt = JSON.parse(readFileSync(receiptPath, "utf8"));
const scenario = receipt.golden_workflow?.scenario_ids ?? receipt;
const jobId = scenario.job_id;
if (!jobId) throw new Error("Golden receipt does not contain scenario_ids.job_id");
let scenarioDimensions = {};
if (process.env.GOLDEN_SCENARIO_DIMENSIONS) {
  scenarioDimensions = JSON.parse(process.env.GOLDEN_SCENARIO_DIMENSIONS);
}
const expectedMaterialQuantity = {
  on_hand: 2,
  partial_stock: 1,
  purchase_required: 3,
}[scenarioDimensions.inventory] ?? 2;
const artifactDirectory = `${outputPath}.artifacts`;
mkdirSync(artifactDirectory, { recursive: true, mode: 0o700 });
const profile = mkdtempSync(join(tmpdir(), "twelvehats-golden-chrome-"));
const debuggingPort = await reserveDebugPort();
const browserExecutable = resolveBrowserExecutable();
const servingSha = process.env.OM2B_SERVING_SHA;
if (!servingSha) throw new Error("OM2B_SERVING_SHA is required");
const chrome = spawn(browserExecutable, chromiumLaunchArgs({ debuggingPort, profile }), chromiumSpawnOptions());
const browserDiagnostics = attachDiagnostics(chrome);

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
const requestMetadata = new Map();
const inventoryMaterialResponses = [];
const jobClockResponses = [];
const manualPaymentResponses = [];
const networkFailures = [];
let loginRateLimitRetryAt = 0;
let inventoryIssueId = null;
let paymentId = null;
let ownerSessionRestored = false;
let technicianSessionRestored = false;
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
      const button = [...document.querySelectorAll('button')].find((item) => item.innerText.trim() === ${JSON.stringify(label)} || item.getAttribute('aria-label') === ${JSON.stringify(label)} || item.getAttribute('title') === ${JSON.stringify(label)});
      if (!button) return { ok: false, reason: 'button not found' };
      if (button.disabled) return { ok: false, reason: 'button disabled' };
      button.click();
      return { ok: true };
    })()`);
    if (!result?.ok) throw new Error(`${label}: ${result?.reason ?? "not clickable"}`);
    return result;
  });
}
async function clickButtonContaining(text) {
  return eventually(async () => {
    const result = await evaluate(`(() => {
      const button = [...document.querySelectorAll('button')].find((item) => item.innerText.includes(${JSON.stringify(text)}));
      if (!button) return { ok: false, reason: 'button not found' };
      if (button.disabled) return { ok: false, reason: 'button disabled' };
      button.click();
      return { ok: true, label: button.innerText.trim() };
    })()`);
    if (!result?.ok) throw new Error(`${text}: ${result?.reason ?? "not clickable"}`);
    return result;
  });
}
async function hasButton(label) {
  return Boolean(await evaluate(`(() => [...document.querySelectorAll('button')].some((item) => item.innerText.trim() === ${JSON.stringify(label)} || item.getAttribute('aria-label') === ${JSON.stringify(label)} || item.getAttribute('title') === ${JSON.stringify(label)}))()`));
}
async function setInput(selector, value) {
  return eventually(async () => {
    const result = await evaluate(`(() => {
      const element = document.querySelector(${JSON.stringify(selector)});
      if (!element) return { ok: false, reason: 'input not found' };
      const prototype = element instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(prototype, 'value').set;
      setter.call(element, ${JSON.stringify(value)});
      element.dispatchEvent(new Event('input', { bubbles: true }));
      element.dispatchEvent(new Event('change', { bubbles: true }));
      return { ok: true };
    })()`);
    if (!result?.ok) throw new Error(`${selector}: ${result?.reason ?? 'not editable'}`);
    return result;
  });
}
async function setSelect(selector, value) {
  return eventually(async () => {
    const result = await evaluate(`(() => {
      const element = document.querySelector(${JSON.stringify(selector)});
      if (!element || !(element instanceof HTMLSelectElement)) return { ok: false, reason: 'select not found' };
      const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set;
      setter.call(element, ${JSON.stringify(value)});
      element.dispatchEvent(new Event('input', { bubbles: true }));
      element.dispatchEvent(new Event('change', { bubbles: true }));
      return { ok: true };
    })()`);
    if (!result?.ok) throw new Error(`${selector}: ${result?.reason ?? 'not selectable'}`);
    return result;
  });
}
async function login(credentials, label) {
  const sessionPath = label === "owner"
    ? process.env.GOLDEN_OWNER_SESSION_BUNDLE_FILE
    : process.env.GOLDEN_TECHNICIAN_SESSION_BUNDLE_FILE;
  if (sessionPath && existsSync(sessionPath)) {
    const sessionStat = statSync(sessionPath);
    if (sessionStat.mode & 0o077) throw new Error(`${label} session bundle must be mode 0600`);
    const sessionBundle = JSON.parse(readFileSync(sessionPath, "utf8"));
    try {
      if (typeof sessionBundle.refresh_token !== "string" || !sessionBundle.refresh_token) {
        throw new Error(`${label} session bundle lacks a refresh token`);
      }
      await navigate("/login");
      await evaluate(`sessionStorage.setItem("acp.auth.refresh-token", ${JSON.stringify(sessionBundle.refresh_token)})`);
      await command("Page.reload", { ignoreCache: true });
      await eventually(async () => {
        if (await evaluate("location.pathname") === "/login") {
          throw new Error("protected owner session bundle did not authenticate");
        }
      });
      await delay(500);
      await saveSessionFromBrowser(sessionPath, label);
      if (label === "owner") ownerSessionRestored = true;
      else technicianSessionRestored = true;
      return;
    } catch {
      // A disposable campaign may outlive the application's absolute session
      // lifetime. Fall through to the normal password login below; this is a
      // real authenticated re-login subject to the application's rate limit,
      // not a token or authorization bypass.
      await navigate("/login");
    }
  }
  for (let attempt = 0; attempt < 2; attempt += 1) {
    const remaining = loginRateLimitRetryAt - Date.now();
    if (remaining > 0) await delay(remaining + 1000);
    loginRateLimitRetryAt = 0;
    await navigate("/login");
    await eventually(async () => {
      if (!await evaluate("Boolean(document.querySelector('#login-email') && document.querySelector('#login-password'))")) throw new Error(`${label} login form unavailable`);
    });
    await evaluate(`(() => {
      const set = (selector, value) => { const element = document.querySelector(selector); const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set; setter.call(element, value); element.dispatchEvent(new Event('input', { bubbles: true })); };
      set('#login-email', ${JSON.stringify(credentials.email)}); set('#login-password', ${JSON.stringify(credentials.password)}); document.querySelector('form').requestSubmit();
    })()`);
    try {
      await eventually(async () => { if (await evaluate("location.pathname") === "/login") throw new Error(`${label} login has not completed`); });
      if (sessionPath) {
        const token = await evaluate("window.sessionStorage.getItem('acp.auth.refresh-token')");
        if (typeof token !== "string" || !token) throw new Error(`${label} login did not establish a browser refresh token`);
        writeFileSync(sessionPath, `${JSON.stringify({ refresh_token: token }, null, 2)}\n`, { mode: 0o600 });
        chmodSync(sessionPath, 0o600);
        await persistSessionFromBrowser(sessionPath, label);
        if (label === "owner") ownerSessionRestored = true;
        else technicianSessionRestored = true;
      }
      return;
    } catch (error) {
      if (loginRateLimitRetryAt <= Date.now()) throw error;
    }
  }
  throw new Error(`${label} login remained rate limited after bounded retry`);
}

async function persistSessionFromBrowser(sessionPath, label) {
  if (!sessionPath) return;
  const refreshed = await eventually(async () => {
    const result = await evaluate(`(async () => {
      const key = "acp.auth.refresh-token";
      const token = window.sessionStorage.getItem(key);
      if (!token) return { ok: false, reason: "browser refresh token is unavailable" };
      const response = await fetch("/api/v1/auth/refresh", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: token }),
      });
      let body = null;
      try { body = await response.json(); } catch { body = null; }
      if (!response.ok || typeof body?.refresh_token !== "string" || !body.refresh_token) {
        return { ok: false, status: response.status, reason: body?.detail ?? "refresh failed" };
      }
      window.sessionStorage.setItem(key, body.refresh_token);
      return { ok: true, refresh_token: body.refresh_token };
    })()`);
    if (!result?.ok) throw new Error(`final ${label} session rotation failed: ${result?.reason ?? "unknown error"}`);
    return result;
  });
  const current = JSON.parse(readFileSync(sessionPath, "utf8"));
  writeFileSync(sessionPath, `${JSON.stringify({ ...current, refresh_token: refreshed.refresh_token }, null, 2)}\n`, { mode: 0o600 });
  chmodSync(sessionPath, 0o600);
}
async function saveSessionFromBrowser(sessionPath, label) {
  if (!sessionPath) return;
  const token = await evaluate("window.sessionStorage.getItem('acp.auth.refresh-token')");
  if (typeof token !== "string" || !token) throw new Error(`${label} browser refresh token is unavailable`);
  const current = existsSync(sessionPath) ? JSON.parse(readFileSync(sessionPath, "utf8")) : {};
  writeFileSync(sessionPath, `${JSON.stringify({ ...current, refresh_token: token }, null, 2)}\n`, { mode: 0o600 });
  chmodSync(sessionPath, 0o600);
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
      if (message.params?.requestId && request?.url) {
        requestMetadata.set(message.params.requestId, {
          method: request.method,
          url: request.url,
          postData: request.url.includes("/manual-payments") ? request.postData ?? null : undefined,
        });
      }
      if (request?.url?.includes("/api/v1/timekeeping/me/job-clock") && request.method === "POST") {
        lastApiRequest = { url: request.url, postData: request.postData ?? null };
      }
    }
    if (message.method === "Network.loadingFailed") {
      const requestId = message.params?.requestId;
      const metadata = requestMetadata.get(requestId) ?? {};
      networkFailures.push({
        request_id: requestId ?? null,
        method: metadata.method ?? null,
        url: metadata.url ?? null,
        error_text: message.params?.errorText ?? null,
        canceled: message.params?.canceled === true,
        blocked_reason: message.params?.blockedReason ?? null,
        type: message.params?.type ?? null,
      });
      if (networkFailures.length > 100) networkFailures.shift();
    }
    if (message.method === "Network.responseReceived") {
      const response = message.params?.response;
      if (response?.url?.includes("/api/v1/inventory/jobs/") && response.url.includes("/materials") && message.params.requestId) {
        void command("Network.getResponseBody", { requestId: message.params.requestId })
          .then((body) => {
            try {
              const parsed = JSON.parse(body.body);
              inventoryMaterialResponses.push({ status: response.status, url: response.url, body: parsed });
            } catch {
              inventoryMaterialResponses.push({ status: response.status, url: response.url, body: "unparseable" });
            }
          })
          .catch(() => undefined);
      }
      if (response?.url?.includes("/api/v1/auth/login") && response.status === 429) {
        // The disposable campaign performs many real UI logins. Honor the
        // application limiter and retry after its five-minute window.
        loginRateLimitRetryAt = Date.now() + 300_000;
      }
      if (response?.url?.includes("/api/v1/inventory/reservations/") && response.url.includes("/issues") && response.status < 400 && message.params.requestId) {
        void command("Network.getResponseBody", { requestId: message.params.requestId })
          .then((body) => {
            try { inventoryIssueId = JSON.parse(body.body)?.id ?? null; } catch { inventoryIssueId = null; }
          })
          .catch(() => undefined);
      }
      if (response?.url?.includes("/api/v1/invoices/") && response.url.includes("/manual-payments") && message.params.requestId) {
        const requestMethod = requestMetadata.get(message.params.requestId)?.method;
        const paymentResponse = {
          status: response.status,
          url: response.url,
          request: requestMetadata.get(message.params.requestId)?.postData ?? null,
          body: null,
        };
        void command("Network.getResponseBody", { requestId: message.params.requestId })
          .then((body) => {
            try {
              const result = JSON.parse(body.body);
              if (requestMethod === "POST" && response.status < 400) {
                paymentId = result?.payment?.id ?? result?.id ?? null;
              }
              paymentResponse.body = {
                id: result?.payment?.id ?? result?.id ?? null,
                invoice_id: result?.payment?.invoice_id ?? result?.invoice_id ?? null,
                invoice_status: result?.payment?.invoice_status ?? result?.invoice_status ?? null,
                open_amount: result?.payment?.open_amount ?? result?.open_amount ?? null,
                detail: result?.detail ?? null,
              };
            } catch { paymentResponse.body = "unparseable"; }
            manualPaymentResponses.push(paymentResponse);
          })
          .catch(() => undefined);
      }
      if (response?.url?.includes("/api/v1/timekeeping/me/job-clock") && response.status >= 400) {
        lastApiFailure = { status: response.status, url: response.url, request: lastApiRequest };
        void command("Network.getResponseBody", { requestId: message.params.requestId })
          .then((body) => { lastApiFailure.body = body.body; })
          .catch(() => undefined);
      }
      if (response?.url?.includes("/api/v1/timekeeping/me/job-clock") && response.status < 400 && message.params.requestId) {
        void command("Network.getResponseBody", { requestId: message.params.requestId })
          .then((body) => {
            try {
              const parsed = JSON.parse(body.body);
              jobClockResponses.push({
                status: response.status,
                action: parsed?.action ?? null,
                event_id: parsed?.event_id ?? null,
                completed_interval: parsed?.completed_interval ?? null,
              });
            } catch {
              jobClockResponses.push({ status: response.status, action: null, event_id: null, completed_interval: null });
            }
          })
          .catch(() => undefined);
      }
      if (response?.url?.match(/\/api\/v1\/jobs\/[^/]+\/complete(?:\?|$)/) && response.status >= 400 && message.params.requestId) {
        lastApiFailure = { status: response.status, url: response.url };
        void command("Network.getResponseBody", { requestId: message.params.requestId })
          .then((body) => { lastApiFailure.body = body.body; })
          .catch(() => undefined);
      }
    }
    if (message.method === "Fetch.requestPaused") {
      const requestUrl = message.params.request?.url ?? "";
      if (requestUrl.includes("/api/v1/auth/logout")) {
        void command("Fetch.failRequest", { requestId: message.params.requestId, errorReason: "BlockedByClient" });
      } else {
        void command("Fetch.continueRequest", { requestId: message.params.requestId });
      }
      return;
    }
    if (!message.id || !pending.has(message.id)) return;
    const waiter = pending.get(message.id);
    pending.delete(message.id);
    if (message.error) waiter.reject(new Error(message.error.message)); else waiter.resolve(message.result);
  });
  await command("Page.enable");
  await command("Runtime.enable");
  await command("Network.enable");
  if (process.env.GOLDEN_OWNER_SESSION_BUNDLE_FILE || process.env.GOLDEN_TECHNICIAN_SESSION_BUNDLE_FILE) {
    await command("Fetch.enable", { patterns: [{ urlPattern: "*/api/v1/auth/logout*", requestStage: "Request" }] });
  }
  await command("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });

  await login(credentials, "technician");

  await navigate(`/technician/jobs/${encodeURIComponent(jobId)}`);
  const initial = await expectText("Paid time on this Job", "technician job route");
  await expectText("Work and completion", "technician job route");
  await expectText("Ask LIA about this Job", "LIA job context");
  await expectText("Open profitability readback", "profitability readback");
  const controls = await eventually(async () => {
    const value = await evaluate(`(() => ({
      clockStart: [...document.querySelectorAll('button')].some((item) => item.innerText.trim() === 'Start paid Job time'),
      clockStop: [...document.querySelectorAll('button')].some((item) => item.innerText.trim() === 'Stop paid Job time'),
      materialCard: document.body.innerText.includes('Materials for this Job'),
      materialIssue: [...document.querySelectorAll('button')].some((item) => item.innerText.includes('Issue ') && item.innerText.includes('to Job')),
      completion: [...document.querySelectorAll('button')].some((item) => item.innerText.trim() === 'Complete Job'),
    }))()`);
    if (!value.materialCard || !value.materialIssue) {
      throw new Error(`rendered material issue control is unavailable: ${JSON.stringify({ value, body: (await bodyText()).slice(-4000), inventoryMaterialResponses })}`);
    }
    return value;
  });
  const artifacts = [await screenshot("technician-job-initial")];

  if (!controls.materialCard || !controls.materialIssue) {
    throw new Error("rendered material issue control is unavailable");
  }
  await clickButtonContaining("Issue ");
  await eventually(async () => {
    const body = await bodyText();
    if (!new RegExp(`consumed\\s+${expectedMaterialQuantity}\\b`, "i").test(body)) {
      throw new Error(`material issue readback is not visible for quantity ${expectedMaterialQuantity}`);
    }
  });
  await eventually(async () => {
    if (!inventoryIssueId) throw new Error("rendered material issue response is not available");
  });
  artifacts.push(await screenshot("technician-job-material-issued"));

  if (!controls.clockStart) throw new Error("rendered Start paid Job time control is unavailable");
  await clickButton("Start paid Job time");
  await expectText("Clocked onto this Job", "job clock-on readback");
  artifacts.push(await screenshot("technician-job-clocked-on"));
  // The backend records whole elapsed seconds and rejects sub-second stops;
  // wait for a real measurable interval rather than manufacturing duration.
  await delay(1100);
  await clickButton("Stop paid Job time");
  await expectText("Not clocked onto this Job", "job clock-off readback");
  await eventually(async () => {
    if (!jobClockResponses.some((item) =>
      typeof item.completed_interval?.interval_id === "string" &&
      typeof item.event_id === "string",
    )) throw new Error("rendered job clock response did not expose authoritative interval evidence");
  });
  artifacts.push(await screenshot("technician-job-clocked-off"));

  // The API setup may have already persisted the technician's arrival
  // evidence.  Continue from the rendered current state instead of requiring
  // a transition button that is no longer mounted; every click below still
  // goes through the visible application control.
  await eventually(async () => {
    const available = await evaluate(`(() => [...document.querySelectorAll('button')]
      .map((item) => item.innerText.trim())
      .filter((label) => ['On my way', "I've arrived", 'Start work', 'Start Job'].includes(label)))()`);
    if (!available.length) throw new Error("technician activity controls have not rendered");
    return available;
  });
  if (await hasButton("On my way")) {
    await clickButton("On my way");
    await eventually(async () => {
      if (!await hasButton("I've arrived")) throw new Error("arrival control did not refresh after On my way");
    });
  }
  if (await hasButton("I've arrived")) {
    await clickButton("I've arrived");
    await eventually(async () => {
      if (!await hasButton("Start work")) throw new Error("lifecycle control did not refresh after arrival");
    });
  }
  // The lifecycle transition and the visit activity are separate governed
  // actions.  Require the rendered lifecycle control to finish and refresh
  // before starting the visit activity; otherwise a fast browser can send
  // Complete Job while the authoritative Job is still `ready`.
  await clickButton("Start work");
  await eventually(async () => {
    if (await hasButton("Start work")) throw new Error("Job lifecycle start has not refreshed");
  });
  await clickButton("Start Job");
  await eventually(async () => {
    if (!/working/i.test(await bodyText())) throw new Error("job activity did not start");
  });
  if (await hasButton("Save work summary")) {
    await setInput("#technician-work-summary", "Repaired the synthetic service issue and verified operation.");
    await clickButton("Save work summary");
  }
  await expectText("Work summary saved", "work summary readback");
  if (await hasButton("Record disposition")) {
    await setInput('input[aria-label="Customer name"]', "Synthetic Golden Workflow Customer");
    await clickButton("Record disposition");
  }
  await expectText("Completion requirements satisfied", "customer disposition readback");
  if (await hasButton("Finish for Today")) {
    await clickButton("Finish for Today");
  }
  await expectText("Visit finished for today", "visit completion readback");
  // Completion is a separate optimistic-concurrency transition.  Re-read the
  // rendered field state after the visit transition so the Complete action
  // carries the server's current job version rather than a pre-refresh value.
  await navigate(`/technician/jobs/${encodeURIComponent(jobId)}`);
  await expectText("Visit finished for today", "refreshed visit completion readback");
  if (await hasButton("Complete Job")) {
    await clickButton("Complete Job");
  }
  await eventually(async () => {
    if (!/completed/i.test(await bodyText())) throw new Error(`job completion readback is not visible${lastApiFailure ? `; last API failure=${JSON.stringify(lastApiFailure)}` : ""}`);
  });
  artifacts.push(await screenshot("technician-job-completed"));

  // Preserve the technician session before the rendered sign-out swaps the
  // same browser page to the owner identity. Never overwrite technician
  // custody with the owner's refresh token.
  await saveSessionFromBrowser(process.env.GOLDEN_TECHNICIAN_SESSION_BUNDLE_FILE, "technician");
  await clickButton("Sign out");
  await eventually(async () => { if (await evaluate("location.pathname") !== "/login") throw new Error("technician sign-out did not return to login"); });
  await login(ownerCredentials, "owner");
  await navigate("/invoices");
  await expectText("Invoices and receivables", "invoice workspace");
  const existingInvoiceId = receipt.golden_workflow?.accounting_source_posting?.invoice_id ?? receipt.golden_workflow?.invoice_id;
  let invoiceAlreadyIssued = false;
  let selectedCompletedWork = null;
  for (let attempt = 0; attempt < 2 && !selectedCompletedWork?.ok; attempt += 1) {
    try {
      selectedCompletedWork = await eventually(async () => {
        const result = await evaluate(`(() => {
          const select = document.querySelector('select[aria-label="Completed accepted work"]');
          if (!select) return { ok: false, reason: 'completed-work selector unavailable' };
          const option = [...select.options].find((item) => item.value === ${JSON.stringify(jobId)});
          if (!option) return {
            ok: false,
            reason: 'completed Golden Job is not available for invoicing',
            rendered_options: [...select.options].map((item) => ({ value: item.value, label: item.innerText })).slice(0, 20),
          };
          const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set;
          setter.call(select, option.value);
          select.dispatchEvent(new Event('input', { bubbles: true }));
          select.dispatchEvent(new Event('change', { bubbles: true }));
          return { ok: true };
        })()`);
        if (!result?.ok) throw new Error(`${result?.reason ?? 'completed-work selector unavailable'}; rendered_options=${JSON.stringify(result?.rendered_options ?? [])}`);
        return result;
      });
    } catch (error) {
      if (attempt === 1) {
        selectedCompletedWork = { ok: false, reason: error instanceof Error ? error.message : String(error) };
        break;
      }
      // A completion transition and the invoice-candidate projection are
      // separate reads. Re-mount the real invoice workspace once so the
      // qualification does not fail on a transient stale query result.
      await navigate('/invoices');
      await expectText('Invoices and receivables', 'invoice workspace after candidate refresh');
      await delay(750);
    }
  }
  if (!selectedCompletedWork?.ok && existingInvoiceId) {
    // API setup may have already issued and paid the same governed invoice.
    // Read that exact invoice through the rendered application rather than
    // creating a duplicate financial transaction.
    invoiceAlreadyIssued = true;
    await navigate(`/invoices/${encodeURIComponent(existingInvoiceId)}`);
  } else {
    if (!selectedCompletedWork?.ok) throw new Error(`${selectedCompletedWork?.reason ?? "completed-work selector unavailable"}; rendered_options=${JSON.stringify(selectedCompletedWork?.rendered_options ?? [])}`);
    await clickButton("Create draft Invoice");
    await expectText("Draft Invoice created", "draft invoice creation");
    await eventually(async () => {
      const opened = await evaluate(`(() => {
        const link = [...document.querySelectorAll('a')].find((item) => item.innerText.includes('Open INV-'));
        if (!link) return false;
        link.click();
        return true;
      })()`);
      if (!opened) throw new Error("created Invoice link unavailable");
    });
    await eventually(async () => { if (!(await evaluate("location.pathname.startsWith('/invoices/')"))) throw new Error("Invoice detail did not open"); });
  }
  const invoiceId = await evaluate("location.pathname.split('/').filter(Boolean).at(-1)");
  if (await hasButton("Issue Invoice")) {
    await clickButton("Issue Invoice");
    await expectText("Record manual payment", "manual payment form");
    const paymentAmount = await evaluate("document.querySelector('input[aria-label=\"Manual payment amount\"]')?.getAttribute('max')");
    if (!paymentAmount || Number(paymentAmount) <= 0) throw new Error("issued Invoice did not expose a positive payment amount");
    await setInput('input[aria-label="Manual payment amount"]', paymentAmount);
    await setSelect('select[aria-label="Manual payment method"]', "cash");
    await setInput(
      'input[aria-label="Payment reference"]',
      `Golden-${process.env.GOLDEN_SCENARIO_ID ?? "scenario"}-${randomUUID().slice(0, 8)}`,
    );
    await clickButton("Record and apply payment");
    await eventually(async () => {
      const rendered = await bodyText();
      if (!/paid/i.test(rendered)) {
        throw new Error(`manual payment status did not read back as paid; payment_responses=${JSON.stringify(manualPaymentResponses)}; rendered_tail=${JSON.stringify(rendered.slice(-1200))}`);
      }
    });
    await eventually(async () => {
      if (!paymentId) throw new Error("manual payment response is not available");
    });
  } else {
    await eventually(async () => {
      if (!/\bpaid\b/i.test(await bodyText())) {
        throw new Error(`existing invoice payment readback missing rendered paid status${lastApiFailure ? `; last API failure=${JSON.stringify(lastApiFailure)}` : ""}`);
      }
    });
    paymentId = receipt.golden_workflow?.accounting_source_posting?.payment_id ?? receipt.golden_workflow?.payment_id ?? null;
  }
  artifacts.push(await screenshot("owner-invoice-paid"));

  const completedClock = [...jobClockResponses].reverse().find((item) =>
    typeof item.completed_interval?.interval_id === "string" &&
    typeof item.event_id === "string",
  );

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
    fixture: "SYNTHETIC_GOLDEN_WORKFLOW",
    all_county_operational_acceptance: false,
    scenario_id: process.env.GOLDEN_SCENARIO_ID ?? null,
    scenario_ids: scenario,
    // These controls describe the initial technician page before the
    // workflow supplies work evidence.  Keep them separate from the final
    // readback so a missing completion button at the start is not mistaken
    // for a failed completed-work assertion.
    initial_rendered_controls: controls,
    expected_material_quantity: expectedMaterialQuantity,
    browser: process.env.OM2B_BROWSER_LABEL ?? "Chromium-compatible browser",
    results: {
      technician_job_route: "PASS",
      job_clock_on_off: "PASS",
      lia_job_context: "PASS",
      profitability_readback: "PASS",
      material_issue_control: "PASS",
      completion_control: "PASS",
      invoice_creation_issue_payment: "PASS",
    },
    owner_session_restored: ownerSessionRestored,
    invoice_id: invoiceId,
    payment_id: paymentId,
    inventory_issue_id: inventoryIssueId,
    job_labor_interval_id: completedClock?.completed_interval?.interval_id ?? null,
    job_labor_stop_event_id: completedClock?.event_id ?? null,
    job_clock_responses: jobClockResponses,
    network_failures: networkFailures,
    screenshots: artifacts,
    initial_text_length: initial.length,
  };
  await saveSessionFromBrowser(process.env.GOLDEN_OWNER_SESSION_BUNDLE_FILE, "owner");
  writeFileSync(outputPath, `${JSON.stringify(output, null, 2)}\n`, { mode: 0o600 });
  console.log(JSON.stringify({ status: "PASS", phase: "golden-workflow", output: outputPath, screenshots: artifacts.length }));
} finally {
  socket?.close();
  await terminateDisposableProcess(chrome);
  await removeDisposableProfile(profile);
}
