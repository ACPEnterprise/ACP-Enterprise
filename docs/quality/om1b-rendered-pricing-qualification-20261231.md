# OM1-B rendered pricing qualification — 2026-12-31

The repository frontend dependencies were installed with `npm ci` from the
existing `package-lock.json`. The pricing route unit suite passed 6/6; ESLint
and the production Vite build passed.

The existing Chrome CDP harness was run against its isolated synthetic API
fixture with host-local binding. It authenticated 27 fixture calls, saved a
versioned draft objective, approved that synthetic objective through the
governed approval action, calculated the changed owner-salary/net-margin
scenario, and confirmed that approval still reports no selling-price
activation. The harness passed
desktop (1440px), tablet (768px), and mobile (390px) layouts with no horizontal
overflow and visible pricing results.

Screenshot evidence was captured locally with these custody digests:

| Viewport | SHA-256 |
| --- | --- |
| desktop | `546bff21e73734e5e82cb32976872dd0ad301991a57dd6757f47b5f64ece29ad` |
| tablet | `1c129520c3b57e54db6932fbf3a6bc853f57a6f9be8f4f09af7503d0964379ef` |
| mobile | `af91c3ba3abd2fc7d29453c1c3a114484b89264e9152e2595d5e4f3fec8c28b3` |

The browser harness had a stale case-sensitive heading assertion (`Owner-
directed pricing` versus the rendered `Owner-Directed Pricing`). The assertion
now compares case-insensitively; application behavior was unchanged.

This is synthetic qualification only. No actual company pricing policy was
approved or activated, and no protected records were changed. Fresh-session
database persistence and the ten real-catalog backend scenarios remain covered
by the prior isolated evidence and must be repeated on Laptop Master’s
authoritative baseline before integration.
