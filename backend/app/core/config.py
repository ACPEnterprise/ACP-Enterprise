from functools import lru_cache
from ipaddress import ip_network
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "ACP Enterprise"
    app_version: str = "0.1.0"
    environment: str = "development"
    business_timezone: str = "America/New_York"
    bank_feed_stale_after_hours: int = Field(default=72, ge=1, le=2160)

    database_url: str = (
        "postgresql+asyncpg://acp_enterprise:"
        "acp_development_password@postgres:5432/acp_enterprise"
    )
    redis_url: str = "redis://redis:6379/0"
    redis_username: str | None = None
    redis_password_file: str | None = None
    redis_required_for_readiness: bool = True
    alembic_config_path: str = "alembic.ini"
    repository_operation_root: str | None = None
    engineering_inspection_branches: list[str] = Field(default_factory=list)
    cors_allowed_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
    )
    allowed_hosts: list[str] = Field(
        default_factory=lambda: ["localhost", "127.0.0.1", "test", "testserver"]
    )
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    platform_contract_expected_fingerprint: str | None = None

    qbo_sandbox_enabled: bool = False
    qbo_sandbox_callback_uri: str | None = None
    qbo_sandbox_runtime_root: str | None = None
    qbo_sandbox_api_minor_version: int = 75
    qbo_production_enabled: bool = False
    qbo_production_callback_uri: str | None = None
    qbo_production_runtime_root: str | None = None
    qbo_production_evidence_root: str | None = None
    accounting_ledger_control_pins: dict[str, str] = Field(default_factory=dict)
    qbo_close_report_pins: dict[str, str] = Field(default_factory=dict)
    qbo_accounting_admission_root: str | None = None
    qbo_accounting_admission_receipt_sha256: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$"
    )
    qbo_historical_invoice_crosswalk_receipt_sha256: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$"
    )
    qbo_historical_linked_payment_receipt_sha256: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$"
    )
    qbo_historical_credit_refund_receipt_sha256: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$"
    )
    qbo_historical_deposit_transfer_register_sha256: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$"
    )
    qbo_historical_purchase_journal_receipt_sha256: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$"
    )
    qbo_historical_billpayment_check_register_sha256: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$"
    )
    qbo_historical_sales_receipt_receipt_sha256: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$"
    )
    qbo_historical_card_tax_receipt_sha256: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$"
    )
    qbo_historical_dimension_master_receipt_sha256: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$"
    )
    qbo_manual_archive_root: str | None = None
    qbo_manual_archive_company_code: str | None = None
    qbo_production_acp_company_id: UUID | None = None
    qbo_production_api_minor_version: int = 75
    qbo_repository_root: str = "/app"
    hcp_source4_evidence_root: str | None = None
    hcp_historical_attachment_root: str | None = None

    # Merchant credentials and webhook signing material are resolved only from
    # this protected runtime root. Tenant-owned database rows retain opaque
    # references and non-secret provider metadata.
    merchant_payments_enabled: bool = False
    merchant_runtime_root: str | None = None
    merchant_repository_root: str = "/app"
    merchant_checkout_return_origin: str | None = None

    # Live banking credentials are protected files; configuration contains only
    # paths and public callback metadata.
    banking_provider_enabled: bool = False
    banking_provider_identity: str | None = None
    banking_plaid_client_id_file: str | None = None
    banking_plaid_secret_file: str | None = None
    banking_item_token_key_file: str | None = None
    banking_oauth_redirect_uri: str | None = None
    banking_webhook_uri: str | None = None
    banking_runtime_root: str | None = None
    banking_transactions_days_requested: int = Field(default=730, ge=30, le=730)

    # Google Ads secrets remain in the platform secret provider. These values are
    # opaque references and callback metadata only; live access is separately gated.
    google_ads_oauth_client_reference: str | None = None
    google_ads_developer_token_reference: str | None = None
    google_ads_callback_uri: str | None = None
    google_ads_runtime_root: str | None = None
    google_ads_live_access_enabled: bool = False

    password_min_length: int = 12
    password_max_length: int = 256
    argon2_time_cost: int = 3
    argon2_memory_cost_kib: int = 65536
    argon2_parallelism: int = 4
    argon2_hash_length: int = 32
    argon2_salt_length: int = 16

    access_token_signing_key: str | None = None
    access_token_keys: dict[str, str] = Field(default_factory=dict)
    access_token_active_kid: str = "legacy"
    access_token_algorithm: str = "HS256"
    access_token_issuer: str = "acp-enterprise"
    access_token_audience: str = "acp-enterprise-api"
    access_token_lifetime_seconds: int = 900
    security_token_hmac_key: str | None = None
    security_token_bytes: int = 32

    session_absolute_lifetime_seconds: int = 2592000
    session_idle_lifetime_seconds: int = 604800
    session_last_seen_throttle_seconds: int = 300
    refresh_token_lifetime_seconds: int = 2592000
    password_reset_lifetime_seconds: int = 3600
    email_verification_lifetime_seconds: int = 86400
    identity_onboarding_invitation_lifetime_seconds: int = 86400
    identity_onboarding_delivery_keys: dict[str, str] = Field(default_factory=dict)
    identity_onboarding_delivery_key_file: str | None = None
    identity_onboarding_active_delivery_kid: str | None = None
    identity_onboarding_delivery_provider: str | None = None
    identity_email_postmark_token_file: str | None = None
    identity_email_sender: str | None = None
    identity_email_activation_origin: str = "https://preview.allcountyhomeservices.com"
    identity_outbox_worker_enabled: bool = False
    identity_outbox_worker_poll_seconds: float = 2.0
    preview_acceptance_fixture_enabled: bool = False
    sales_demo_enabled: bool = False
    communications_delivery_enabled: bool = False
    communications_email_provider_identity: str | None = None
    communications_email_credential_reference: str | None = None
    communications_email_sender_identity: str | None = None
    communications_email_sender_verified: bool = False
    communications_email_domain_verified: bool = False
    communications_sms_provider_identity: str | None = None
    communications_sms_credential_reference: str | None = None
    communications_sms_sender_identity: str | None = None
    communications_sms_registration_verified: bool = False
    communications_webhook_secret_reference: str | None = None
    communications_webhook_enabled: bool = False
    payroll_paystatement_artifact_root: str | None = None
    payroll_input_encryption_keys: dict[str, str] = Field(default_factory=dict)
    payroll_input_encryption_key_file: str | None = None
    payroll_input_active_kid: str | None = None
    credential_lockout_threshold: int = 5
    credential_lockout_duration_seconds: int = 900

    trusted_proxy_cidrs: list[str] = Field(default_factory=list)
    trust_forwarded_headers: bool = False
    security_headers_enabled: bool = True
    hsts_enabled: bool = False
    hsts_max_age_seconds: int = 31536000
    hsts_include_subdomains: bool = True
    hsts_preload: bool = False
    content_security_policy: str = (
        "default-src 'self'; script-src 'self'; object-src 'none'; "
        "base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
    )
    permissions_policy: str = "camera=(), microphone=(self), geolocation=()"
    referrer_policy: str = "strict-origin-when-cross-origin"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @property
    def api_documentation_enabled(self) -> bool:
        return self.environment in {"development", "test"}

    @model_validator(mode="after")
    def validate_security_configuration(self) -> "Settings":
        if self.environment == "test":
            self.access_token_signing_key = (
                self.access_token_signing_key or "test-signing-key-not-for-production"
            )
            self.security_token_hmac_key = (
                self.security_token_hmac_key or "test-hmac-key-not-for-production"
            )

        if not self.access_token_keys and self.access_token_signing_key:
            self.access_token_keys = {
                self.access_token_active_kid: self.access_token_signing_key
            }

        if (
            self.access_token_signing_key is not None
            and len(self.access_token_signing_key) < 32
        ):
            raise ValueError(
                "ACCESS_TOKEN_SIGNING_KEY must contain at least 32 characters"
            )
        if not self.access_token_keys:
            raise ValueError("At least one access-token signing key is required")
        if not self.security_token_hmac_key or len(self.security_token_hmac_key) < 32:
            raise ValueError(
                "SECURITY_TOKEN_HMAC_KEY must contain at least 32 characters"
            )
        if self.access_token_algorithm not in {"HS256", "HS384", "HS512"}:
            raise ValueError("ACCESS_TOKEN_ALGORITHM is not permitted")
        if self.access_token_active_kid not in self.access_token_keys:
            raise ValueError("ACCESS_TOKEN_ACTIVE_KID must identify a configured key")
        if any(
            not kid.strip() or len(key) < 32
            for kid, key in self.access_token_keys.items()
        ):
            raise ValueError(
                "Every access-token key needs a nonblank kid and 32 characters"
            )
        if not 8 <= self.password_min_length <= self.password_max_length <= 1024:
            raise ValueError("Password length configuration is invalid")
        if self.security_token_bytes < 32:
            raise ValueError("SECURITY_TOKEN_BYTES must be at least 32")
        if self.trust_forwarded_headers and not self.trusted_proxy_cidrs:
            raise ValueError("Trusted proxy CIDRs are required for forwarded headers")
        try:
            for cidr in self.trusted_proxy_cidrs:
                ip_network(cidr, strict=False)
        except ValueError as error:
            raise ValueError(
                "TRUSTED_PROXY_CIDRS contains an invalid network"
            ) from error
        if self.hsts_max_age_seconds < 0:
            raise ValueError("HSTS_MAX_AGE_SECONDS cannot be negative")
        if self.communications_delivery_enabled:
            references = (
                self.communications_email_credential_reference,
                self.communications_sms_credential_reference,
                self.communications_webhook_secret_reference,
            )
            if any(not value or not value.strip() for value in references):
                raise ValueError(
                    "Communications delivery requires server-side credential references"
                )
            if self.environment not in {"preview", "production"}:
                raise ValueError(
                    "Real Communications delivery is restricted to admitted environments"
                )
        if self.identity_onboarding_delivery_provider == "postmark":
            if self.environment != "preview":
                raise ValueError(
                    "Postmark identity delivery is admitted for Preview only"
                )
            if (
                not self.identity_email_postmark_token_file
                or not Path(self.identity_email_postmark_token_file).is_absolute()
            ):
                raise ValueError("Postmark identity delivery requires a secret file")
            if (
                self.identity_email_sender
                != "ACP Employee <no-reply@allcountyhomeservices.com>"
            ):
                raise ValueError("Postmark identity sender is not owner-approved")
        if self.google_ads_live_access_enabled:
            if self.environment != "beta":
                raise ValueError("Google Ads live access is admitted for Beta only")
            google_ads_references = (
                self.google_ads_oauth_client_reference,
                self.google_ads_developer_token_reference,
            )
            prefix = f"marketing/{self.environment}/google-ads/"
            if any(
                not reference or not reference.startswith(prefix)
                for reference in google_ads_references
            ):
                raise ValueError(
                    "Google Ads requires environment-scoped opaque secret references"
                )
            expected_google_ads_callback = (
                "https://preview.allcountyhomeservices.com"
                "/api/v1/marketing/google-ads/oauth/callback"
            )
            if self.google_ads_callback_uri != expected_google_ads_callback:
                raise ValueError("Google Ads requires the exact HTTPS callback URI")
            if (
                not self.google_ads_runtime_root
                or not Path(self.google_ads_runtime_root).is_absolute()
            ):
                raise ValueError(
                    "Google Ads requires an absolute protected runtime root"
                )
        if self.merchant_payments_enabled:
            if self.environment not in {"test", "beta", "production"}:
                raise ValueError(
                    "Merchant payments are restricted to qualified environments"
                )
            if (
                not self.merchant_runtime_root
                or not Path(self.merchant_runtime_root).is_absolute()
            ):
                raise ValueError("Merchant payments require a protected runtime root")
            if (
                not self.merchant_checkout_return_origin
                or not self.merchant_checkout_return_origin.startswith("https://")
            ):
                raise ValueError("Merchant payments require an HTTPS return origin")
        if self.banking_provider_enabled:
            if self.environment != "production":
                raise ValueError(
                    "Live banking provider access is restricted to Production"
                )
            if self.banking_provider_identity != "plaid":
                raise ValueError("The qualified banking provider identity is plaid")
            protected_files = (
                self.banking_plaid_client_id_file,
                self.banking_plaid_secret_file,
                self.banking_item_token_key_file,
            )
            if any(
                not value
                or not Path(value).is_absolute()
                or not value.startswith("/run/secrets/twelve-hats/banking/")
                for value in protected_files
            ):
                raise ValueError(
                    "Banking provider credentials require protected banking files"
                )
            expected_suffixes = (
                "/api/v1/accounting/banking/provider/oauth/callback",
                "/api/v1/accounting/banking/provider/webhooks/plaid",
            )
            for value, suffix in zip(
                (self.banking_oauth_redirect_uri, self.banking_webhook_uri),
                expected_suffixes,
                strict=True,
            ):
                if (
                    not value
                    or not value.startswith("https://")
                    or not value.endswith(suffix)
                    or "*" in value
                ):
                    raise ValueError(
                        "Banking provider endpoints require exact HTTPS URLs"
                    )
            if (
                not self.banking_runtime_root
                or not Path(self.banking_runtime_root).is_absolute()
            ):
                raise ValueError(
                    "Banking provider requires an absolute protected runtime root"
                )
            if self.banking_transactions_days_requested != 730:
                raise ValueError(
                    "Production banking must request maximum initial history"
                )
            required_csp = ("https://cdn.plaid.com", "https://*.plaid.com")
            if any(value not in self.content_security_policy for value in required_csp):
                raise ValueError(
                    "Banking provider requires the Plaid Link CSP allowlist"
                )
        if self.qbo_sandbox_enabled:
            expected_callback = (
                "https://preview.allcountyhomeservices.com"
                "/api/v1/integrations/qbo/oauth/callback"
            )
            if self.environment == "production":
                raise ValueError("QBO sandbox OAuth cannot run in Production")
            if self.qbo_sandbox_callback_uri != expected_callback:
                raise ValueError("QBO sandbox callback URI must match Preview exactly")
            if (
                not self.qbo_sandbox_runtime_root
                or not Path(self.qbo_sandbox_runtime_root).is_absolute()
            ):
                raise ValueError("QBO sandbox runtime root must be an absolute path")
            if not 1 <= self.qbo_sandbox_api_minor_version <= 999:
                raise ValueError("QBO sandbox API minor version is invalid")
        if self.qbo_production_enabled:
            expected_callback = (
                "https://beta.twelve-hats.com"
                "/api/v1/integrations/qbo/production/oauth/callback"
            )
            if self.environment == "production":
                raise ValueError(
                    "QBO source acquisition control cannot run in ACP Production"
                )
            if self.qbo_production_callback_uri != expected_callback:
                raise ValueError("QBO Production callback URI must match Beta exactly")
            roots = (
                self.qbo_production_runtime_root,
                self.qbo_production_evidence_root,
            )
            if any(not value or not Path(value).is_absolute() for value in roots):
                raise ValueError("QBO Production protected roots must be absolute")
            if self.qbo_production_runtime_root == self.qbo_sandbox_runtime_root:
                raise ValueError("QBO sandbox and Production roots must be isolated")
            if not 1 <= self.qbo_production_api_minor_version <= 999:
                raise ValueError("QBO Production API minor version is invalid")
        if self.qbo_manual_archive_root:
            if not Path(self.qbo_manual_archive_root).is_absolute():
                raise ValueError("QBO manual archive root must be absolute")
            if self.qbo_manual_archive_company_code:
                normalized_code = self.qbo_manual_archive_company_code.strip().upper()
                if (
                    not normalized_code
                    or normalized_code != self.qbo_manual_archive_company_code
                ):
                    raise ValueError(
                        "QBO manual archive Company code must be normalized uppercase"
                    )
        elif self.qbo_manual_archive_company_code:
            raise ValueError("QBO manual archive Company code requires an archive root")
        if bool(self.qbo_accounting_admission_root) != bool(
            self.qbo_accounting_admission_receipt_sha256
        ):
            raise ValueError(
                "QBO accounting admission root and receipt digest are both required"
            )
        if self.qbo_accounting_admission_root and not Path(
            self.qbo_accounting_admission_root
        ).is_absolute():
            raise ValueError("QBO accounting admission root must be absolute")
        if (
            self.qbo_historical_invoice_crosswalk_receipt_sha256
            and not self.qbo_accounting_admission_root
        ):
            raise ValueError(
                "QBO historical Invoice crosswalk receipt requires the admission root"
            )
        if (
            self.qbo_historical_linked_payment_receipt_sha256
            and (
                not self.qbo_accounting_admission_root
                or not self.qbo_historical_invoice_crosswalk_receipt_sha256
            )
        ):
            raise ValueError(
                "QBO historical linked-payment receipt requires the admission root "
                "and Invoice crosswalk receipt"
            )
        if (
            self.qbo_historical_credit_refund_receipt_sha256
            and (
                not self.qbo_accounting_admission_root
                or not self.qbo_historical_invoice_crosswalk_receipt_sha256
            )
        ):
            raise ValueError(
                "QBO historical credit/refund receipt requires the admission root "
                "and Invoice crosswalk receipt"
            )
        if (
            self.qbo_historical_deposit_transfer_register_sha256
            and not self.qbo_accounting_admission_root
        ):
            raise ValueError(
                "QBO historical Deposit/Transfer register requires the admission root"
            )
        if (
            self.qbo_historical_purchase_journal_receipt_sha256
            and not self.qbo_accounting_admission_root
        ):
            raise ValueError(
                "QBO historical Purchase/Journal receipt requires the admission root"
            )
        if (
            self.qbo_historical_billpayment_check_register_sha256
            and not self.qbo_accounting_admission_root
        ):
            raise ValueError(
                "QBO historical BillPayment/Check register requires the admission root"
            )
        if (
            self.qbo_historical_sales_receipt_receipt_sha256
            and not self.qbo_accounting_admission_root
        ):
            raise ValueError(
                "QBO historical SalesReceipt receipt requires the admission root"
            )
        if (
            self.qbo_historical_card_tax_receipt_sha256
            and not self.qbo_accounting_admission_root
        ):
            raise ValueError(
                "QBO historical card/tax receipt requires the admission root"
            )
        if (
            self.qbo_historical_dimension_master_receipt_sha256
            and not self.qbo_accounting_admission_root
        ):
            raise ValueError(
                "QBO historical dimension/master receipt requires the admission root"
            )
        if (
            self.hcp_source4_evidence_root
            and not Path(self.hcp_source4_evidence_root).is_absolute()
        ):
            raise ValueError("HCP SOURCE.4 evidence root must be an absolute path")
        if (
            self.hcp_historical_attachment_root
            and not Path(self.hcp_historical_attachment_root).is_absolute()
        ):
            raise ValueError("HCP historical attachment root must be an absolute path")
        if self.environment in {"preview", "production"}:
            if not self.platform_contract_expected_fingerprint:
                raise ValueError(
                    "Secure environments require PLATFORM_CONTRACT_EXPECTED_FINGERPRINT"
                )
            insecure_markers = (
                "development",
                "not-for-production",
                "change-before-use",
                "replace",
            )
            secrets = [*self.access_token_keys.values(), self.security_token_hmac_key]
            if any(
                secret is None
                or any(marker in secret.lower() for marker in insecure_markers)
                for secret in secrets
            ):
                raise ValueError("Production security secrets are insecure")
            if not self.security_headers_enabled or not self.hsts_enabled:
                raise ValueError(
                    "Secure environments require security headers and HSTS"
                )
            if not self.cors_allowed_origins or any(
                origin == "*" or not origin.startswith("https://")
                for origin in self.cors_allowed_origins
            ):
                raise ValueError(
                    "Secure environments require explicit HTTPS CORS origins"
                )
            if not self.allowed_hosts or "*" in self.allowed_hosts:
                raise ValueError(
                    "Secure environments require explicit trusted host names"
                )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
