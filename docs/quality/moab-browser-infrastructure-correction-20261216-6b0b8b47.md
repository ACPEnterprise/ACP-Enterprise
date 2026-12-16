# MOAB Browser Qualification Infrastructure Correction

## Candidate binding

- Application candidate: `6b0b8b479e2bba855607a5a1d458fb91479d0ab9`
- Browser/tooling correction source: `417d5dbe8dfeaf5d68f94656373dc8efd85a4998`
- Candidate-binding regression guard: `efb40cc03bf2c524995e4f70c48109d38e562d1f`
- Frozen review candidate preserved: `989e89d08046083067fc345862a124b8ba5557bb`
- Frozen evidence commit preserved: `28a1abe7c5b715812d19d71538155fe6e7d237bf`

## Root cause and correction

The qualification browser was launched as a disposable Chromium process, but the shared launch policy did not consistently make credential storage test-only across every launcher. One launcher also permitted a fixed debugging-port override, and browser diagnostics were discarded. The application-integration wrapper additionally replaced an explicitly supplied serving SHA with the checkout HEAD, which could invalidate exact-candidate evidence.

The shared launcher now:

- uses the pinned Playwright Chromium for qualification;
- passes `--use-mock-keychain` on macOS and `--password-store=basic` on Linux;
- creates a unique mode-0700 temporary profile per session;
- reserves unique loopback debugging ports and uses a private Playwright pipe where applicable;
- captures bounded, redacted startup diagnostics; and
- cleans up only profiles and processes owned by the session.

The application-integration wrapper now preserves a caller-supplied full `OM2B_SERVING_SHA` for every browser phase and generated manifest. The regression test fails if that binding is overwritten by checkout HEAD.

## Process and Keychain investigation

The observed qualification process was the pinned disposable Chromium executable, version 140.0.7339.16, launched by the Node qualification runner with an isolated temporary profile and loopback-only transport. It was not the owner's personal Chrome profile. No live Keychain prompt or matching `securityd` event was present during the controlled inspection, so retrospective attribution of the historical prompt to a specific Keychain item is unavailable. No Keychain secret was read, extracted, unlocked or modified.

The evidence therefore distinguishes the corrected synthetic browser credential-storage path from Git, SSH, signing-certificate and personal-browser credential prompts. The historical prompt cannot be attributed beyond the unavailable retrospective event data.

## Qualification results

- Disposable launches: 100 sequential plus 4 concurrent; 104 unique loopback ports; zero collisions; cleanup passed.
- Candidate binding: exact-candidate 30-day campaign passed after the wrapper correction; the earlier checkout-SHA mismatch remains retained as failed diagnostic evidence.
- Protected smoke: focused release, runtime and network-exposure tests passed 38/38.
- Mobile/desktop shell: actual disposable Chromium passed 24 checks across six mobile and two desktop viewports and three routes. It verified full-width mobile content, no persistent sidebar, overlay drawer, safe-area handling, navigation and backdrop closure. Evidence is fixture-only and does not claim protected authenticated application acceptance.
- Existing exact-candidate operational evidence remains bound separately in the MOAB execution queue; no production deployment or external-system mutation occurred.

Evidence:

- `docs/quality/browser-process-audit-20261216-6b0b8b47.json`
- `docs/quality/browser-launch-qualification-20261216-6b0b8b47.json`
- `docs/quality/mobile-navigation-qualification-20261216-6b0b8b47.json`
- `docs/quality/30-day-reconciliation-20261216-6b0b8b47/30-day-reconciliation.json`
- `docs/quality/moab-execution-queue-20261214.json`

## Remaining gates

This correction does not by itself establish enterprise completion. Independent exact-SHA review, six complete payroll cycles, authenticated Beacon/Luminary/LIA demonstration, hosted authenticated desktop/mobile acceptance and exhaustive enterprise browser coverage remain open in the durable queue. No result is credited from a skipped test, timeout, synthetic shell-only check or unperformed independent review.

