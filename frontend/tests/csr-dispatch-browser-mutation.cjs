const { chromium } = require("playwright");
const { readFileSync, writeFileSync } = require("node:fs");

const [baseUrl, ownerPath, technicianPath, receiptPath, outputPath, phase = "initial"] = process.argv.slice(2);
if (!baseUrl || !ownerPath || !technicianPath || !receiptPath || !outputPath) {
  throw new Error("usage: node csr-dispatch-browser-mutation.cjs BASE_URL OWNER TECHNICIAN RECEIPT OUTPUT [PHASE]");
}

const owner = JSON.parse(readFileSync(ownerPath, "utf8"));
const technician = JSON.parse(readFileSync(technicianPath, "utf8"));
const receipt = JSON.parse(readFileSync(receiptPath, "utf8"));

async function login(page, credentials) {
  await page.goto(`${baseUrl}/login`);
  await page.getByLabel("Email address").fill(credentials.email);
  await page.locator("#login-password").fill(credentials.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.waitForURL((url) => url.pathname !== "/login");
}

async function assertOwnerReadback(browser, state) {
  const context = await browser.newContext({ timezoneId: "America/New_York" });
  const page = await context.newPage();
  await login(page, owner);
  await page.goto(`${baseUrl}/customers/${state.customerId}`);
  await page.getByText(state.customerName, { exact: false }).first().waitFor();
  await page.getByText("Service locations", { exact: false }).first().waitFor();
  await page.goto(`${baseUrl}/jobs/${state.jobId}`);
  await page.getByText(state.problem, { exact: false }).first().waitFor();
  await page.getByText(state.appointmentNumber, { exact: false }).first().waitFor();
  await context.close();
}

async function assertTechnicianReadback(browser, state) {
  const context = await browser.newContext({ timezoneId: "America/New_York" });
  const page = await context.newPage();
  await login(page, technician);
  await page.goto(`${baseUrl}/technician`);
  await page.getByText(state.customerName, { exact: false }).first().waitFor();
  await page.getByText(state.appointmentNumber, { exact: false }).first().waitFor();
  await context.close();
}

(async () => {
  const { chromiumCredentialIsolationArgs, resolveBrowserExecutable } = await import("./browser-launch.mjs");
  const launchArgs = ["--no-sandbox", ...chromiumCredentialIsolationArgs()];
  const diagnostics = [];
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
      await assertOwnerReadback(browser, state);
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
    const page = await context.newPage();
    await login(page, owner);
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

    const start = new Date(Date.now() + 3 * 60 * 60 * 1000);
    start.setUTCMinutes(Math.ceil(start.getUTCMinutes() / 30) * 30, 0, 0);
    const end = new Date(start.getTime() + 60 * 60 * 1000);
    const local = (value) => {
      const parts = Object.fromEntries(
        new Intl.DateTimeFormat("en-US", {
          timeZone: "America/New_York",
          year: "numeric",
          month: "2-digit",
          day: "2-digit",
          hour: "2-digit",
          minute: "2-digit",
          hourCycle: "h23",
        }).formatToParts(value).map((part) => [part.type, part.value]),
      );
      return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`;
    };
    await page.getByLabel("Arrival window starts").fill(local(start));
    await page.getByLabel("Arrival window ends").fill(local(end));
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

    const branchDateParts = Object.fromEntries(
      new Intl.DateTimeFormat("en-US", {
        timeZone: "America/New_York",
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
      }).formatToParts(start).map((part) => [part.type, part.value]),
    );
    const branchDate = `${branchDateParts.year}-${branchDateParts.month}-${branchDateParts.day}`;
    await page.goto(`${baseUrl}/dispatch?date=${branchDate}&view=day`);
    const appointmentButton = page.getByRole("button", { name: new RegExp(`^${appointmentNumber},`) }).first();
    try {
      await appointmentButton.waitFor();
    } catch (error) {
      const body = await page.locator("body").innerText();
      throw new Error(`created appointment was absent from rendered dispatch board: ${body.slice(-2500)}`, { cause: error });
    }
    await appointmentButton.click();
    const technicianSelect = page.locator("select").filter({
      has: page.locator("option", { hasText: "— ELIGIBLE" }),
    });
    await technicianSelect.waitFor();
    const technicianValue = await technicianSelect.locator("option").evaluateAll(
      (options, displayName) => options.find((option) => option.textContent.includes(displayName))?.value,
      receipt.technician_display_name,
    );
    if (!technicianValue) throw new Error("qualified technician was absent from Dispatch selection");
    await technicianSelect.selectOption(technicianValue);
    await page.getByText("Eligible technician", { exact: true }).waitFor();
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
      (options) => options.find((option) => option.value)?.value,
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

    const state = { customerId, customerName, jobId, jobNumber, appointmentNumber, problem };
    writeFileSync(outputPath, `${JSON.stringify(state, null, 2)}\n`, { mode: 0o600 });
    await context.close();
    await assertOwnerReadback(browser, state);
    await assertTechnicianReadback(browser, state);
    if (disconnected) throw new Error("browser disconnected before browser mutation completed");
    console.log(JSON.stringify({ status: "PASS", phase: "browser-mutation", appointmentNumber, jobNumber, diagnostics: diagnostics.length }));
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
