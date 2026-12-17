#!/usr/bin/env node
// Complete rendered employee onboarding qualification in one disposable tenant.
// This is an operational acceptance probe: no payroll run, payment, filing, or
// deployment is performed. Protected credentials and invitation tokens remain
// process-local and are never written to the receipt.

import { createHash, randomUUID } from "node:crypto";
import { chmodSync, lstatSync, mkdirSync, mkdtempSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawn } from "node:child_process";
import { assertBrowserRunning, attachDiagnostics, chromiumLaunchArgs, chromiumSpawnOptions, removeDisposableProfile, reserveDebugPort, resolveBrowserExecutable, terminateDisposableProcess } from "./browser-launch.mjs";

const [baseUrl, credentialsPath, acceptanceReceiptPath, outputPath] = process.argv.slice(2);
if (!baseUrl || !credentialsPath || !acceptanceReceiptPath || !outputPath) {
  throw new Error("usage: node employee-onboarding-browser.mjs BASE_URL CREDENTIALS ACCEPTANCE_RECEIPT OUTPUT");
}
if (lstatSync(credentialsPath).isSymbolicLink() || (statSync(credentialsPath).mode & 0o077) !== 0) {
  throw new Error("credential file must be a private mode-0600 file");
}
const credentials = JSON.parse(readFileSync(credentialsPath, "utf8"));
const acceptance = JSON.parse(readFileSync(acceptanceReceiptPath, "utf8"));
const servingSha = process.env.OM2B_SERVING_SHA;
if (!/^[0-9a-f]{40}$/.test(servingSha ?? "")) throw new Error("OM2B_SERVING_SHA must be an exact lowercase Git SHA");
if (!acceptance.company_id || !acceptance.branch_id) throw new Error("application acceptance receipt lacks tenant scope");

const employeePassword = `Employee-Onboarding-${randomUUID()}!Aa9`;
const unique = randomUUID().slice(0, 8);
const employeeNames = { first: "Acceptance", last: `Employee${unique}`, display: `Acceptance Employee${unique}` };
const employeeEmail = `acceptance.employee.${unique}@example.invalid`;
const artifactDirectory = `${outputPath}.artifacts`;
mkdirSync(artifactDirectory, { recursive: true, mode: 0o700 });
chmodSync(artifactDirectory, 0o700);
const profile = mkdtempSync(join(tmpdir(), "twelvehats-employee-onboarding-"));
const debuggingPort = await reserveDebugPort();
const chrome = spawn(resolveBrowserExecutable(), chromiumLaunchArgs({ debuggingPort, profile }), chromiumSpawnOptions());
const browserDiagnostics = attachDiagnostics(chrome);
const delay = (milliseconds) => new Promise((resolve) => setTimeout(resolve, milliseconds));
async function eventually(callback, timeout = 25_000) {
  const deadline = Date.now() + timeout;
  let lastError;
  while (Date.now() < deadline) {
    try { return await callback(); } catch (error) { lastError = error; await delay(200); }
  }
  throw lastError ?? new Error("browser condition timed out");
}

const companyId = String(acceptance.company_id);
const branchId = String(acceptance.branch_id);
let ownerToken;
let employeeToken;
let employeeId;
let onboardingId;
let onboardingResponse;
let activationToken;
let payPeriod;
let payrollApproverToken;
const apiChecks = [];

