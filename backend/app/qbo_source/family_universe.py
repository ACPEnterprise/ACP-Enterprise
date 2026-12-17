"""Canonical QBO source-family universe used by migration controls.

QBO does not expose ``Check`` as a top-level query entity.  Checks are
``Purchase`` records whose ``PaymentType`` is ``Check``.  Older evidence
packages used a synthetic ``check`` family; migration controls normalize that
legacy label before counting so it can neither disappear nor be counted twice.
"""

from __future__ import annotations

LEGACY_FAMILY_ALIASES = {"check": "purchase"}

AUTHORITY_EVIDENCE_FAMILIES = frozenset({"company_info"})

APPROVED_NON_ACCOUNTING_FAMILIES = frozenset({"estimate", "attachable"})

NON_ACCOUNTING_POLICY_REASON_CODES = {
    "estimate": "SOURCE_FAMILY_HAS_NO_NATIVE_ACCOUNTING_EFFECT",
    "attachable": "SOURCE_ATTACHMENT_CUSTODY_ONLY",
}


def canonical_family(value: str) -> str:
    """Return the canonical family identity for current and legacy evidence."""

    return LEGACY_FAMILY_ALIASES.get(value, value)
