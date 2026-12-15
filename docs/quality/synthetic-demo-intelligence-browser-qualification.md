# Synthetic Demo intelligence and commercial-onboarding browser qualification

`frontend/tests/synthetic-intelligence-onboarding-browser.mjs` is a fail-closed
rendered-browser gate for the disposable TwelveHats Demo tenant. It performs no
API-only setup and never uses All County data. The Demo company, foreign tenant
ID, private credential file, and exact serving SHA are mandatory inputs.

The workflow authenticates through `/login`, verifies that the authenticated
account exposes exactly the expected Demo tenant, checks the authorized context,
and verifies that a manipulated foreign company context is rejected with 401 or
403. It then uses rendered controls to exercise:

- Sales Demo and the LIA evidence-backed estimate action;
- Command Center / Beacon;
- Luminary evidence;
- LIA readiness and an evidence-backed question;
- Commercial onboarding Company, Systems, and Import steps.

Screenshots and a mode-0600 receipt are produced only after every gate passes.
Any missing runtime, credential, tenant assertion, route, evidence response, or
isolation denial writes a non-PASS failure receipt and exits nonzero.

## Required custody and runtime

Run only against a disposable synthetic runtime. Do not use All County
credentials or IDs. The credential JSON must be a regular mode-0600 file with
`email` and `password`. `FOREIGN_COMPANY_ID` must be a known isolated test
tenant, not a real operating-company identifier.

```bash
export OM2B_SERVING_SHA=EXACT_SERVING_COMMIT_SHA
export OM2B_CHROME_EXECUTABLE=/approved/path/to/chromium
node frontend/tests/synthetic-intelligence-onboarding-browser.mjs \
  http://127.0.0.1:18181 \
  /approved/local/custody/demo-reviewer-credentials.json \
  /approved/local/custody/synthetic-demo-browser-receipt.json \
  SYNTHETIC_DEMO_COMPANY_UUID \
  SYNTHETIC_FOREIGN_COMPANY_UUID \
  'TwelveHats Demo Services'
```

Required prerequisites are: a running isolated application with the exact
candidate SHA, seeded synthetic Demo records and permissions, a reviewer
credential restricted to that Demo tenant, a separately disposable foreign
tenant ID for the negative test, and a Chromium executable capable of CDP
headless execution. No production URL, real-company credential, provider
connection, or external-system mutation is permitted.
