# Financial Reports Cash Flow navigation correction

## Root cause

The Financial Reports route rendered **Open Cash Flow** as a raw document anchor.
Selecting it forced a full browser reload into `/accounting/banking?section=cash-flow`.
That unnecessarily re-entered the refresh-token restoration path and could clear an
otherwise valid authenticated session when hosted refresh state was unavailable.

The Cash Flow route itself already existed and was distinct from the Banking
workspace; the defect was navigation and session continuity, not a requirement to
connect a bank provider.

## Correction

The link now uses the authenticated React Router transition. It preserves the
current in-memory authentication context, active Company, and requested Cash Flow
section. Banking remains a separate workspace, and a disconnected provider remains
a readable state rather than an authentication failure.

## Qualification

- Financial Reports route tests: 8 passed.
- Frontend lint: passed.
- Frontend production build: passed.
- Full frontend suite: 176 files, 821 tests passed.
- Hosted browser retest: pending deployment of the frozen successor.
- No bank connection, provider activation, financial posting, or external mutation
  was performed.
