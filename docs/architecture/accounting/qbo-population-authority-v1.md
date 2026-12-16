# QBO population authority v1

Native historical accounting admission selects one independently approved
`twelvehats.qbo-population-authority.v1` document. The document replaces code
constants for source record counts and financial controls.

The authority binds:

- company, QBO realm, source run, accounting cutoff, currency, and basis;
- exact source-manifest and bounded-snapshot SHA-256 identities;
- archive, bounded, and explained bounded-only populations, where
  `bounded = archive + bounded_only`;
- invoice-open, Balance Sheet A/R, A/R bridge, provider-unapplied, and unlinked
  payment controls; and
- an independent approver, approval timestamp, version, and canonical digest.

The protected package producer requires both the authority file and its expected
digest. It copies the document into the owner-only package and binds its version,
canonical digest, and file SHA-256 into the plan and receipt. Runtime loading
requires that artifact; it does not fall back to the former 20,748/20,702 values.
An acquisition with a different manifest, snapshot, realm, cutoff, population,
or control therefore requires a separately approved successor authority.

The authority does not approve journal entries, adjustments, posting, QBO writes,
or exception disposition. Those remain governed by their separate controls.
