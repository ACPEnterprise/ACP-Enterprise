from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from app.platform.secrets import ProtectedSecretProvider

REPOSITORY = Path(__file__).resolve().parents[3]


def _secret(path: Path, value: str) -> Path:
    path.write_text(value, encoding="utf-8")
    path.chmod(0o600)
    return path


def _run(script: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(REPOSITORY / "backend")
    return subprocess.run(
        [sys.executable, script, *arguments],
        cwd=REPOSITORY,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


def test_sandbox_credential_provision_rotation_overlap_and_revocation(
    tmp_path: Path,
) -> None:
    repository = REPOSITORY
    runtime = tmp_path / "runtime"
    company_id = uuid4()
    access = _secret(tmp_path / "access", "synthetic-access-v1")
    webhook = _secret(tmp_path / "webhook", "synthetic-webhook-v1")
    common = (
        "--runtime-root",
        str(runtime),
        "--repository-root",
        str(repository),
        "--environment",
        "sandbox",
        "--provider",
        "square",
        "--company-id",
        str(company_id),
        "--access-token-file",
        str(access),
        "--webhook-signature-key-file",
        str(webhook),
    )
    first = _run("backend/scripts/provision_merchant_secrets.py", *common)
    assert first.returncode == 0, first.stdout
    assert json.loads(first.stdout)["status"] == "PROVISIONED"

    _secret(access, "synthetic-access-v2")
    _secret(webhook, "synthetic-webhook-v2")
    second = _run(
        "backend/scripts/provision_merchant_secrets.py",
        *common,
        "--expected-api-generation",
        "1",
        "--expected-webhook-generation",
        "1",
    )
    assert second.returncode == 0, second.stdout
    receipt = json.loads(second.stdout)
    assert receipt["api_generation"] == receipt["webhook_generation"] == 2

    custody = ProtectedSecretProvider(
        root=runtime / "secrets",
        repository_root=repository,
        environment="sandbox",
    )
    prefix = f"payments/sandbox/square/company/{company_id}"
    api = custody.read(f"{prefix}/api")
    webhook_material = custody.read(f"{prefix}/webhook")
    assert api.values["access_token"] == "synthetic-access-v2"
    assert webhook_material.values == {
        "signature_key": "synthetic-webhook-v2",
        "signature_key_version": "2",
        "previous_signature_key": "synthetic-webhook-v1",
        "previous_signature_key_version": "1",
    }

    revoked = _run(
        "backend/scripts/revoke_merchant_secrets.py",
        "--runtime-root",
        str(runtime),
        "--repository-root",
        str(repository),
        "--environment",
        "sandbox",
        "--provider",
        "square",
        "--company-id",
        str(company_id),
        "--api-generation",
        "2",
        "--webhook-generation",
        "2",
    )
    assert revoked.returncode == 0, revoked.stdout
    assert json.loads(revoked.stdout)["status"] == "REVOKED"
    assert not custody.configured(f"{prefix}/api")
    assert not custody.configured(f"{prefix}/webhook")


def test_secret_source_symlink_is_rejected(tmp_path: Path) -> None:
    repository = REPOSITORY
    actual = _secret(tmp_path / "actual", "synthetic-secret")
    link = tmp_path / "link"
    link.symlink_to(actual)
    webhook = _secret(tmp_path / "webhook", "synthetic-webhook")
    result = _run(
        "backend/scripts/provision_merchant_secrets.py",
        "--runtime-root",
        str(tmp_path / "runtime"),
        "--repository-root",
        str(repository),
        "--environment",
        "sandbox",
        "--company-id",
        str(uuid4()),
        "--access-token-file",
        str(link),
        "--webhook-signature-key-file",
        str(webhook),
    )
    assert result.returncode == 2
    assert json.loads(result.stdout)["code"] == "secret_source_unavailable"
