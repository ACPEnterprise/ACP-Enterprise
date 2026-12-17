# Sealed source reports for period close

The accounting service reads previously reviewed QuickBooks evidence without connecting to QuickBooks. It never writes source reports. Intelligence owns discrepancy investigation. A report pin is a deployment trust decision and must come from a separately reviewed source package. A digest proves byte integrity only. It cannot prove that the source export was complete or that an account crosswalk was correct.

## Package contract

Use the existing QBO_PRODUCTION_EVIDENCE_ROOT and its close-reports-v1 directory. For each report, preserve the exact nonempty export as `<sha256>.raw`. Put its lowercase byte digest in the manifest_digest field of a CanonicalReportEvidence document. Use the authority `quickbooks_online_sealed_source`, report version `accounting-close-canonical/v1`, source provenance and stable mapped line identities. Preserve decimal amounts as strings. Seal that JSON as `<sha256>.json` using its own byte digest.

QBO_CLOSE_REPORT_PINS is a JSON dictionary. Each key has the form `<company UUID>/<period start YYYY-MM-DD>/<period end YYYY-MM-DD>/<ReportFamily value>`. Its value is the SHA-256 of the JSON document. In pinned mode missing keys never fall back to legacy summaries. Both files must be regular files. The report must identify the legal company, company-wide scope, timezone, cutoff and period. Balance sheet and aging reports have a null start date. Report parameters, currency, basis, detail and semantics must match independent native evidence for close.

Do not copy native results into source documents. Review raw exports, mapping versions and control totals independently before admitting a new pin. Preserve prior versions for audit. Missing, changed or incompatible evidence prevents a match for that control. It grants no posting, deployment or source write authority.
