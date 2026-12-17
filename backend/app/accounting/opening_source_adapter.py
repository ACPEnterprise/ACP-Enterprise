"""Fail-closed adapter from sealed QBO custody to opening-control facts.

The browser supplies only a package identity.  This adapter reads a server-owned,
digest-bound authority document produced by the QBO custody workflow.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from app.accounting.errors import AccountingNotFound, AccountingValidation
from app.accounting.opening_controls import OpeningControlPreviewRequest
from app.platform.permissions.authorization import AuthorizationContext
from app.qbo_source.bounded_evidence import latest_bounded_evidence
from app.qbo_source.opening_control_package import (
    verify_opening_control_authority,
)


class SealedOpeningPackageAdapter:
    def __init__(self, evidence_root: Path) -> None:
        self.root = evidence_root.expanduser().resolve()

    def resolve(
        self, package_identity: str, *, context: AuthorizationContext | None = None
    ) -> OpeningControlPreviewRequest:
        packet = latest_bounded_evidence(self.root)
        if packet is None:
            raise AccountingNotFound("A sealed QBO source package was not found")
        if packet.manifest.get("run_id") != package_identity:
            raise AccountingNotFound("The selected sealed QBO package was not found")
        authority_path = self.root / "controls" / f"opening-{package_identity}.json"
        if not authority_path.is_file():
            raise AccountingNotFound(
                "The selected QBO package has no sealed opening-control authority"
            )
        try:
            document = json.loads(authority_path.read_bytes())
        except (OSError, json.JSONDecodeError) as error:
            raise AccountingValidation(
                "Sealed opening authority is unreadable"
            ) from error
        if not isinstance(document, dict):
            raise AccountingValidation("Sealed opening authority is malformed")
        if document.get("contract") == "qbo-sealed-opening-control-authority/v1":
            try:
                verify_opening_control_authority(document)
            except ValueError as error:
                raise AccountingValidation(
                    "Sealed opening authority envelope conflicts"
                ) from error
        elif context is not None or "contract" in document:
            raise AccountingValidation("A versioned opening authority is required")
        if context is not None:
            # The custody root may contain several tenants. Never derive scope
            # from a browser-supplied package name or an unscoped legacy request.
            branch_id = document.get("branch_id")
            authorized = (
                context.membership.has_all_branch_access
                if branch_id is None
                else any(
                    branch.company_id == context.company.id
                    and str(branch.id) == document.get("branch_id")
                    for branch in context.authorized_branches
                )
            )
            if document.get("company_id") != str(context.company.id) or not authorized:
                raise AccountingNotFound(
                    "The selected sealed QBO package was not found"
                )
            if (
                document.get("realm_id") != packet.bounded_manifest.get("realm_id")
                or document.get("package_identity") != package_identity
                or document.get("source_manifest_digest") != packet.manifest_sha256
            ):
                raise AccountingValidation("Sealed opening authority lineage conflicts")
        payload = document.get("opening_control_request")
        declared_digest = document.get("opening_control_request_digest")
        if not isinstance(payload, dict) or not isinstance(declared_digest, str):
            raise AccountingValidation("Sealed opening authority is incomplete")
        actual_digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        if actual_digest != declared_digest:
            raise AccountingValidation("Sealed opening authority digest conflicts")
        if (
            payload.get("package_identity") != package_identity
            or payload.get("realm_id") != packet.bounded_manifest.get("realm_id")
            or payload.get("source_manifest_digest") != packet.manifest_sha256
        ):
            raise AccountingValidation("Sealed opening authority lineage conflicts")
        try:
            if context is not None:
                payload = {
                    **payload,
                    "custody": {
                        "company_id": document["company_id"],
                        "branch_id": document.get("branch_id"),
                        "currency": document.get("currency"),
                        "authority_digest": document["authority_digest"],
                    },
                }
            return OpeningControlPreviewRequest.model_validate(payload)
        except ValueError as error:
            raise AccountingValidation("Sealed opening authority is invalid") from error
