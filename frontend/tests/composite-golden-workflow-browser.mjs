import { createHash } from "node:crypto";
import { chmodSync, mkdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join, resolve } from "node:path";
import { spawn } from "node:child_process";

const [baseUrl, ownerPath, technicianPath, sourceReceiptPath, outputDirectory, technicianDisplayNameArg] = process.argv.slice(2);

if (!baseUrl || !ownerPath || !technicianPath || !sourceReceiptPath || !outputDirectory) {
  throw new Error(
    "usage: node composite-golden-workflow-browser.mjs BASE_URL OWNER_CREDENTIALS TECHNICIAN_CREDENTIALS SOURCE_RECEIPT OUTPUT_DIRECTORY [TECHNICIAN_DISPLAY_NAME]",
  );
}

const repoRoot = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const csrScript = join(repoRoot, "frontend/tests/csr-dispatch-browser-mutation.cjs");
const goldenScript = join(repoRoot, "frontend/tests/golden-workflow-browser.mjs");

function requirePrivateCredential(path) {
  if ((statSync(path).mode & 0o077) !== 0) {
    throw new Error(`credential file must be mode 0600: ${path}`);
  }
  return JSON.parse(readFileSync(path, "utf8"));
}

function readJson(path) {
  return JSON.parse(readFileSync(path, "utf8"));
}

function sha256File(path) {
  return createHash("sha256").update(readFileSync(path)).digest("hex");
}

function redact(value) {
  return String(value)
    .replace(/Bearer\s+[^\s]+/gi, "Bearer [REDACTED]")
    .replace(/([?&](?:password|token|secret|authorization)=)[^&\s]+/gi, "$1[REDACTED]")
    .slice(-4000);
}

function writeReceipt(path, receipt) {
  writeFileSync(path, `${JSON.stringify(receipt, null, 2)}\n`, { mode: 0o600 });
  chmodSync(path, 0o600);
}

