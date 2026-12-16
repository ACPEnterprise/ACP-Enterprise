const { chromium } = require("playwright");
const { chmodSync, existsSync, readFileSync, statSync, writeFileSync } = require("node:fs");

const [baseUrl, ownerPath, technicianPath, receiptPath, outputPath, phase = "initial"] = process.argv.slice(2);
if (!baseUrl || !ownerPath || !technicianPath || !receiptPath || !outputPath) {
  throw new Error("usage: node csr-dispatch-browser-mutation.cjs BASE_URL OWNER TECHNICIAN RECEIPT OUTPUT [PHASE]");
}

const owner = JSON.parse(readFileSync(ownerPath, "utf8"));
const technician = JSON.parse(readFileSync(technicianPath, "utf8"));
const receipt = JSON.parse(readFileSync(receiptPath, "utf8"));
const scenarioDimensions = receipt.scenario_dimensions ?? {};
const governedPriceBookServiceItemId = receipt.price_book_fixture?.service_item_id ?? null;
const materialQuantity = {
  on_hand: 2,
  partial_stock: 1,
  purchase_required: 3,
}[scenarioDimensions.inventory] ?? 2;

function sessionBundlePath(label) {
  return label === "owner"
    ? process.env.GOLDEN_OWNER_SESSION_BUNDLE_FILE
    : process.env.GOLDEN_TECHNICIAN_SESSION_BUNDLE_FILE;
}

function requirePrivateSessionBundle(path, label) {
  if (!existsSync(path)) return null;
  if ((statSync(path).mode & 0o077) !== 0) throw new Error(`${label} session bundle must be mode 0600`);
  const bundle = JSON.parse(readFileSync(path, "utf8"));
  if (typeof bundle.refresh_token !== "string" || !bundle.refresh_token) {
    throw new Error(`${label} session bundle lacks a refresh token`);
  }
  return bundle;
}

async function persistSessionFromBrowser(page, path, label) {
  if (!path) return;
  const refreshed = await page.evaluate(async () => {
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
  });
  if (!refreshed?.ok) throw new Error(`${label} session rotation failed: ${refreshed?.reason ?? "unknown error"}`);
  const current = JSON.parse(readFileSync(path, "utf8"));
  writeFileSync(path, `${JSON.stringify({ ...current, refresh_token: refreshed.refresh_token }, null, 2)}\n`, { mode: 0o600 });
  chmodSync(path, 0o600);
}

async function saveSessionFromBrowser(page, path, label) {
  if (!path) return;
  const token = await page.evaluate(() => window.sessionStorage.getItem("acp.auth.refresh-token"));
  if (typeof token !== "string" || !token) throw new Error(`${label} browser refresh token is unavailable`);
  const current = existsSync(path) ? JSON.parse(readFileSync(path, "utf8")) : {};
  writeFileSync(path, `${JSON.stringify({ ...current, refresh_token: token }, null, 2)}\n`, { mode: 0o600 });
  chmodSync(path, 0o600);
}

