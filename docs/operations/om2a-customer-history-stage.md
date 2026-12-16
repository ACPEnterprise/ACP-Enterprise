# All County customer history staging

Laptop Master controls protected staging and the approved company, branch, provider and build mapping. Use the clean integrated checkout and Python 3.12 with the backend dependencies. Keep the original August SOURCE.4 directory and October current-source directory mounted read-only. Use absolute paths without symlink components. No provider connection or database is needed.

## Read-only verification

```bash
PYTHONPATH=backend python3 -B scripts/hcp_customer_history_stage.py \
  --earlier "$ORIGINAL_SOURCE4" --current "$CURRENT_SOURCE"
```

The script checks the two original file digests, family pages, unlisted customer details, prior jobs and both appointment response sets. The count of 154 invoices missing a current job is a hold. The 908 direct failures and 12 failed retries are lookup gaps. None establishes that a visit did or did not occur.

## Protected staging

Use a separately approved JSON file outside the checkout, mode 0600. Obtain its byte SHA-256 through the approved custody channel. The placeholders below need the actual authorized scope. The two acquisition pins are file hashes, distinct from internal semantic digests.

```json
{
  "contract": "hcp-customer-history-stage-authority/v1",
  "application_sha": "<full approved Git SHA>",
  "company_id": "<TwelveHats company UUID>",
  "branch_id": "<TwelveHats branch UUID>",
  "provider_company_id": "<original HCP company ID>",
  "earlier_sha256": "2845b7a6b503071f0d4a9c53ba65b99f07e5fe7bbd2b1efbb8cb0591aad62075",
  "current_sha256": "18109586be5becbc1bfceb585452180fe84d6fbd13a3ad4e8640e8fad326b832"
}
```

Choose a nonexistent output under a private directory outside both inputs and Git. Execute only with protected staging authority.

```bash
PYTHONPATH=backend python3 -B scripts/hcp_customer_history_stage.py \
  --earlier "$ORIGINAL_SOURCE4" --current "$CURRENT_SOURCE" \
  --authority "$AUTHORITY" --authority-sha256 "$APPROVED_AUTHORITY_SHA256" \
  --output "$DERIVED"
```

Retain the returned derived_sha256 and compare it with the exact bytes of current-source-manifest.json. Mount the derived directory read-only as the authorized test application's hcp_source4_evidence_root. For hcp_historical_attachment_root use the media subdirectory from [offline media staging](om2a-hcp-legacy-media-bridge.md) under the same application SHA, company, branch and provider. Never combine generations. This procedure creates no native identity, accounting entry or production deployment.

## Independent readback

Laptop Reviewer should compare all 5,425 distinct directory IDs with the 5,381 later listings, 43 earlier unlisted details and one customer found only in the earlier listing and prior relationships. Verify current and held records separately. Check earlier versions against their sealed bodies and original owners, including changed parents. Exercise directory search by formatted phone, prior address, source ID and name. Check authenticated detail and media after changing branch, tenant and permission. Confirm correct attachment ID, filename, length and digest, and no download for a held file. Test date navigation and record paging on the integrated build.

Keep all 920 earlier lookup failures separate from both the 3,219 earlier appointments and the 478 later appointments. Request original timestamped response evidence to resolve a failure. Retain all 154 unlinked invoices for authoritative job-parent reconciliation. Do not assign them by name, address or amount. Retain the separate 417 UPDATE and native readback gates. Source staging alone cannot pass them.

Compare the 5,756 earlier invoices with 5,854 current invoices by source ID. Verify the 36 changed versions under the same job and customer without adding their receipts or balances to current totals. The two changed parents must expose only a hold to the previous owner. Check the digest of reconciliation/unlinked-invoices.json against the derived manifest. Reconcile its 153 earlier and 154 current entries separately by acquisition digest, invoice ID, job ID and canonical row digest. The same invoice can occur at both cutoffs.

Compare 1,307 earlier estimates with 1,348 current estimates. Check 47 earlier versions with changed work status, options or notes. An approval timestamp newly supplied without a status change does not create an additional version. Verify that the one reassigned estimate remains held under its original customer with no option details exposed. Check the original customer by ID and earlier name, including lookup failures and job holds. No earlier contact replaces a missing current contact.

The earlier customer snapshot index includes 44 customers missing from the later listing and six changed contacts on existing customer IDs. Verify that a prior phone or name finds the correct ID without creating another customer. Earlier contact details belong only in the dated history section. They confer no consent or authority to contact the customer.

For exact build qualification, set HCP_SOURCE4_MANIFEST_SHA256 to the independently checked derived_sha256 and HCP_HISTORICAL_ATTACHMENT_MANIFEST_SHA256 to the approved byte SHA-256 of the mounted attachment-custody-manifest.json. Both settings refer to complete file bytes including whitespace. Record them with the integrated application SHA outside the mounted evidence. A changed generation must fail closed. Keep media in its separate root. The derived history mount does not authorize additional operational or media manifests.
