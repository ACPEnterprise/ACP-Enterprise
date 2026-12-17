"""Validate or execute a QBO native plan in an isolated runtime.

The command is dry-run by default.  The repository command intentionally has
no concrete native-service gateway, so ``--execute`` fails closed unless an
approved host integration calls :func:`execute_files` with an injected
gateway.  This prevents a copied artifact from becoming execution authority.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import stat
from collections.abc import Mapping
from pathlib import Path

from app.qbo_source.native_application_executor import (
    NativeApplicationRuntime,
    NativeServiceGateway,
    OwnerOnlyFileExecutionLedger,
    execute_native_application_plan,
)


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _load(path: Path, *, expected_sha256: str) -> Mapping[str, object]:
    resolved = path.expanduser().resolve()
    if resolved.is_symlink() or not resolved.is_file():
        raise ValueError("execution input must be a regular file")
    if stat.S_IMODE(resolved.stat().st_mode) & 0o077:
        raise ValueError("execution input must be owner-only")
    payload = resolved.read_bytes()
    if _sha256(payload) != expected_sha256:
        raise ValueError("execution input digest mismatch")
    value = json.loads(payload)
    if not isinstance(value, Mapping):
        raise TypeError("execution input must be an object")
    return value


def _write_receipt(directory: Path, value: Mapping[str, object]) -> tuple[Path, str]:
    payload = (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()
    digest = _sha256(payload)
    path = directory / f"execution-receipt-{digest}.json"
    if path.exists():
        if path.is_symlink() or not path.is_file() or path.read_bytes() != payload:
            raise ValueError("existing execution receipt conflicts")
        return path, digest
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    return path, digest


async def execute_files(
    *,
    plan_path: Path,
    expected_plan_sha256: str,
    authorization_path: Path,
    expected_authorization_sha256: str,
    environment_path: Path,
    expected_environment_sha256: str,
    output_dir: Path,
    runtime: NativeApplicationRuntime,
    execute: bool = False,
    gateway: NativeServiceGateway | None = None,
) -> dict[str, object]:
    destination = output_dir.expanduser().resolve()
    if not destination.is_dir() or destination.is_symlink():
        raise ValueError("output directory must be a real directory")
    if stat.S_IMODE(destination.stat().st_mode) & 0o077:
        raise ValueError("output directory must be owner-only")
    if execute and gateway is None:
        raise ValueError("--execute requires an approved native-service runtime adapter")
    plan = _load(plan_path, expected_sha256=expected_plan_sha256)
    authorization = _load(
        authorization_path, expected_sha256=expected_authorization_sha256
    )
    environment = _load(
        environment_path, expected_sha256=expected_environment_sha256
    )
    if gateway is None:
        # Dry-run never calls this object; it is deliberately unavailable.
        from app.qbo_source.native_application_executor import (
            DisabledNativeServiceGateway,
        )

        gateway = DisabledNativeServiceGateway()
    receipt = await execute_native_application_plan(
        plan_receipt=plan,
        authorization_receipt=authorization,
        environment_receipt=environment,
        runtime=runtime,
        gateway=gateway,
        ledger=OwnerOnlyFileExecutionLedger(destination),
        execute=execute,
    )
    receipt_path, receipt_sha256 = _write_receipt(destination, receipt)
    return {
        **receipt,
        "receipt_path": str(receipt_path),
        "receipt_sha256": receipt_sha256,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--expected-plan-sha256", required=True)
    parser.add_argument("--authorization", type=Path, required=True)
    parser.add_argument("--expected-authorization-sha256", required=True)
    parser.add_argument("--environment", type=Path, required=True)
    parser.add_argument("--expected-environment-sha256", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--candidate-sha", required=True)
    parser.add_argument("--company-id", required=True)
    parser.add_argument("--branch-id", required=True)
    parser.add_argument("--migration-head", required=True)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    result = asyncio.run(
        execute_files(
            plan_path=args.plan,
            expected_plan_sha256=args.expected_plan_sha256,
            authorization_path=args.authorization,
            expected_authorization_sha256=args.expected_authorization_sha256,
            environment_path=args.environment,
            expected_environment_sha256=args.expected_environment_sha256,
            output_dir=args.output_dir,
            runtime=NativeApplicationRuntime(
                candidate_sha=args.candidate_sha,
                company_id=args.company_id,
                branch_id=args.branch_id,
                migration_head=args.migration_head,
            ),
            execute=args.execute,
        )
    )
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