async function api(method, path, token, body, expected = [200], extraHeaders = {}) {
  const headers = { Accept: "application/json", "Content-Type": "application/json", ...extraHeaders };
  if (token) headers.Authorization = `Bearer ${token}`;
  headers["X-Company-ID"] = companyId;
  headers["X-Branch-ID"] = branchId;
  const response = await fetch(new URL(path, baseUrl), { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  let value = {};
  try { value = await response.json(); } catch { value = {}; }
  if (!expected.includes(response.status)) {
    const diagnostic = typeof value === "object" && value !== null ? JSON.stringify(value).slice(0, 500) : String(value).slice(0, 500);
    throw new Error(`${method} ${path} returned ${response.status}; expected ${expected.join(",")}; response=${diagnostic}`);
  }
  return { status: response.status, value };
}
async function login(email, password) {
  const result = await api("POST", "/api/v1/auth/login", undefined, { email, password, device_label: "Employee onboarding qualification" }, [200]);
  return result.value.access_token;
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
  return { path, bytes: bytes.length, sha256: createHash("sha256").update(bytes).digest("hex") };
}
async function navigate(path, expected = [], name = path.replaceAll("/", "-") || "home") {
  const target = new URL(path, baseUrl);
  await command("Page.navigate", { url: target.toString() });
  await eventually(async () => {
    const current = await evaluate("location.pathname + location.search");
    if (current !== target.pathname + target.search) throw new Error(`route has not committed: ${current}`);
  });
  await eventually(async () => { if (await evaluate("document.readyState") !== "complete") throw new Error("document is not ready"); });
  const text = await eventually(async () => {
    const value = await bodyText();
    const missing = expected.filter((item) => !value.includes(item));
    if (missing.length) throw new Error(`${name} missing rendered text: ${missing.join(", ")}`);
    return value;
  });
  const receiptPath = path.replace(/([?&]token=)[^&]+/g, "$1[REDACTED]");
  return { path: receiptPath, rendered_path: await evaluate("location.pathname"), text_length: text.length, screenshot: await screenshot(name) };
}
async function setInput(label, value) {
  await evaluate(`(() => {
    const wanted = ${JSON.stringify(label)};
    const labels = [...document.querySelectorAll('label')];
    const container = labels.find((item) => item.innerText.trim().startsWith(wanted));
    const element = container?.querySelector('input, select');
    if (!element) throw new Error('field not found: ' + wanted);
    const proto = element instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
    setter.call(element, ${JSON.stringify(value)});
    element.dispatchEvent(new Event('input', { bubbles: true }));
    element.dispatchEvent(new Event('change', { bubbles: true }));
  })()`);
}
async function setSelector(selector, value) {
  await evaluate(`(() => {
    const element = document.querySelector(${JSON.stringify(selector)});
    if (!element) throw new Error('field not found: ' + ${JSON.stringify(selector)});
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    setter.call(element, ${JSON.stringify(value)});
    element.dispatchEvent(new Event('input', { bubbles: true }));
    element.dispatchEvent(new Event('change', { bubbles: true }));
  })()`);
}
async function clickText(text) {
  await eventually(async () => {
    const result = await evaluate(`(() => {
      const wanted = ${JSON.stringify(text)};
      const element = [...document.querySelectorAll('button, label')].find((item) => item.innerText.trim() === wanted || item.innerText.includes(wanted));
      if (!element) return { ok: false, reason: 'not found' };
      const control = element.matches('button') ? element : element.querySelector('input') || element;
      if (control.disabled) return { ok: false, reason: 'disabled' };
      control.click(); return { ok: true };
    })()`);
    if (!result?.ok) throw new Error(`${text}: ${result?.reason ?? "not clickable"}`);
  });
}
async function loginInBrowser(email, password) {
  await navigate("/login", ["Sign in"], "employee-login");
  await evaluate(`(() => {
    const set = (selector, value) => { const element = document.querySelector(selector); const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set; setter.call(element, value); element.dispatchEvent(new Event('input', { bubbles: true })); };
    set('#login-email', ${JSON.stringify(email)}); set('#login-password', ${JSON.stringify(password)}); document.querySelector('form').requestSubmit();
  })()`);
  await eventually(async () => { if ((await evaluate("location.pathname")) === "/login") throw new Error("browser login has not completed"); });
}

function record(name, status, detail = {}) { apiChecks.push({ name, status, ...detail }); }

try {
  ownerToken = await login(credentials.email, credentials.password);
  const roles = await api("GET", "/api/v1/company-admin/roles", ownerToken, undefined, [200]);
  const roleRows = Array.isArray(roles.value) ? roles.value : [];
  const roleId = (code) => roleRows.find((item) => item.code === code)?.id;
  const technicianRole = roleId("TECHNICIAN");
  const mobileRole = roleId("ACP_EMPLOYEE_MOBILE");
  if (!technicianRole || !mobileRole) throw new Error("canonical employee roles are unavailable");
  const permissions = await api("GET", "/api/v1/company-admin/permissions", ownerToken, undefined, [200]);
  const permissionRows = Array.isArray(permissions.value) ? permissions.value : [];
  const permissionId = (code) => permissionRows.find((item) => item.code === code)?.id;
  const payrollApprovalCodes = ["COMPANY_PAYROLL_POLICY_APPROVE", "COMPANY_PAYROLL_COMPENSATION_APPROVE", "COMPANY_PAYROLL_TAX_AUTHORITY_APPROVE", "COMPANY_PAYROLL_DEDUCTION_AUTHORITY_APPROVE"];
  const payrollApprovalIds = payrollApprovalCodes.map((code) => permissionId(code));
  if (payrollApprovalIds.some((id) => !id)) throw new Error("payroll approval permissions are unavailable");
  const payrollApproverEmail = `acceptance.payroll.approver.${unique}@example.invalid`;
  const payrollApproverPassword = `Payroll-Approver-${randomUUID()}!Aa9`;
  await api("POST", "/api/v1/identity-onboarding", ownerToken, {
    request_key: `payroll-approver-${randomUUID()}`, branch_id: branchId, first_name: "Acceptance", last_name: `PayrollApprover${unique}`,
    display_name: `Acceptance Payroll Approver${unique}`, employee_type: "employee", employee_number_prefix: "EMP-", employee_number_width: 4,
    role_ids: [], additional_permission_ids: payrollApprovalIds, login_email: payrollApproverEmail,
    admin_password: payrollApproverPassword, require_password_change: false,
  }, [201]);
  payrollApproverToken = await login(payrollApproverEmail, payrollApproverPassword);
  const approverContext = await api("GET", "/api/v1/authorization/context", payrollApproverToken, undefined, [200]);
  const approverPermissions = Array.isArray(approverContext.value?.permission_codes) ? approverContext.value.permission_codes : [];
  if (approverPermissions.includes("COMPANY_PAYROLL_PAYMENT_EXECUTION_AUTHORIZE") || approverPermissions.includes("COMPANY_PAYROLL_REMITTANCE_EXECUTE")) throw new Error("disposable payroll approver received prohibited execution authority");
  record("payroll_approver_permission_boundary", "PASS", { prohibited_execution_permissions: false });

  const target = await eventually(async () => {
    assertBrowserRunning(chrome, browserDiagnostics);
    const response = await fetch(`http://127.0.0.1:${debuggingPort}/json/list`);
    const page = (await response.json()).find((item) => item.type === "page");
    if (!page?.webSocketDebuggerUrl) throw new Error("Chrome page target unavailable");
    return page;
  });
  socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.addEventListener("open", resolve, { once: true }); socket.addEventListener("error", reject, { once: true }); });
  socket.addEventListener("message", (event) => {
    const message = JSON.parse(event.data);
    if (message.method === "Network.responseReceived") {
      const response = message.params?.response;
      if (response?.url?.includes("/api/v1/identity-onboarding") && response.requestHeaders === undefined) {
        void command("Network.getResponseBody", { requestId: message.params.requestId }).then((value) => {
          try {
            const parsed = JSON.parse(value.body);
            if (new URL(response.url).pathname === "/api/v1/identity-onboarding") onboardingResponse = { ...parsed, __status: response.status };
          } catch { /* response may be opaque or already consumed */ }
        }).catch(() => undefined);
      }
    }
    if (!message.id || !pending.has(message.id)) return;
    const waiter = pending.get(message.id); pending.delete(message.id);
    if (message.error) waiter.reject(new Error(message.error.message)); else waiter.resolve(message.result);
  });
  await command("Page.enable"); await command("Runtime.enable"); await command("Network.enable");
  await command("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });

  await loginInBrowser(credentials.email, credentials.password);
  const renderedRoutes = [];
  renderedRoutes.push(await navigate("/administration/identity-onboarding", ["Workforce / Add Employee", "Add Employee"], "employee-create"));
  await setInput("First name", employeeNames.first);
  await setInput("Last name", employeeNames.last);
  await setInput("Email", employeeEmail);
  await clickText("Send an activation invitation instead of setting a temporary password");
  await clickText("Create Employee & Send Invite");
  await eventually(async () => { if (!(await bodyText()).includes("Employee created and invited")) throw new Error(`invitation create result did not render (${JSON.stringify(onboardingResponse ?? {})})`); });
  await eventually(async () => { if (!onboardingResponse?.employee_id) throw new Error(`onboarding response was not observed (${JSON.stringify(onboardingResponse ?? {})})`); });
  employeeId = onboardingResponse.employee_id;
  onboardingId = onboardingResponse.id;
  record("rendered_employee_creation", "PASS", { employee_id: employeeId });

  const delivery = await api("GET", `/api/v1/identity-onboarding/${onboardingId}/delivery`, ownerToken, undefined, [200]);
  record("invitation_and_delivery_persistence", delivery.value?.invitation_status === "pending" ? "PASS" : "FAIL", { invitation_status: delivery.value?.invitation_status, delivery_status: delivery.value?.delivery_status });
  const detail = await api("GET", `/api/v1/workforce/employees/${employeeId}`, ownerToken, undefined, [200]);
  if (detail.value.employee_number === undefined || detail.value.home_branch_id !== branchId || detail.value.employee_status !== "active") throw new Error("employee number, branch, or active status did not persist");
  record("employee_number_branch_and_active_status", "PASS", { employee_number_present: Boolean(detail.value.employee_number), branch_match: detail.value.home_branch_id === branchId });

  const duplicate = await api("POST", "/api/v1/identity-onboarding", ownerToken, {
    request_key: `duplicate-${randomUUID()}`, branch_id: branchId, first_name: employeeNames.first, last_name: employeeNames.last,
    display_name: employeeNames.display, employee_type: "employee", employee_number_prefix: "EMP-", employee_number_width: 4,
    role_ids: [technicianRole, mobileRole], additional_permission_ids: [], login_email: employeeEmail, require_password_change: false,
  }, [409]);
  record("duplicate_identity_prevention", duplicate.status === 409 ? "PASS" : "FAIL", { status_code: duplicate.status });

  const employeeView = await api("GET", `/api/v1/workforce/administration/employees/${employeeId}`, ownerToken, undefined, [200]);
  const assignedRoleCodes = Array.isArray(employeeView.value.role_codes) ? employeeView.value.role_codes : [];
  if (employeeView.value.home_branch_id !== branchId || !assignedRoleCodes.includes("TECHNICIAN") || !assignedRoleCodes.includes("ACP_EMPLOYEE_MOBILE")) throw new Error("employee role or branch assignment did not persist");
  record("role_and_branch_persistence", "PASS", { branch_match: true, technician_role: true, mobile_role: true });
  activationToken = (await api("POST", `/api/v1/identity-onboarding/${onboardingId}/owner-claim`, ownerToken, undefined, [200])).value.activation_token;
  if (!activationToken) throw new Error("owner claim did not return a protected activation token");
  renderedRoutes.push(await navigate(`/activate?token=${encodeURIComponent(activationToken)}`, ["Activate your ACP account", "Create the password only you will use"], "employee-activation"));
  await setSelector("#activation-password", employeePassword);
  await setSelector("#activation-password-confirmation", employeePassword);
  await clickText("Activate account");
  await eventually(async () => { if (!(await bodyText()).includes("Your account is activated")) throw new Error("activation result did not render"); });
  record("password_creation_and_activation", "PASS");
  const replay = await api("POST", "/api/v1/identity-onboarding/activate/complete", undefined, { token: activationToken, password: employeePassword }, [409]);
  record("single_use_activation_replay_prevention", replay.status === 409 ? "PASS" : "FAIL", { status_code: replay.status });

  employeeToken = await login(employeeEmail, employeePassword);
  const agreement = await api("GET", "/api/v1/access-agreements/current", employeeToken, undefined, [200]);
  if (agreement.value.required !== false) throw new Error("FIELD_TECH employee was unexpectedly routed into an applicable agreement lane");
  record("applicable_nda_evaluation", "PASS", { required: false, accepted: false, reason: "FIELD_TECH profile is not Sales Demo; NDA not applicable" });
  const employeeMyDayApi = await api("GET", "/api/v1/employee-operations/me/day", employeeToken, undefined, [200]);
  record("employee_my_day_api_access", employeeMyDayApi.status === 200 ? "PASS" : "FAIL");
  const employeeState = await api("GET", "/api/v1/timekeeping/me/state", employeeToken, undefined, [200]);
  record("employee_timeclock_read_access", employeeState.status === 200 ? "PASS" : "FAIL");
  const periods = await api("GET", "/api/v1/timekeeping/pay-periods?limit=52", ownerToken, undefined, [200]);
  if (Array.isArray(periods.value)) payPeriod = periods.value.find((item) => String(item.period_start) <= new Date().toISOString().slice(0, 10) && new Date().toISOString().slice(0, 10) <= String(item.period_end));
  if (!payPeriod) {
    payPeriod = (await api("POST", "/api/v1/timekeeping/admin/pay-periods", ownerToken, {
      pay_frequency: "weekly", period_start: new Date(Date.now() - 6 * 86400000).toISOString().slice(0, 10), period_end: new Date().toISOString().slice(0, 10),
      processing_date: new Date(Date.now() + 86400000).toISOString().slice(0, 10), payday: new Date(Date.now() + 7 * 86400000).toISOString().slice(0, 10),
    }, [201], { "Idempotency-Key": `employee-onboarding-period-${randomUUID()}` })).value;
  }
  const punchSuffix = randomUUID();
  await api("POST", "/api/v1/timekeeping/me/punches", employeeToken, { action: "clock_in", device_reference: "employee-onboarding-qualification" }, [200], { "Idempotency-Key": `employee-onboarding-in-${punchSuffix}` });
  await api("POST", "/api/v1/timekeeping/me/punches", employeeToken, { action: "clock_out", device_reference: "employee-onboarding-qualification" }, [200], { "Idempotency-Key": `employee-onboarding-out-${punchSuffix}` });
  record("employee_timeclock_punch_persistence", "PASS");
  const manualTime = await api("POST", "/api/v1/timekeeping/entries/manual", ownerToken, {
    employee_id: employeeId, work_date: String(payPeriod.period_start), timezone: "America/New_York", approved_duration_minutes: 480,
    reason: "Employee onboarding operational acceptance payroll time evidence",
  }, [200, 201], { "Idempotency-Key": `employee-onboarding-payroll-time-${randomUUID()}` });
  let revisionId = manualTime.value.revision_id;
  if (!revisionId) throw new Error("manual payroll time entry omitted revision identity");
  for (const action of ["submit", "approve"]) {
    revisionId = (await api("POST", `/api/v1/timekeeping/entries/${revisionId}/${action}`, ownerToken, undefined, [200])).value.revision_id;
  }
  await api("POST", `/api/v1/timekeeping/pay-periods/${payPeriod.id}/employees/${employeeId}/payroll-time-input`, ownerToken, undefined, [200]);
  record("approved_payroll_time_evidence", "PASS", { pay_period_id: payPeriod.id });

  await evaluate("sessionStorage.clear(); location.href='/login'");
  await eventually(async () => { if ((await evaluate("location.pathname")) !== "/login") throw new Error("employee session reset did not reach login"); });
  await loginInBrowser(employeeEmail, employeePassword);
  await command("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  renderedRoutes.push(await navigate("/technician", ["My day"], "employee-mobile-my-day"));
  renderedRoutes.push(await navigate("/workday", ["My time clock"], "employee-mobile-timeclock"));
  record("authenticated_mobile_access", "PASS", { viewport: "390x844" });

  const effectiveStart = String(payPeriod.period_start);
  const policyState = await api("GET", "/api/v1/payroll/operator/policy", ownerToken, undefined, [200, 404]);
  if (policyState.status === 200 && !policyState.value.configured) {
    const existingDraft = Array.isArray(policyState.value.drafts) ? policyState.value.drafts.find((item) => item?.id) : null;
    const draft = existingDraft ?? (await api("POST", "/api/v1/payroll/operator/policy/draft", ownerToken, {
      policy_version: 1, effective_start: effectiveStart, pay_frequency: "weekly", schedule_definition_id: "office.weekly.v1", schedule_version: 1,
      regular_earning_categories: ["regular_wages"], overtime: { weekly_threshold_minutes: 2400, daily_threshold_minutes: null, multiplier: "1.5", double_time_threshold_minutes: null, double_time_multiplier: null, workweek_start_day: 5, workweek_start_time: "00:00", included_earning_categories: ["regular_wages"], excluded_earning_categories: [] },
      break_treatment: "recorded_only", salaried_time_requirement: "not_required", pre_finalization_correction_treatment: "review_and_recalculate", post_finalization_adjustment_treatment: "separate_adjustment", post_payment_adjustment_treatment: "separate_correction", cutoff_rule: "end_of_period", required_time_approvals: 1, compensation_authority_required: true, audit_reason: "Employee onboarding operational acceptance payroll policy",
    }, [200, 201])).value;
    await api("POST", `/api/v1/payroll/operator/policy/${draft.id}/approve`, payrollApproverToken, undefined, [200]);
  }
  const compensation = await api("POST", `/api/v1/payroll/setup/employees/${employeeId}/compensations`, ownerToken, {
    effective_start: effectiveStart, compensation_type: "hourly", hourly_rate: "25.00", additional_earning_types: [], audit_reason: "Employee onboarding operational acceptance compensation",
  }, [201]);
  const employeeCompensationApproval = await api("POST", `/api/v1/payroll/setup/compensations/${compensation.value.id}/approve`, employeeToken, undefined, [403]);
  record("employee_payroll_permission_boundary", employeeCompensationApproval.status === 403 ? "PASS" : "FAIL", { status_code: employeeCompensationApproval.status });
  await api("POST", `/api/v1/payroll/setup/compensations/${compensation.value.id}/approve`, payrollApproverToken, undefined, [200]);
  const protectedValues = { filing_status: "single_or_married_filing_separately", step_2_checked: false, step_3_credits: "0", step_4a_other_income: "0", step_4b_deductions: "0", step_4c_extra_withholding: "0", social_security_wages_ytd: "0", medicare_wages_ytd: "0" };
  for (const authorityKey of ["federal_income_tax", "social_security_employee", "medicare_employee"]) {
    const input = await api("POST", `/api/v1/payroll/setup/employees/${employeeId}/inputs`, ownerToken, {
      domain: "tax", authority_key: authorityKey, applicability: "required", effective_start: effectiveStart, jurisdiction_reference: "US-FL", calculation_basis: "employee-onboarding-qualification", public_parameters: {}, protected_values: protectedValues, audit_reason: "Employee onboarding operational acceptance tax authority",
    }, [201]);
    await api("POST", `/api/v1/payroll/setup/inputs/${input.value.id}/approve`, payrollApproverToken, undefined, [200]);
  }
  const setupAuthorities = [
    ["w4_filing_status", "tax", "single_or_married_filing_separately", true], ["w4_step_2", "tax", false, true], ["w4_step_3", "tax", "0", true], ["w4_step_4a", "tax", "0", true], ["w4_step_4b", "tax", "0", true], ["w4_step_4c", "tax", "0", true],
    ["work_jurisdiction", "tax", "US-FL", false], ["residence_jurisdiction", "tax", "US-FL", false], ["unemployment_workforce_jurisdiction", "tax", "US-FL", false],
    ["deduction_configuration", "deduction", null, false, true], ["deduction_tax_treatment", "deduction", null, false, true], ["deduction_effective_date", "deduction", null, false, true], ["deduction_limits", "deduction", null, false, true],
    ["social_security_wages_ytd", "tax", "0", true], ["social_security_tax_ytd", "tax", "0", true], ["social_security_applicability", "tax", "applicable", false], ["medicare_wages_ytd", "tax", "0", true], ["medicare_tax_ytd", "tax", "0", true], ["medicare_applicability", "tax", "applicable", false], ["additional_medicare_prerequisites", "tax", null, false, true], ["federal_withholding_ytd", "tax", "0", true], ["prior_payroll_coverage", "tax", "none", false],
  ];
  for (const [authorityKey, domain, value, protectedValue, notApplicable] of setupAuthorities) {
    const input = await api("POST", `/api/v1/payroll/setup/employees/${employeeId}/inputs`, ownerToken, {
      domain, authority_key: authorityKey, applicability: notApplicable ? "not_applicable" : "required", effective_start: effectiveStart,
      jurisdiction_reference: "US-FL", calculation_basis: "employee-onboarding-qualification", public_parameters: protectedValue || notApplicable ? {} : { [authorityKey]: value },
      protected_values: protectedValue ? { value } : undefined, audit_reason: "Employee onboarding operational acceptance setup authority",
    }, [201]);
    await api("POST", `/api/v1/payroll/setup/inputs/${input.value.id}/approve`, payrollApproverToken, undefined, [200]);
  }
  record("payroll_setup_authority_persistence", "PASS", { authority_count: setupAuthorities.length + 3 });
  const readinessPath = `/api/v1/payroll/setup/employees/${employeeId}/readiness?pay_period_id=${payPeriod.id}`;
  const readiness = await api("GET", readinessPath, ownerToken, undefined, [200]);
  if (readiness.value.status !== "READY_FOR_PAYROLL") throw new Error(`employee payroll readiness is ${readiness.value.status}: ${(readiness.value.exact_blockers || []).join(",")}`);
  record("compensation_and_payroll_eligibility", "PASS", { pay_period_id: payPeriod.id, readiness: readiness.value.status, approved_by_separate_actor: true });

  const deniedOnboarding = await api("POST", "/api/v1/identity-onboarding", employeeToken, {
    request_key: `employee-denied-${randomUUID()}`, branch_id: branchId, first_name: "Denied", last_name: "Attempt", display_name: "Denied Attempt", employee_type: "employee", employee_number_prefix: "EMP-", employee_number_width: 4, role_ids: [technicianRole, mobileRole], additional_permission_ids: [], login_email: `denied.${unique}@example.invalid`, require_password_change: false,
  }, [403]);
  record("employee_permission_boundary", deniedOnboarding.status === 403 ? "PASS" : "FAIL", { status_code: deniedOnboarding.status });

  await command("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
  await evaluate("sessionStorage.clear(); location.href='/login'");
  await eventually(async () => { if ((await evaluate("location.pathname")) !== "/login") throw new Error("owner session reset did not reach login"); });
  await loginInBrowser(credentials.email, credentials.password);
  renderedRoutes.push(await navigate(`/payroll?employee=${employeeId}&period=${payPeriod.id}`, ["Employee Payroll setup", "READY_FOR_PAYROLL"], "employee-payroll-readiness"));
  const checks = apiChecks.every((item) => item.status === "PASS");
  const receipt = { schema: "twelvehats.employee-onboarding-browser-qualification.v1", contract: "employee-onboarding-complete/v1", serving_sha: servingSha, fixture: "SYNTHETIC_DISPOSABLE_EMPLOYEE", authenticated: true, employee: { id: employeeId, employee_number_present: Boolean(detail.value.employee_number), branch_id: branchId }, rendered_routes: renderedRoutes, checks: apiChecks, no_financial_execution: true, nda: { required: false, accepted: false, explanation: "FIELD_TECH profile; Sales Demo agreement does not apply" }, status: checks ? "PASS" : "FAIL" };
  mkdirSync(join(outputPath, ".."), { recursive: true, mode: 0o700 });
  writeFileSync(outputPath, `${JSON.stringify(receipt, null, 2)}\n`, { mode: 0o600 });
  if (!checks) throw new Error("one or more employee onboarding checks did not pass");
} catch (error) {
  const receipt = { schema: "twelvehats.employee-onboarding-browser-qualification.v1", contract: "employee-onboarding-complete/v1", serving_sha: servingSha, fixture: "SYNTHETIC_DISPOSABLE_EMPLOYEE", authenticated: Boolean(ownerToken), checks: apiChecks, no_financial_execution: true, status: "FAIL", error: error instanceof Error ? error.message : String(error) };
  mkdirSync(join(outputPath, ".."), { recursive: true, mode: 0o700 });
  writeFileSync(outputPath, `${JSON.stringify(receipt, null, 2)}\n`, { mode: 0o600 });
  process.exitCode = 1;
} finally {
  socket?.close();
  await terminateDisposableProcess(chrome);
  await removeDisposableProfile(profile);
}