async function login(page, credentials, label) {
  const sessionPath = sessionBundlePath(label);
  const sessionBundle = sessionPath && requirePrivateSessionBundle(sessionPath, label);
  if (sessionBundle) {
    await page.goto(`${baseUrl}/login`);
    await page.evaluate((token) => window.sessionStorage.setItem("acp.auth.refresh-token", token), sessionBundle.refresh_token);
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForURL((url) => url.pathname !== "/login");
    await new Promise((resolve) => setTimeout(resolve, 500));
    await saveSessionFromBrowser(page, sessionPath, label);
    return;
  }
  await page.goto(`${baseUrl}/login`);
  await page.getByLabel("Email address").fill(credentials.email);
  await page.locator("#login-password").fill(credentials.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.waitForURL((url) => url.pathname !== "/login");
  if (sessionPath) {
    const token = await page.evaluate(() => window.sessionStorage.getItem("acp.auth.refresh-token"));
    if (!token) throw new Error(`${label} login did not establish a browser refresh token`);
    writeFileSync(sessionPath, `${JSON.stringify({ refresh_token: token }, null, 2)}\n`, { mode: 0o600 });
    chmodSync(sessionPath, 0o600);
    await persistSessionFromBrowser(page, sessionPath, label);
  }
}

async function assertOwnerReadback(page, state) {
  await page.goto(`${baseUrl}/customers/${state.customerId}`);
  await page.getByText(state.customerName, { exact: false }).first().waitFor();
  await page.getByText("Service locations", { exact: false }).first().waitFor();
  await page.goto(`${baseUrl}/jobs/${state.jobId}`);
  await page.getByText(state.problem, { exact: false }).first().waitFor();
  await page.getByText(state.appointmentNumber, { exact: false }).first().waitFor();
}

async function assertTechnicianReadback(browser, state) {
  const context = await browser.newContext({ timezoneId: "America/New_York" });
  const page = await context.newPage();
  await login(page, technician, "technician");
  await page.goto(`${baseUrl}/technician`);
  await page.getByText(state.customerName, { exact: false }).first().waitFor();
  await page.getByText(state.appointmentNumber, { exact: false }).first().waitFor();
  await context.close();
}

(async () => {
  const { chromiumCredentialIsolationArgs, resolveBrowserExecutable } = await import("./browser-launch.mjs");
  const launchArgs = ["--no-sandbox", ...chromiumCredentialIsolationArgs()];
  const diagnostics = [];
  const dispatchBoardResponses = [];
  const eligibleTechnicianResponses = [];
  const pageErrors = [];
  const redactDiagnostic = (value) => String(value)
    .replace(/Bearer\s+[^\s]+/gi, "Bearer [REDACTED]")
    .replace(/([?&](?:password|token|secret|authorization)=)[^&\s]+/gi, "$1[REDACTED]");
  const logger = {
    isEnabled: () => true,
    log: (_name, severity, message) => {
      const text = message instanceof Error ? message.message : message;
      diagnostics.push(`${severity}: ${redactDiagnostic(text)}`.slice(0, 1000));
      if (diagnostics.length > 20) diagnostics.shift();
    },
  };
  const launchOptions = {
    headless: true,
    args: launchArgs,
    executablePath: resolveBrowserExecutable(),
    logger,
  };
  // Playwright owns this browser through its private pipe transport; do not
  // open a TCP DevTools listener for the disposable session.
  let browser;
  try {
    browser = await chromium.launch(launchOptions);
  } catch (error) {
    throw new Error(`disposable Chromium launch failed: ${redactDiagnostic(error?.message ?? error)}${diagnostics.length ? `; diagnostics: ${diagnostics.join(" | ")}` : ""}`, { cause: error });
  }
  let disconnected = false;
  browser.on("disconnected", () => {
    disconnected = true;
    diagnostics.push("browser disconnected before qualification completed");
  });
  try {
    if (phase === "readback") {
      const state = JSON.parse(readFileSync(outputPath, "utf8"));
      const context = await browser.newContext({ timezoneId: "America/New_York" });
      const page = await context.newPage();
      await login(page, owner, "owner");
      await assertOwnerReadback(page, state);
      await context.close();
      await assertTechnicianReadback(browser, state);
      if (disconnected) throw new Error("browser disconnected before persistence readback completed");
      console.log(JSON.stringify({ status: "PASS", phase: "browser-persistence-readback", diagnostics: diagnostics.length }));
      return;
    }

    const suffix = Date.now().toString(36);
    const customerName = `Browser Qualification ${suffix}`;
    const problem = `Browser-created service request ${suffix}`;
    const context = await browser.newContext({
      viewport: { width: 1440, height: 1000 },
      timezoneId: "America/New_York",
    });
    // Synthetic campaign teardown must not revoke the reusable session bundle
    // while a child browser is being disposed. Authentication, authorization,
    // tenant isolation, invalid-login, and session-revocation checks still run
    // in dedicated qualification cases; this narrow route is only for the
    // campaign's credential-custody handoff between child processes.
    if (process.env.GOLDEN_OWNER_SESSION_BUNDLE_FILE) {
      await context.route("**/api/v1/auth/logout", (route) => route.abort());
    }
    const page = await context.newPage();
    page.on("pageerror", (error) => {
      pageErrors.push(redactDiagnostic(error?.message ?? error));
      if (pageErrors.length > 8) pageErrors.shift();
    });
    page.on("response", async (response) => {
      if (response.url().includes("/api/v1/dispatch/appointments/") && response.url().includes("/eligible-technicians")) {
        const record = { url: response.url(), status: response.status(), body: null };
        try {
          const payload = await response.json();
          record.body = Array.isArray(payload)
            ? payload.map((item) => ({
              display_name: item?.display_name,
              eligible: item?.eligible,
              reasons: Array.isArray(item?.reasons) ? item.reasons : null,
              decision: item?.decision,
            }))
            : {
              detail: payload?.detail,
              error: payload?.error,
              keys: payload && typeof payload === "object" ? Object.keys(payload).slice(0, 20) : null,
            };
        } catch {
          record.body = "[non-JSON response]";
        }
        eligibleTechnicianResponses.push(record);
        if (eligibleTechnicianResponses.length > 8) eligibleTechnicianResponses.shift();
        return;
      }
      if (!response.url().includes("/api/v1/dispatch/board")) return;
      const record = { url: response.url(), status: response.status(), body: null };
      try {
        const payload = await response.json();
        record.body = {
          total_count: payload?.total_count,
          items: Array.isArray(payload?.items)
            ? payload.items.map((item) => ({
              appointment_number: item.appointment_number,
              appointment_id: item.appointment_id,
              branch_id: item.branch_id,
              status: item.status,
              window_start_at: item.window_start_at,
              window_end_at: item.window_end_at,
            }))
            : null,
        };
      } catch {
        record.body = "[non-JSON response]";
      }
      dispatchBoardResponses.push(record);
      if (dispatchBoardResponses.length > 8) dispatchBoardResponses.shift();
    });
    await login(page, owner, "owner");
    await page.goto(`${baseUrl}/dispatch`);
    await page.getByRole("button", { name: "Book customer work" }).click();
    await page.getByRole("button", { name: "New Customer intake" }).click();
    await page.getByLabel("Customer name").fill(customerName);
    await page.getByLabel("Phone").fill("7275550199");
    await page.getByLabel("Service address").fill("200 Browser Qualification Way");
    await page.getByLabel("City").fill("Clearwater");
    await page.getByRole("textbox", { name: /^State/ }).fill("FL");
    await page.getByLabel("Postal code").fill("33755");
    await page.getByRole("button", { name: "Confirm Customer and Location" }).click();
    const customerSelect = page.getByRole("combobox", { name: /^Customer/ });
    await customerSelect.waitFor();

    // Use a deterministic next-day local window.  A relative UTC offset can
    // land across the branch's local calendar boundary near midnight, which
    // is a legitimate scheduling rejection rather than a useful qualification
    // result.
    const parts = Object.fromEntries(
      new Intl.DateTimeFormat("en-US", {
        timeZone: "America/New_York",
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
      }).formatToParts(new Date(Date.now() + 24 * 60 * 60 * 1000)).map((part) => [part.type, part.value]),
    );
    const localDate = `${parts.year}-${parts.month}-${parts.day}`;
    await page.getByLabel("Arrival window starts").fill(`${localDate}T10:00`);
    await page.getByLabel("Arrival window ends").fill(`${localDate}T11:00`);
    await page.getByLabel("Expected duration (minutes)").fill("60");
    await page.getByLabel("Customer-reported problem").fill(problem);
    const reviewButton = page.getByRole("button", { name: "Review booking" });
    if (await reviewButton.isDisabled()) {
      throw new Error("browser booking form remained disabled after complete intake");
    }
    await reviewButton.evaluate((button) => button.closest("form").requestSubmit());
    const confirmBooking = page.getByRole("button", { name: "Confirm booking" });
    try {
      await confirmBooking.waitFor({ timeout: 5000 });
    } catch (error) {
      const invalid = await page.locator("form :invalid").evaluateAll((items) =>
        items.map((item) => ({ name: item.getAttribute("aria-label") || item.name || item.id, value: item.value })),
      );
      const body = await page.locator("body").innerText();
      throw new Error(`booking confirmation did not open; invalid controls: ${JSON.stringify(invalid)}; rendered: ${body.slice(-2000)}`, { cause: error });
    }
    await confirmBooking.click();
    const success = page.getByText(/Appointment APT-\d+ and draft job JOB-\d+ were saved/);
    try {
      await success.waitFor();
    } catch (error) {
      const body = await page.locator("body").innerText();
      throw new Error(`browser booking was not saved; rendered: ${body.slice(0, 2500)}`, { cause: error });
    }
    const confirmation = await success.textContent();
    const match = confirmation.match(/Appointment (APT-\d+) and draft job (JOB-\d+)/);
    if (!match) throw new Error("booking confirmation did not preserve record identities");
    const [, appointmentNumber, jobNumber] = match;
    const customerHref = await customerSelect.inputValue();
    const jobLink = page.getByRole("link", { name: "Open Job", exact: true });
    const jobHref = await jobLink.getAttribute("href");
    if (!jobHref) throw new Error("created Job link is unavailable");
    const jobId = jobHref.split("/").filter(Boolean).at(-1).split("?")[0];

    await jobLink.click();
    await page.getByText(problem, { exact: false }).first().waitFor();
    await page.getByRole("button", { name: "Activate" }).click();
    await page.getByText("Ready", { exact: true }).first().waitFor();

    const branchDate = localDate;
    await page.goto(`${baseUrl}/dispatch?date=${branchDate}&view=day`);
    const appointmentButton = page.getByRole("button", { name: new RegExp(`^${appointmentNumber},`) }).first();
    try {
      await appointmentButton.waitFor();
    } catch (error) {
      const body = await page.locator("body").innerText();
      throw new Error(
        `created appointment was absent from rendered dispatch board; ` +
        `page=${page.url()}; board_responses=${JSON.stringify(dispatchBoardResponses)}; ` +
        `rendered=${body.slice(-2500)}`,
        { cause: error },
      );
    }
    await appointmentButton.click();
    // The rendered dispatch contract permits a technician who is otherwise
    // eligible but outside the scheduled branch shift.  That path is still a
    // governed UI workflow: selecting it must expose and satisfy the recorded
    // override-reason control.  Restricting the selector to `— ELIGIBLE`
    // made the browser qualification hang even though the application was
    // correctly presenting an assignable technician.
    const assignmentPanel = page.locator('[aria-label^="Assignment for "]').last();
    const technicianSelect = assignmentPanel
      .locator("label")
      .filter({ hasText: /^Technician/ })
      .locator("select");
    try {
      await technicianSelect.waitFor({ timeout: 10000 });
    } catch (error) {
      const body = await page.locator("body").innerText();
      throw new Error(
        `technician selector did not render; page=${page.url()}; ` +
        `eligible_technician_responses=${JSON.stringify(eligibleTechnicianResponses)}; ` +
        `page_errors=${JSON.stringify(pageErrors)}; rendered=${body.slice(-2500)}`,
        { cause: error },
      );
    }
    await page.waitForFunction(() => {
      return [...document.querySelectorAll("select")].some((select) =>
        [...select.options].some((option) =>
          option.value && (
            option.textContent?.includes("— ELIGIBLE") ||
            option.textContent?.includes("— OUTSIDE SCHEDULED SHIFT")
          ),
        ),
      );
    });
    const technicianValue = await technicianSelect.locator("option").evaluateAll(
      (options, displayName) => options.find((option) => option.textContent.includes(displayName))?.value,
      receipt.technician_display_name,
    );
    if (!technicianValue) throw new Error("qualified technician was absent from Dispatch selection");
    const selectedOptionState = await technicianSelect.locator("option").evaluateAll(
      (options, displayName) => options
        .filter((option) => option.textContent.includes(displayName))
        .map((option) => ({ value: option.value, label: option.textContent, disabled: option.disabled })),
      receipt.technician_display_name,
    );
    if (selectedOptionState.some((option) => option.disabled)) {
      throw new Error(
        `qualified technician option was disabled; option_state=${JSON.stringify(selectedOptionState)}; ` +
        `eligible_technician_responses=${JSON.stringify(eligibleTechnicianResponses)}; ` +
        `page_errors=${JSON.stringify(pageErrors)}`,
      );
    }
    await technicianSelect.selectOption(technicianValue);
    const overrideReason = page.getByLabel("Scheduling override reason", { exact: true });
    if (await overrideReason.count()) {
      await overrideReason.selectOption("dispatcher_override");
    } else {
      await page.getByText("Eligible technician", { exact: true }).waitFor();
    }
    await page.getByLabel("Assignment reason").fill("Rendered browser dispatch qualification");
    await page.getByRole("button", { name: "Assign primary" }).click();
    const assignmentResponse = page.waitForResponse(
      (response) => response.url().includes("/calendar-placement") && response.request().method() === "POST",
    );
    await page.getByRole("button", { name: "Confirm assignment change" }).click();
    const assignmentResult = await assignmentResponse;
    if (!assignmentResult.ok()) {
      throw new Error(`browser dispatch assignment failed with ${assignmentResult.status()}`);
    }
    const customerId = customerHref;

    // The ordinary operating path creates the Job during CSR intake and adds
    // the technician's approved Price Book estimate afterward.  The estimate
    // is attached to this existing Job through the governed UI action so the
    // field-service material guard receives authoritative estimate lineage.
    await page.goto(`${baseUrl}/jobs/${jobId}`);
    // CSR-created Jobs start as Draft.  Activate the exact Job through the
    // rendered lifecycle control before dispatch hands it to My Day; leaving
    // it Draft makes the technician's Start work control correctly absent.
    const activateJob = page.getByRole("button", { name: "Activate", exact: true });
    if (await activateJob.count()) {
      await activateJob.click();
      await activateJob.waitFor({ state: "detached" });
    }
    await page.getByRole("link", { name: "Create Estimate for this Job" }).click();
    const estimateCustomer = page.getByLabel("Estimate Customer", { exact: true });
    await estimateCustomer.waitFor();
    await page.waitForFunction(() => {
      const select = document.querySelector('select[aria-label="Estimate Customer"]');
      return select && !select.disabled && [...select.options].some((option) => option.value);
    });
    await estimateCustomer.selectOption(customerId);
    const estimateLocation = page.getByLabel("Estimate Service Location", { exact: true });
    await estimateLocation.waitFor();
    await page.waitForFunction(() => {
      const select = document.querySelector('select[aria-label="Estimate Service Location"]');
      return select && !select.disabled && [...select.options].some((option) => option.value);
    });
    const renderedLocationId = await estimateLocation.locator("option").evaluateAll(
      (options) => options.find((option) => option.value)?.value,
    );
    if (!renderedLocationId) throw new Error("rendered customer had no selectable service location");
    await estimateLocation.selectOption(renderedLocationId);
    const estimateService = page.getByLabel("Price Book service", { exact: true });
    await estimateService.waitFor();
    await page.waitForFunction(() => {
      const select = document.querySelector('[aria-label="Price Book service"]');
      return select && [...select.options].some((option) => option.value);
    });
    const serviceValue = await estimateService.locator("option").evaluateAll(
      (options, requiredServiceItemId) => {
        const optionsWithValues = options.filter((option) => option.value);
        if (requiredServiceItemId) {
          return optionsWithValues.find((option) => option.value === requiredServiceItemId)?.value ?? null;
        }
        return optionsWithValues[0]?.value ?? null;
      },
      governedPriceBookServiceItemId,
    );
    if (!serviceValue) throw new Error("approved Price Book service was unavailable for rendered estimate");
    await estimateService.selectOption(serviceValue);
    await page.getByLabel("Proposal title").fill(problem);
    await page.getByRole("button", { name: "Save estimate" }).click();
    await page.getByText(/Immutable revision/).waitFor();
    await page.getByRole("button", { name: "Record as presented" }).click();
    await page.getByRole("button", { name: "Record customer view" }).click();
    await page.getByRole("button", { name: "Record acceptance" }).click();
    await page.getByRole("button", { name: "Confirm acceptance" }).click();
    await page.getByRole("button", { name: "Attach approved Estimate to Job" }).click();
    await page.getByText(/Converted to Job/).waitFor();

    // Material issue is intentionally available only after an authorized
    // office user reserves and allocates stock for this exact Job. Exercise
    // that prerequisite through the rendered Inventory workspace; do not
    // manufacture a reservation with a direct API or database mutation.
    await page.goto(`${baseUrl}/inventory`);
    const inventoryBranch = page.getByLabel("Inventory Branch");
    await inventoryBranch.waitFor();
    const branchValue = await inventoryBranch.locator("option").evaluateAll(
      (options) => options.find((option) => option.value)?.value,
    );
    if (!branchValue) throw new Error("inventory branch was unavailable for rendered reservation");
    await inventoryBranch.selectOption(branchValue);
    const reservationItem = page.getByLabel("Reservation item");
    const reservationLocation = page.getByLabel("Reservation location");
    const reservationJob = page.getByLabel("Job material demand");
    await reservationItem.waitFor();
    await reservationLocation.waitFor();
    await reservationJob.waitFor();
    await page.waitForFunction(
      ({ expectedJobId, itemLabel }) => {
        const item = document.querySelector('select[aria-label="Reservation item"]');
        const location = document.querySelector('select[aria-label="Reservation location"]');
        const job = document.querySelector('select[aria-label="Job material demand"]');
        return Boolean(
          item && [...item.options].some((option) => option.value && option.textContent?.includes(itemLabel))
          && location && [...location.options].some((option) => option.value)
          && job && [...job.options].some((option) => option.value === expectedJobId),
        );
      },
      { expectedJobId: jobId, itemLabel: "Synthetic Golden Workflow material" },
    );
    const itemValue = await reservationItem.locator("option").evaluateAll(
      (options) => options.find((option) => option.textContent?.includes("Synthetic Golden Workflow material"))?.value,
    );
    const locationValue = await reservationLocation.locator("option").evaluateAll(
      (options, expectedLocationId) => options.find((option) => option.value === expectedLocationId)?.value,
      receipt.inventory_fixture?.location_id ?? null,
    );
    const jobValue = await reservationJob.locator("option").evaluateAll(
      (options, expectedJobId) => options.find((option) => option.value === expectedJobId)?.value,
      jobId,
    );
    if (!itemValue || !locationValue || !jobValue) {
      throw new Error("rendered inventory reservation prerequisites were unavailable");
    }
    await reservationItem.selectOption(itemValue);
    await reservationLocation.selectOption(locationValue);
    await page.getByLabel("Reservation quantity").fill(String(materialQuantity));
    await reservationJob.selectOption(jobValue);
    const reservationOverviewRefresh = page.waitForResponse(
      (response) => response.url().includes("/api/v1/inventory/overview")
        && response.request().method() === "GET"
        && response.ok(),
    );
    await page.getByRole("button", { name: "Create reservation" }).click();
    await reservationOverviewRefresh;
    const reservationRow = page.locator("li").filter({ hasText: `Job ${jobId}` }).first();
    await reservationRow.waitFor();
    await reservationRow.getByRole("button", { name: "Allocate available" }).click();
    const allocatedQuantityPattern = new RegExp(
      `${materialQuantity}\\.000000\\s*\\/\\s*${materialQuantity}\\.000000`,
    );
    await reservationRow.getByText(allocatedQuantityPattern).waitFor();

    const state = { customerId, customerName, jobId, jobNumber, appointmentNumber, problem };
    writeFileSync(outputPath, `${JSON.stringify(state, null, 2)}\n`, { mode: 0o600 });
    await assertOwnerReadback(page, state);
    await context.close();
    if (process.env.CSR_COMPOSITE_HANDOFF !== "true") await assertTechnicianReadback(browser, state);
    if (disconnected) throw new Error("browser disconnected before browser mutation completed");
    console.log(JSON.stringify({ status: "PASS", phase: "browser-mutation", appointmentNumber, jobNumber, diagnostics: diagnostics.length }));
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
