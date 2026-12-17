# Locating CRM evidence for Intelligence

The private CRM case index maps case IDs in a sealed `twelvehats.crm.source-exceptions/v1` packet to the corresponding acquisition records. It covers customer, contact, service location, job, estimate and appointment discrepancies. Invoice cases stay in the original packet and are counted under `excluded_non_crm`. Sealed directory conflicts and attachment custody exceptions use separate contracts.

This is a local lookup for Beacon, Luminary and LIA reconciliation. An index does not acknowledge intake, authorize a source change, resolve an exception or bind an HCP record to a native customer. Ordinary CRM use has no dependency on the index or the acquisition directories.

## Reproduce the lookup

Use the packet SHA-256 from the handoff and the two original acquisition directories. Use absolute paths without symlinks. The packet must have mode `0400`. Choose a fresh destination in a private directory outside the repository and both acquisitions.

```bash
python3 -B scripts/hcp_crm_case_index.py \
  --packet "$PACKET" --packet-sha256 "$PACKET_SHA256" \
  --earlier "$EARLIER" --current "$CURRENT" \
  --output "$PRIVATE_DIR/crm-case-index.json"
```

The command prints the output digest and counts. Compare the digest with the handoff for the same packet and selection. An existing output is never overwritten. To locate one case without opening unrelated source pages, append `--case-id "$CASE_ID"` and choose a new output. That output has `selection` set to `single` and its own digest. The full packet and source manifests are still checked.

## Read a case

1. Find the original case by `case_id`. Use the same key in the index under `cases`. Confirm that the reason agrees and follow each key in its `references` list into the top-level `references` object.
2. Use `acquisition_sha256` to choose the earlier or current acquisition. Each position includes the source artifact digest, the hashed provider ID and the canonical row digest. All array positions are **zero-based**.
3. Use the matching manifest and position below. Check the artifact SHA-256 before relying on a row. Never infer a replacement customer or site from a shared contact, another job or a similar address.

| Record type | Position of the artifact | Position within the artifact |
| --- | --- | --- |
| Earlier customers, jobs or estimates | `collection-manifest.json` → `collections[record_type].page_sha256s[manifest_entry]` | `document[record_type][row]` |
| Current customers, jobs or estimates | `current-source-manifest.json` → `families[record_type].pages[manifest_entry]` | `document[record_type][row]` |
| Earlier unlisted customer | `reconciliation/referenced-customer-closure-safe.json` → `results[manifest_entry]` | The single detail object |
| Earlier appointment | `relationship-appointments-manifest.json` → `artifacts[manifest_entry]` | `document.appointments[row]` |
| Current appointment | `current-source-manifest.json` → `families.appointments.results[manifest_entry]` | `document.appointments[row]` |

For `CUSTOMER_CHANNELS_ABSENT`, the current customer page explicitly contains empty mobile, home, work and email fields and no alternate phone. Check for a verified contact on the customer record. An empty field alone cannot establish whether contact is permitted.

For `CUSTOMER_PHONE_REPEATED_DIGIT`, check the listed field names against the customer page. Seven or more identical digits warrant confirmation. Keep the original number and any existing notification preferences until the source owner verifies a correction. Neither case changes consent, customer identity or access to service history.

For `JOB_LOCATION_ID_MISSING`, check the address snapshot on each referenced job. The case groups observations of the same job across acquisitions. A street match alone cannot establish the service location ID. The job and its files remain available in customer history, including under **No location ID in source** when the customer also has jobs with location IDs.

For a failed appointment lookup, `failed_lookups[case_id].manifest_entry` points to the earlier appointment manifest. Its original response digest and any retry digest were checked against the job identity and the recorded failure. The associated job reference is separate. A missing request timestamp stays null. A failed response cannot establish that a job had no appointments.

If verification fails, preserve the source and the existing packet. Check the supplied pins and isolate the affected case using a single-case lookup. Keep the case open for the source owner. Keep the index and packet private because their hashes and positions can link records across acquisitions.

## Locate work for an unlisted customer

Add `--include-current-work` to the lookup command and choose a fresh output. The resulting `current_work_by_case` map uses the original `MISSING_CURRENT_CUSTOMER` case IDs. The packet and original case evidence stay unchanged. A single-case lookup supports the same option.

For each case, compare `customer_id_sha256` on each work position with the earlier customer reference’s `record_id`. Read the indicated current job or estimate page using the position table above. Verify the page digest, row digest and hashed work ID, then hash the row’s exact `customer.id` as UTF-8. It must match the earlier customer reference. No name, address, phone number or previous job assignment establishes this relationship.

An empty list means the pinned current job and estimate collections contain no matching work for that earlier ID. It says nothing about other acquisitions. A job linked by ID remains available for service history even when its current customer profile is absent. Leave the profile open for reconciliation. Do not copy earlier contact details into a current customer or infer a native customer binding.

The expanded lookup verifies all three current collections, including pagination, page and row counts, unique IDs and provider scope. If a current work page fails verification, use the original lookup without the option to locate independent case evidence.
