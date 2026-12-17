"""Read-only QBO reconciliation facts for Intelligence consumers.

The QBO source package owns acquisition and digest validation.  Intelligence
consumers receive only a bounded projection of the validated register; this
module never applies payments, creates ledger truth, or resolves exceptions.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.platform.permissions.authorization import AuthorizationContext

from .bounded_evidence import BoundedEvidenceError, latest_bounded_evidence
from .errors import QboEvidenceProjectionError
from .reconciliation import load_reconciliation_register


@dataclass(frozen=True, slots=True)
class QboReconciliationIntelligenceFact:
    source_manifest_digest: str
    cutoff: str
    fresh_record_count: int
    historical_bounded_record_count: int
    unlinked_count: int
    unlinked_total: str
    historical_unlinked_count: int
    historical_unlinked_total: str
    exception_count: int
    exception_classifications: tuple[str, ...]
    exception_register_digest: str

    @property
    def evidence_digest(self) -> str:
        payload = {
            "source_manifest_digest": self.source_manifest_digest,
            "cutoff": self.cutoff,
            "fresh_record_count": self.fresh_record_count,
            "historical_bounded_record_count": self.historical_bounded_record_count,
            "unlinked_count": self.unlinked_count,
            "unlinked_total": self.unlinked_total,
            "historical_unlinked_count": self.historical_unlinked_count,
            "historical_unlinked_total": self.historical_unlinked_total,
            "exception_count": self.exception_count,
            "exception_classifications": self.exception_classifications,
            "exception_register_digest": self.exception_register_digest,
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    @property
    def mutation_authority(self) -> str:
        return "none"


def latest_qbo_reconciliation_fact(
    *, context: AuthorizationContext
) -> QboReconciliationIntelligenceFact | None:
    """Return the latest validated QBO register for the exact ACP Company.

    A missing or invalid protected source is intentionally represented as no
    fact.  Consumers can then expose an adapter/source gate instead of
    fabricating a zero or treating historical decisions as an Intelligence
    department-wide blocker.
    """

    if (
        not settings.qbo_production_evidence_root
        or not settings.qbo_production_acp_company_id
        or settings.qbo_production_acp_company_id != context.company.id
    ):
        return None
    try:
        root = Path(settings.qbo_production_evidence_root)
        packet = latest_bounded_evidence(root)
        if packet is None:
            return None
        register = load_reconciliation_register(
            root=root,
            manifest_path=packet.manifest_path,
            run_id=str(packet.manifest.get("run_id")),
        )
        if register is None:
            return None
        unlinked = register["unlinked_payments"]
        historical = register["historical_unlinked_payments"]
        exceptions = register["exceptions"]
        if not isinstance(unlinked, dict) or not isinstance(historical, dict):
            return None
        if not isinstance(exceptions, list):
            return None
        classifications = tuple(
            sorted(
                {
                    str(item.get("classification") or "UNRESOLVED")
                    for item in exceptions
                    if isinstance(item, dict)
                }
            )
        )
        register_candidates = [root / "reconciliation-register.json"]
        run_id = str(packet.manifest.get("run_id"))
        if run_id:
            register_candidates.append(
                root / "runs" / run_id / "reconciliation-register.json"
            )
        register_path = next(
            (candidate for candidate in register_candidates if candidate.is_file()),
            None,
        )
        if register_path is None:
            return None
        register_bytes = register_path.read_bytes()
        register_digest = hashlib.sha256(register_bytes).hexdigest()
        return QboReconciliationIntelligenceFact(
            source_manifest_digest=str(register["source_manifest_sha256"]),
            cutoff=str(register["source_cutoff"]),
            fresh_record_count=int(register["fresh_record_count"]),
            historical_bounded_record_count=int(
                register["historical_bounded_record_count"]
            ),
            unlinked_count=int(unlinked["count"]),
            unlinked_total=str(unlinked["total"]["amount"]),
            historical_unlinked_count=int(historical["count"]),
            historical_unlinked_total=str(historical["total"]["amount"]),
            exception_count=len(exceptions),
            exception_classifications=classifications,
            exception_register_digest=register_digest,
        )
    except (
        OSError,
        KeyError,
        TypeError,
        ValueError,
        BoundedEvidenceError,
        QboEvidenceProjectionError,
    ):
        return None