function runNode(script, args, env) {
  return new Promise((resolveRun) => {
    const child = spawn(process.execPath, [script, ...args], {
      cwd: repoRoot,
      env,
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.on("error", (error) => resolveRun({ code: null, error: redact(error.message), stdout, stderr }));
    child.on("close", (code, signal) => resolveRun({ code, signal, stdout, stderr }));
  });
}

function requiredString(value, label) {
  if (typeof value !== "string" || !value) throw new Error(`${label} is required`);
  return value;
}

mkdirSync(outputDirectory, { recursive: true, mode: 0o700 });
chmodSync(outputDirectory, 0o700);
requirePrivateCredential(ownerPath);
requirePrivateCredential(technicianPath);

const source = readJson(sourceReceiptPath);
const scenarioId = requiredString(source.scenario_id ?? source.golden_workflow?.scenario_id, "sourceReceipt.scenario_id");
const servingSha = requiredString(
  source.serving_sha ?? source.application_candidate_sha ?? source.candidate_sha ?? process.env.OM2B_SERVING_SHA,
  "sourceReceipt.serving_sha",
);
if (!/^[0-9a-f]{40}$/.test(servingSha)) throw new Error("sourceReceipt.serving_sha must be a full commit SHA");
const scenarioDimensions = source.scenario_dimensions ?? source.golden_workflow?.scenario_dimensions;
if (!scenarioDimensions || typeof scenarioDimensions !== "object") {
  throw new Error("sourceReceipt.scenario_dimensions is required to preserve scenario binding");
}
const technicianDisplayName =
  technicianDisplayNameArg
  ?? source.technician_display_name
  ?? source.golden_workflow?.technician_display_name
  ?? process.env.GOLDEN_TECHNICIAN_DISPLAY_NAME;
if (!technicianDisplayName) {
  throw new Error("a qualified technician display name is required for rendered dispatch assignment");
}
if (process.env.OM2B_SERVING_SHA && process.env.OM2B_SERVING_SHA !== servingSha) {
  throw new Error("OM2B_SERVING_SHA does not match the source receipt serving SHA");
}

const csrInputPath = join(outputDirectory, `${scenarioId}-csr-input.json`);
const csrStatePath = join(outputDirectory, `${scenarioId}-csr-state.json`);
const goldenInputPath = join(outputDirectory, `${scenarioId}-golden-input.json`);
const goldenOutputPath = join(outputDirectory, `${scenarioId}-golden-browser-receipt.json`);
// The coordinator binds this exact custody path; child receipts remain
// scenario-prefixed so multiple rendered artifacts can coexist in the same
// scenario directory.
const compositeOutputPath = join(outputDirectory, "composite-browser-receipt.json");

const csrInput = {
  ...source,
  scenario_id: scenarioId,
  serving_sha: servingSha,
  scenario_dimensions: scenarioDimensions,
  technician_display_name: technicianDisplayName,
};
writeReceipt(csrInputPath, csrInput);

const commonEnv = {
  ...process.env,
  GOLDEN_SCENARIO_ID: scenarioId,
  GOLDEN_SCENARIO_DIMENSIONS: JSON.stringify(scenarioDimensions),
  OM2B_SERVING_SHA: servingSha,
};

const csrRun = await runNode(
  csrScript,
  [baseUrl, ownerPath, technicianPath, csrInputPath, csrStatePath],
  { ...commonEnv, CSR_COMPOSITE_HANDOFF: "true" },
);
if (csrRun.code !== 0) {
  writeReceipt(compositeOutputPath, {
    schema: "twelvehats.golden-workflow.composite-browser.v1",
    contract: "twelvehats.golden-workflow-001/composite/v1",
    status: "FAIL",
    gate_credit: false,
    serving_sha: servingSha,
    scenario_id: scenarioId,
    failed_phase: "csr_dispatch",
    diagnostics: { exit_code: csrRun.code, signal: csrRun.signal ?? null, stdout: redact(csrRun.stdout), stderr: redact(csrRun.stderr) },
  });
  console.error(`CSR rendered workflow failed: ${redact(csrRun.stderr || csrRun.stdout)}`);
  process.exitCode = 1;
} else {
  const csrState = readJson(csrStatePath);
  for (const field of ["customerId", "jobId", "appointmentNumber", "jobNumber", "customerName", "problem"]) {
    requiredString(csrState[field], `CSR state ${field}`);
  }

  const scenarioIds = {
    customer_id: csrState.customerId,
    job_id: csrState.jobId,
    appointment_number: csrState.appointmentNumber,
    job_number: csrState.jobNumber,
  };
  const goldenInput = {
    schema: "twelvehats.golden-workflow.composite-input.v1",
    contract: "twelvehats.golden-workflow-001/v1",
    serving_sha: servingSha,
    scenario_id: scenarioId,
    scenario_dimensions: scenarioDimensions,
    technician_display_name: technicianDisplayName,
    scenario_ids: scenarioIds,
    golden_workflow: {
      contract: "twelvehats.golden-workflow-001/v1",
      scenario_id: scenarioId,
      scenario_dimensions: scenarioDimensions,
      scenario_ids: scenarioIds,
    },
    composite_prerequisite: {
      phase: "csr_dispatch",
      state_sha256: sha256File(csrStatePath),
      customer_name: csrState.customerName,
      problem: csrState.problem,
    },
  };
  writeReceipt(goldenInputPath, goldenInput);

  const goldenRun = await runNode(
    goldenScript,
    [baseUrl, ownerPath, technicianPath, goldenInputPath, goldenOutputPath],
    commonEnv,
  );
  if (goldenRun.code !== 0) {
    writeReceipt(compositeOutputPath, {
      schema: "twelvehats.golden-workflow.composite-browser.v1",
      contract: "twelvehats.golden-workflow-001/composite/v1",
      status: "FAIL",
      gate_credit: false,
      serving_sha: servingSha,
      scenario_id: scenarioId,
      failed_phase: "golden_technician_revenue",
      csr_dispatch: { status: "PASS", state_sha256: sha256File(csrStatePath) },
      diagnostics: { exit_code: goldenRun.code, signal: goldenRun.signal ?? null, stdout: redact(goldenRun.stdout), stderr: redact(goldenRun.stderr) },
    });
    console.error(`Golden rendered workflow failed: ${redact(goldenRun.stderr || goldenRun.stdout)}`);
    process.exitCode = 1;
  } else {
    const goldenReceipt = readJson(goldenOutputPath);
    if (goldenReceipt.serving_sha !== servingSha) throw new Error("Golden receipt serving SHA does not match composite SHA");
    if (goldenReceipt.scenario_id !== scenarioId) throw new Error("Golden receipt scenario ID does not match composite scenario");
    if (goldenReceipt.scenario_ids?.job_id !== csrState.jobId) throw new Error("Golden receipt job is not the CSR-created job");
    const requiredResults = [
      "technician_job_route",
      "job_clock_on_off",
      "material_issue_control",
      "completion_control",
      "invoice_creation_issue_payment",
    ];
    for (const result of requiredResults) {
      if (goldenReceipt.results?.[result] !== "PASS") throw new Error(`Golden receipt lacks rendered PASS for ${result}`);
    }
    const compositeReceipt = {
      schema: "twelvehats.golden-workflow.composite-browser.v1",
      contract: "twelvehats.golden-workflow-001/composite/v1",
      status: "PASS",
      gate_credit: false,
      serving_sha: servingSha,
      scenario_id: scenarioId,
      synthetic_only: true,
      scenario_dimensions: scenarioDimensions,
      rendered_mutation_order: [
        "customer_and_location",
        "booking_and_draft_job",
        "dispatch_assignment",
        "technician_job_flow",
        "invoice_and_payment",
      ],
      csr_dispatch: {
        status: "PASS",
        state: csrState,
        state_sha256: sha256File(csrStatePath),
        child_stdout: redact(csrRun.stdout),
      },
      golden_technician_revenue: {
        status: "PASS",
        receipt_sha256: sha256File(goldenOutputPath),
        results: goldenReceipt.results,
        invoice_id: goldenReceipt.invoice_id,
        payment_id: goldenReceipt.payment_id,
        inventory_issue_id: goldenReceipt.inventory_issue_id,
        job_labor_interval_id: goldenReceipt.job_labor_interval_id,
        job_labor_stop_event_id: goldenReceipt.job_labor_stop_event_id,
        child_stdout: redact(goldenRun.stdout),
      },
      files: {
        csr_state: `${scenarioId}-csr-state.json`,
        golden_browser_receipt: `${scenarioId}-golden-browser-receipt.json`,
      },
      note: "Composite rendered receipt; no Golden gate credit is granted by this harness.",
    };
    writeReceipt(compositeOutputPath, compositeReceipt);
    console.log(JSON.stringify({
      status: "PASS",
      gate_credit: false,
      scenario_id: scenarioId,
      serving_sha: servingSha,
      output: compositeOutputPath,
      state_sha256: compositeReceipt.csr_dispatch.state_sha256,
      golden_receipt_sha256: compositeReceipt.golden_technician_revenue.receipt_sha256,
    }));
  }
}
