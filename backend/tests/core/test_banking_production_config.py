import pytest

from app.core.config import Settings


BASE = {
    "environment": "production",
    "access_token_keys": {"production": "a" * 32},
    "access_token_active_kid": "production",
    "security_token_hmac_key": "b" * 32,
    "platform_contract_expected_fingerprint": "c" * 64,
    "security_headers_enabled": True,
    "hsts_enabled": True,
    "cors_allowed_origins": ["https://app.twelve-hats.com"],
    "allowed_hosts": ["app.twelve-hats.com"],
    "banking_provider_enabled": True,
    "banking_provider_identity": "plaid",
    "banking_plaid_client_id_file": "/run/secrets/twelve-hats/banking/plaid-client-id",
    "banking_plaid_secret_file": "/run/secrets/twelve-hats/banking/plaid-secret",
    "banking_item_token_key_file": "/run/secrets/twelve-hats/banking/item-token-keyring.json",
    "banking_oauth_redirect_uri": "https://app.twelve-hats.com/api/v1/accounting/banking/provider/oauth/callback",
    "banking_webhook_uri": "https://app.twelve-hats.com/api/v1/accounting/banking/provider/webhooks/plaid",
    "banking_runtime_root": "/var/lib/twelve-hats-evidence/banking",
    "banking_transactions_days_requested": 730,
    "content_security_policy": "default-src 'self'; script-src 'self' https://cdn.plaid.com; connect-src 'self' https://*.plaid.com; frame-src https://*.plaid.com",
}


def test_production_banking_configuration_accepts_protected_readonly_shape() -> None:
    settings = Settings(**BASE)
    assert settings.banking_provider_identity == "plaid"
    assert settings.banking_transactions_days_requested == 730


@pytest.mark.parametrize(
    ("field", "value", "message"),
    (
        ("environment", "preview", "Production"),
        ("banking_provider_identity", "other", "plaid"),
        ("banking_plaid_secret_file", "/tmp/secret", "protected"),
        ("banking_oauth_redirect_uri", "http://localhost/callback", "HTTPS"),
        ("banking_transactions_days_requested", 90, "maximum"),
        ("content_security_policy", "default-src 'self'", "CSP allowlist"),
    ),
)
def test_production_banking_configuration_fails_closed(
    field: str, value: object, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        Settings(**(BASE | {field: value}))
