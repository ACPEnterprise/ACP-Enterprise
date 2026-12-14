# Golden Workflow qualification harness

`golden_workflow_qualification.py` is a bounded orchestration gate for the
existing isolated application-integration and rendered-browser workflows. It
does not deploy, change application data outside the disposable acceptance
runtime, or claim All County operational acceptance.

## Evidence boundary

For every scenario the harness runs, in order:

1. `scripts/application-integration-acceptance.py` creates disposable API
   setup evidence. Its receipt is explicitly marked `api_setup_only` by the
   harness and can never satisfy the UI gate.
2. `frontend/tests/golden-workflow-browser.mjs` logs in through the rendered
   `/login` page, executes the technician job workflow, and writes exact
   workflow results plus SHA-256-hashed screenshots.
3. The harness validates authenticated status, the exact serving SHA, expected
   synthetic fixture, passing rendered checks, artifact existence, mode 0600,
   byte count, and screenshot digest before writing a scenario receipt.

The aggregate is `PASS` only when every manifest scenario has both receipts and
validated rendered evidence. Missing browser execution, an API-only receipt,
an SHA mismatch, a missing screenshot, or any failed scenario produces `FAIL`
and a nonzero exit code. A partial run is never promoted to `PASS`.

## Manifest contract

The manifest is `twelvehats.golden-workflow-scenarios/v1` and must contain at
least two scenarios. Each scenario requires a unique `manifest_id`, a unique
`materiality_id`, a description, and one browser profile: `default`,
`revenue_cycle`, `qbo_historical`, or `payroll`. Unique materiality IDs prevent
two labels from disguising the same qualification scenario. The candidate SHA
is required and is compared with the SHA recorded by the browser workflow.

Example (use a local mode-restricted file; do not commit credentials):

```json
{
  "schema": "twelvehats.golden-workflow-scenarios/v1",
  "candidate_sha": "0123456789abcdef0123456789abcdef01234567",
  "base_url": "http://127.0.0.1:18181",
  "scenarios": [
    {
      "manifest_id": "customer-history-v1",
      "materiality_id": "history",
      "description": "Customer, job, dispatch, employee and catalog readback",
      "browser_profile": "default"
    },
    {
      "manifest_id": "revenue-cycle-v1",
      "materiality_id": "revenue-cycle",
      "description": "Estimate and invoice rendered workflow",
      "browser_profile": "revenue_cycle",
      "revenue_cycle": true
    }
  ]
}
```

## Controlled invocation

Run from the exact reviewed checkout with a disposable runtime and a credential
file held through approved local custody:

```bash
umask 077
python3 scripts/golden_workflow_qualification.py \
  --manifest /approved/local/custody/golden-workflow-manifest.json \
  --credentials /approved/local/custody/acceptance-credentials.json \
  --output-dir /approved/local/custody/golden-workflow-receipts \
  --repo-root "$PWD"
```

The output directory is mode 0700. Each scenario contains the API receipt,
rendered browser receipt, logs, screenshot artifacts, and a scenario receipt.
The aggregate is `golden-workflow-qualification.json`. Inspect the screenshots
and receipts under protected custody; an HTTP health check, API response,
source inspection, or route string is not browser acceptance.

The browser runner still requires its approved Chromium executable through
`OM2B_CHROME_EXECUTABLE` when the default path is unavailable. If Chromium
cannot run, the harness fails closed and records no browser PASS.

The disposable Compose qualification can run the full 100-scenario campaign
explicitly with `GOLDEN_WORKFLOW_CAMPAIGN=true`. The campaign is not enabled by
default and leaves the existing one-scenario smoke path unchanged:

```bash
GOLDEN_WORKFLOW_CAMPAIGN=true \
OM2B_CHROME_EXECUTABLE="/approved/isolated/Chrome" \
bash scripts/qualify-application-integration.sh
```
