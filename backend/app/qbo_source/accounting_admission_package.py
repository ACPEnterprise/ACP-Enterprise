"""Deterministic admission plan and accountant decisions for sealed QBO evidence."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation

from .bounded_evidence import authoritative_transaction_date
from .contracts import QboSourceEnvelope
from .population_authority import QboPopulationAuthority

EXACT_BINDING_FAMILIES = frozenset(
    {"account", "customer", "vendor", "bill", "journal_entry"}
)
TRANSACTION_CONTRACT_HOLDS = frozenset(
    {"invoice", "payment", "purchase", "deposit", "transfer"}
)
def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def validate_population_reconciliation(
    envelopes: Sequence[tuple[str, QboSourceEnvelope]],
    evidence: Mapping[str, object],
    *,
    source_run_id: object,
    realm_id: object,
    accounting_date_cutoff: object,
    source_manifest_sha256: str,
    bounded_snapshot_sha256: object,
    expected_archive_records: int,
    expected_bounded_records: int,
) -> dict[str, object]:
    """Validate the sealed record-level bridge from archive to bounded custody."""

    if evidence.get("contract") != "all-county-qbo-population-reconciliation/v1":
        raise ValueError("qbo_population_contract_invalid")
    scope = evidence.get("scope")
    if not isinstance(scope, Mapping) or any(
        scope.get(field) != expected
        for field, expected in {
            "source_run_id": source_run_id,
            "realm_id": realm_id,
            "accounting_date_cutoff": accounting_date_cutoff,
            "source_manifest_sha256": source_manifest_sha256,
            "bounded_snapshot_sha256": bounded_snapshot_sha256,
        }.items()
    ):
        raise ValueError("qbo_population_scope_mismatch")
    records = evidence.get("records")
    family_counts = evidence.get("family_counts")
    if not isinstance(records, list) or not isinstance(family_counts, Mapping):
        raise TypeError("qbo_population_records_invalid")
    actual = {
        (envelope.native_entity_type, envelope.native_id) for _, envelope in envelopes
    }
    observed: set[tuple[str, str]] = set()
    archive_identities: list[str] = []
    bounded_only = 0
    observed_families: Counter[str] = Counter()
    for row in records:
        if not isinstance(row, Mapping):
            raise TypeError("qbo_population_record_invalid")
        family, provider_id, disposition = (
            row.get("family"),
            row.get("provider_id"),
            row.get("disposition"),
        )
        if (
            not isinstance(family, str)
            or not family
            or not isinstance(provider_id, str)
            or not provider_id
        ):
            raise ValueError("qbo_population_record_invalid")
        identity = family, provider_id
        if identity in observed:
            raise ValueError("qbo_population_duplicate_identity")
        observed.add(identity)
        observed_families[family] += 1
        if disposition == "MATCHED_ARCHIVE":
            archive_identity = row.get("archive_identity")
            if not isinstance(archive_identity, str) or not archive_identity:
                raise ValueError("qbo_population_archive_identity_invalid")
            archive_identities.append(archive_identity)
        elif disposition == "BOUNDED_ONLY_EXPLAINED":
            reason = row.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError("qbo_population_bounded_only_reason_missing")
            bounded_only += 1
        else:
            raise ValueError("qbo_population_disposition_invalid")
    if observed != actual:
        raise ValueError("qbo_population_identity_set_mismatch")
    if (
        len(envelopes) != expected_bounded_records
        or len(records) != expected_bounded_records
    ):
        raise ValueError("qbo_population_bounded_count_mismatch")
    if len(archive_identities) != expected_archive_records:
        raise ValueError("qbo_population_archive_count_mismatch")
    if len(set(archive_identities)) != len(archive_identities):
        raise ValueError("qbo_population_archive_identity_duplicate")
    if bounded_only != expected_bounded_records - expected_archive_records:
        raise ValueError("qbo_population_bounded_only_count_mismatch")
    try:
        declared_families = {
            str(key): int(value) for key, value in family_counts.items()
        }
    except (TypeError, ValueError) as error:
        raise ValueError("qbo_population_family_counts_invalid") from error
    if declared_families != dict(observed_families):
        raise ValueError("qbo_population_family_counts_mismatch")
    unsigned = dict(evidence)
    declared_digest = unsigned.pop("reconciliation_digest", None)
    if declared_digest != _digest(unsigned):
        raise ValueError("qbo_population_reconciliation_digest_mismatch")
    return dict(evidence)


def _money(value: object, *, allow_zero: bool = False) -> Decimal:
    if value is None or isinstance(value, bool):
        raise ValueError("qbo_payment_amount_invalid")
    try:
        raw_amount = Decimal(str(value))
        amount = raw_amount.quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError) as error:
        raise ValueError("qbo_payment_amount_invalid") from error
    if (
        not amount.is_finite()
        or raw_amount != amount
        or amount < 0
        or (not allow_zero and amount == 0)
    ):
        raise ValueError("qbo_payment_amount_invalid")
    return amount


def _archive_money(value: object) -> Decimal:
    if value is None or isinstance(value, bool):
        raise ValueError("qbo_archive_control_invalid")
    try:
        raw = Decimal(str(value))
        amount = raw.quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError) as error:
        raise ValueError("qbo_archive_control_invalid") from error
    if not amount.is_finite() or raw != amount or amount < 0:
        raise ValueError("qbo_archive_control_invalid")
    return amount


def _reference(value: object) -> dict[str, str] | None:
    if not isinstance(value, Mapping):
        return None
    identity = value.get("value")
    if not isinstance(identity, str) or not identity:
        return None
    result = {"provider_id": identity}
    name = value.get("name")
    if isinstance(name, str) and name:
        result["display_name"] = name
    return result


def _invoice_links(payload: Mapping[str, object]) -> tuple[str, ...]:
    links: set[str] = set()

    def visit(value: object) -> None:
        if isinstance(value, Mapping):
            if value.get("TxnType") == "Invoice":
                identity = value.get("TxnId")
                if not isinstance(identity, str) or not identity.strip():
                    raise ValueError("qbo_payment_invoice_link_invalid")
                links.add(identity.strip())
            for child in value.values():
                visit(child)
        elif isinstance(value, Sequence) and not isinstance(
            value, (str, bytes, bytearray)
        ):
            for child in value:
                visit(child)

    visit(payload)
    return tuple(sorted(links))


def _currency(payload: Mapping[str, object]) -> str:
    reference = _reference(payload.get("CurrencyRef"))
    currency = (reference or {}).get("provider_id")
    if not currency or not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("qbo_payment_currency_invalid")
    if currency != "USD":
        raise ValueError("qbo_payment_currency_unsupported")
    return currency


def payment_decision_record(
    envelope_digest: str, envelope: QboSourceEnvelope
) -> dict[str, object] | None:
    """Return an accountant decision only for a payment with no Invoice link."""

    if envelope.native_entity_type != "payment":
        return None
    payload = envelope.raw_payload
    amount = _money(payload.get("TotalAmt"))
    unapplied = _money(payload.get("UnappliedAmt"), allow_zero=True)
    if unapplied > amount:
        raise ValueError("qbo_payment_unapplied_exceeds_total")
    currency = _currency(payload)
    transaction_date_field, transaction_date = authoritative_transaction_date(
        envelope.native_entity_type, payload
    )
    if transaction_date > envelope.snapshot.accounting_date_cutoff:
        raise ValueError("qbo_payment_transaction_date_after_cutoff")
    if _invoice_links(payload):
        return None
    record: dict[str, object] = {
        "decision_id": f"QBO-PAYMENT-{envelope.native_id}",
        "family": "payment",
        "provider_transaction_id": envelope.native_id,
        "provider_version": envelope.sync_token,
        "transaction_date": transaction_date.isoformat(),
        "transaction_date_field": transaction_date_field,
        "reference": payload.get("PaymentRefNum") or payload.get("DocNumber"),
        "customer": _reference(payload.get("CustomerRef")),
        "deposit_account": _reference(payload.get("DepositToAccountRef")),
        "amount": format(amount, "f"),
        "provider_unapplied_amount": format(unapplied, "f"),
        "currency": currency,
        "source_evidence": {
            "envelope_sha256": envelope_digest,
            "raw_sha256": envelope.raw_sha256,
            "relationship_ids": list(envelope.relationship_ids),
            "acquired_at": envelope.acquired_at.isoformat(),
        },
        "proposed_treatment": "HOLD_PENDING_ACCOUNTANT",
        "alternatives": [
            {
                "treatment": "APPLY_TO_VERIFIED_EXISTING_INVOICE",
                "required_evidence": "exact QBO invoice identity and amount/application evidence",
                "financial_consequence": (
                    "reduces that invoice open balance and unapplied receipts by the approved "
                    "amount; cash is unchanged; no duplicate revenue may be created"
                ),
            },
            {
                "treatment": "RETAIN_AS_UNAPPLIED_CUSTOMER_RECEIPT_OR_CREDIT",
                "required_evidence": "customer ownership and QBO unapplied-payment control",
                "financial_consequence": (
                    "cash remains recognized and the customer credit/unapplied balance remains "
                    "open; invoice balances are unchanged"
                ),
            },
            {
                "treatment": "RECLASSIFY_NON_CUSTOMER_RECEIPT",
                "required_evidence": "accountant-approved source account and exact offset account",
                "financial_consequence": (
                    "moves the approved amount out of customer unapplied receipts; balance-sheet "
                    "or profit-and-loss impact depends on the approved destination account"
                ),
            },
            {
                "treatment": "PROVEN_DUPLICATE_VOID_OR_REFUND",
                "required_evidence": "provider identity plus bank and QBO reversal/duplicate evidence",
                "financial_consequence": (
                    "duplicate or void exclusion changes imported receipt controls; an actual "
                    "refund would reduce cash only under separate payment authority"
                ),
            },
        ],
    }
    record["decision_digest"] = _digest(record)
    return record


def build_accountant_register(
    envelopes: Sequence[tuple[str, QboSourceEnvelope]],
    *,
    invoice_open_balance: Decimal,
    balance_sheet_ar: Decimal,
    provider_unapplied_amount: Decimal,
    authority: QboPopulationAuthority,
) -> dict[str, object]:
    invoice_open_balance = _archive_money(invoice_open_balance)
    balance_sheet_ar = _archive_money(balance_sheet_ar)
    provider_unapplied_amount = _archive_money(provider_unapplied_amount)
    controls = authority.controls
    expected_unlinked_total = controls.unlinked_payment_total
    expected_unlinked_count = controls.unlinked_payment_count
    if any(
        observed != expected
        for observed, expected in (
            (invoice_open_balance, controls.invoice_open_balance),
            (balance_sheet_ar, controls.balance_sheet_accounts_receivable),
            (provider_unapplied_amount, controls.provider_unapplied_amount),
        )
    ):
        raise ValueError("qbo_archive_control_mismatch")
    payment_identities = [
        envelope.native_id
        for _, envelope in envelopes
        if envelope.native_entity_type == "payment"
    ]
    duplicate_identities = sorted(
        identity for identity, count in Counter(payment_identities).items() if count > 1
    )
    if duplicate_identities:
        raise ValueError("duplicate_qbo_payment_provider_identity")
    payments = tuple(
        record
        for digest, envelope in envelopes
        if (record := payment_decision_record(digest, envelope)) is not None
    )
    total = sum((Decimal(str(row["amount"])) for row in payments), Decimal(0))
    if len(payments) != expected_unlinked_count:
        raise ValueError("unlinked_payment_count_mismatch")
    if total != expected_unlinked_total:
        raise ValueError("unlinked_payment_total_mismatch")
    bridge = invoice_open_balance - balance_sheet_ar
    if bridge != controls.ar_bridge:
        raise ValueError("ar_bridge_control_mismatch")
    aggregate: dict[str, object] = {
        "decision_id": "QBO-AR-BRIDGE-2026-11-19",
        "family": "accounts_receivable_control",
        "invoice_open_balance": format(invoice_open_balance, "f"),
        "balance_sheet_accounts_receivable": format(balance_sheet_ar, "f"),
        "bridge_difference": format(bridge, "f"),
        "provider_unapplied_amount": format(provider_unapplied_amount, "f"),
        "unlinked_payment_count": len(payments),
        "unlinked_payment_total": format(total, "f"),
        "provider_unapplied_minus_unlinked": format(
            provider_unapplied_amount - total, "f"
        ),
        "bridge_minus_provider_unapplied": format(
            bridge - provider_unapplied_amount, "f"
        ),
        "proposed_treatment": "HOLD_PENDING_ACCOUNTANT",
        "alternatives": [
            {
                "treatment": "RECONCILE_VERIFIED_PAYMENT_APPLICATIONS",
                "financial_consequence": (
                    "reduces open invoice and unapplied controls only by record-level approved "
                    "applications; does not change cash"
                ),
            },
            {
                "treatment": "PRESERVE_UNAPPLIED_CUSTOMER_CREDITS",
                "financial_consequence": (
                    "retains the provider unapplied control and leaves the remaining A/R bridge "
                    "unresolved rather than manufacturing an offset"
                ),
            },
            {
                "treatment": "APPROVED_OPENING_CONTROL_ADJUSTMENT",
                "financial_consequence": (
                    "changes opening A/R and an accountant-selected offset account; requires "
                    "separate approval because equity or earnings may change"
                ),
            },
        ],
    }
    aggregate["decision_digest"] = _digest(aggregate)
    register: dict[str, object] = {
        "contract": "all-county-qbo-accountant-decision-register/v1",
        "state": "ACCOUNTANT_DECISIONS_REQUIRED",
        "aggregate_ar_bridge": aggregate,
        "payment_decisions": list(payments),
        "decision_count": 1 + len(payments),
        "population_authority": {
            "version": authority.population_version,
            "digest": authority.authority_digest,
        },
    }
    register["register_digest"] = _digest(register)
    return register


def build_family_admission_plan(
    envelopes: Sequence[tuple[str, QboSourceEnvelope]],
) -> dict[str, object]:
    counts = Counter(envelope.native_entity_type for _, envelope in envelopes)
    source_currencies = {
        envelope.currency for _, envelope in envelopes if envelope.currency is not None
    }
    account_count = counts.get("account", 0)
    if account_count and len(source_currencies) != 1:
        raise ValueError("qbo_account_chart_currency_authority_required")
    families = []
    for family, count in sorted(counts.items()):
        if family == "account":
            disposition = "ADMIT_SOURCE_BACKED_NATIVE_ACCOUNTS"
            integrity_rule = (
                "exact provider identity, account code, classification, currency, "
                "and sealed family authority are required; balances and controls are excluded"
            )
        elif family == "vendor":
            disposition = "ADMIT_COMPLETE_SOURCE_BACKED_NATIVE_VENDORS"
            integrity_rule = (
                "exact provider identity, AcctNum, CompanyName, DisplayName, cutoff, "
                "and sealed family authority are required; incomplete vendors are held"
            )
        elif family == "bill":
            disposition = "ADMIT_DEPENDENCY_COMPLETE_OPEN_SOURCE_BILLS"
            integrity_rule = (
                "exact provider, vendor, account, authorized active branch, date, currency, line, total, "
                "and fully-open balance evidence are required; bills with payment history "
                "or incomplete dependencies are held independently; no posting is authorized"
            )
        elif family == "vendor_credit":
            disposition = "ADMIT_DEPENDENCY_COMPLETE_UNAPPLIED_VENDOR_CREDITS"
            integrity_rule = (
                "exact provider, vendor, account, authorized active branch, date, currency, line, total, "
                "and fully-unapplied balance evidence are required; credits with application history, "
                "tax or item ambiguity, or incomplete dependencies are held independently; no application, "
                "posting, payment, or provider write is authorized"
            )
        elif family == "payment":
            disposition = "ADMIT_GOVERNED_UNAPPLIED_RECEIPT_EVIDENCE"
            integrity_rule = (
                "exact source revision, QBO customer binding, authorized active branch, date, USD total, "
                "fully-unapplied evidence, independently approved accountant decision, and HCP/manual/processor "
                "duplicate-exclusion register are required; linked, partial, ambiguous, or undecided payments "
                "are held independently; no invoice, AR, GL, cash, bank, or provider mutation is authorized"
            )
        elif family in EXACT_BINDING_FAMILIES:
            disposition = "ADMIT_ONLY_EXACT_EXISTING_NATIVE_BINDINGS"
            integrity_rule = "missing exact identity is held independently"
        elif family in TRANSACTION_CONTRACT_HOLDS:
            disposition = "HOLD_PENDING_NATIVE_TRANSACTION_CONTRACT"
            integrity_rule = (
                "source-backed reporting remains available; no posting inferred"
            )
        else:
            disposition = "HOLD_SEPARATE_AUTHORITY_OR_UNSUPPORTED"
            integrity_rule = "no cross-domain admission"
        families.append(
            {
                "family": family,
                "source_count": count,
                "disposition": disposition,
                "integrity_rule": integrity_rule,
                # The sealed source plan never infers that a transaction is
                # ready merely because a family contract exists.  A separate,
                # digest-bound readiness register must advance individual
                # records from HOLD using exact dependency receipts.
                "readiness_state": "HOLD",
                "native_application_authority": "none",
            }
        )
    result: dict[str, object] = {
        "contract": "all-county-qbo-accounting-admission-plan/v1",
        "source_record_count": len(envelopes),
        "families": families,
        "safe_admission_definition": (
            "exact source-backed account, complete Vendor, dependency-complete open Bill, "
            "dependency-complete unapplied VendorCredit, governed fully-unapplied Payment receipt evidence, "
            "or source-to-existing-native binding "
            "under current Accounting authority"
        ),
        "chart_currency": next(iter(source_currencies), None),
        "accounting_basis": "accrual",
        "posting_authority": "none",
        "qbo_write_authority": "none",
    }
    result["plan_digest"] = _digest(result)
    return result
