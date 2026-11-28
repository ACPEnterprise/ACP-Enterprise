from pathlib import Path
from uuid import UUID, uuid4

import pytest
from app.core.config import Settings
from app.payments.errors import PaymentSecurityError
from app.payments.merchant_runtime import MerchantRuntime
from app.payments.models import MerchantAccountConfiguration
from app.platform.secrets import ProtectedSecretProvider


def configuration(
    company_id: UUID, *, status: str = "pending", environment: str = "sandbox"
) -> MerchantAccountConfiguration:
    prefix = f"payments/{environment}/square/company/{company_id}"
    return MerchantAccountConfiguration(
        company_id=company_id,
        provider="square",
        environment=environment,
        merchant_account="merchant-synthetic",
        location_id="location-synthetic",
        api_credential_reference=f"{prefix}/api",
        webhook_secret_reference=f"{prefix}/webhook",
        webhook_notification_url=(
            "https://example.test/api/v1/payments/webhooks/company/config"
        ),
        accepted_methods=["card", "ach"],
        status=status,
    )


def test_runtime_requires_protected_readback_before_active_provider(
    tmp_path: Path,
) -> None:
    company_id = uuid4()
    repository = Path.cwd()
    runtime_root = tmp_path / "runtime"
    settings = Settings(
        environment="test",
        merchant_payments_enabled=True,
        merchant_runtime_root=str(runtime_root),
        merchant_repository_root=str(repository),
        merchant_checkout_return_origin="https://example.test",
    )
    runtime = MerchantRuntime(settings)
    pending = configuration(company_id)
    assert not runtime.credentials_ready(pending)

    custody = ProtectedSecretProvider(
        root=runtime_root / "secrets",
        repository_root=repository,
        environment="sandbox",
    )
    custody.write(
        pending.api_credential_reference,
        {"access_token": "synthetic-not-a-real-token"},
        expected_generation=None,
    )
    custody.write(
        pending.webhook_secret_reference,
        {"signature_key": "synthetic-not-a-real-signature-key"},
        expected_generation=None,
    )
    assert runtime.credentials_ready(pending)
    with pytest.raises(PaymentSecurityError):
        runtime.checkout_provider(pending)

    active = configuration(company_id, status="active")
    assert runtime.checkout_provider(active).name == "square"
    assert runtime.webhook_verifier(active) is not None
    assert all(
        path.stat().st_mode & 0o077 == 0
        for path in (runtime_root / "secrets").iterdir()
    )


def test_runtime_rejects_production_merchant_in_test(tmp_path: Path) -> None:
    settings = Settings(
        environment="test",
        merchant_payments_enabled=True,
        merchant_runtime_root=str(tmp_path / "runtime"),
        merchant_repository_root=str(Path.cwd()),
        merchant_checkout_return_origin="https://example.test",
    )
    row = configuration(uuid4(), status="active", environment="production")
    assert not MerchantRuntime(settings).credentials_ready(row)
    with pytest.raises(PaymentSecurityError):
        MerchantRuntime(settings).checkout_provider(row)
