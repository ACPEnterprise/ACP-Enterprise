"""Plaid read-only runtime, encrypted Item custody, and resumable synchronization."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import jwt
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.bank_connectivity import (
    AccountKind,
    ProviderAccount,
    ProviderTransaction,
    SyncPage,
    _normalize,
)
from app.accounting.models import (
    BankAccount,
    BankProviderAccountBinding,
    BankProviderBalanceSnapshot,
    BankProviderConnection,
    BankTransaction,
)
from app.core.config import Settings, get_settings


class BankProviderError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _read_secret(path: str | None) -> str:
    if not path:
        raise BankProviderError("provider_secret_unconfigured")
    value = Path(path).read_text(encoding="utf-8").strip()
    if not value:
        raise BankProviderError("provider_secret_empty")
    return value


class BankItemCipher:
    def __init__(self, *, active_key_id: str, keys: dict[str, bytes]) -> None:
        if active_key_id not in keys or len(keys[active_key_id]) != 32:
            raise BankProviderError("item_token_key_unavailable")
        self.active_key_id = active_key_id
        self.keys = keys

    @classmethod
    def from_file(cls, path: str | None) -> BankItemCipher:
        if not path:
            raise BankProviderError("item_token_key_unconfigured")
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
            active = str(payload["active_key_id"])
            keys = {
                str(key): base64.urlsafe_b64decode(str(value))
                for key, value in dict(payload["keys"]).items()
            }
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            json.JSONDecodeError,
        ) as error:
            raise BankProviderError("item_token_key_invalid") from error
        return cls(active_key_id=active, keys=keys)

    def seal(self, company_id: UUID, value: str) -> tuple[str, bytes, bytes, str]:
        nonce = os.urandom(12)
        plaintext = value.encode()
        ciphertext = AESGCM(self.keys[self.active_key_id]).encrypt(
            nonce, plaintext, str(company_id).encode()
        )
        return (
            self.active_key_id,
            nonce,
            ciphertext,
            hashlib.sha256(plaintext).hexdigest(),
        )

    def open(
        self,
        company_id: UUID,
        *,
        key_id: str,
        nonce: bytes,
        ciphertext: bytes,
        digest: str,
    ) -> str:
        key = self.keys.get(key_id)
        if key is None:
            raise BankProviderError("item_token_key_unavailable")
        try:
            plaintext = AESGCM(key).decrypt(nonce, ciphertext, str(company_id).encode())
        except Exception as error:
            raise BankProviderError("item_token_authentication_failed") from error
        if hashlib.sha256(plaintext).hexdigest() != digest:
            raise BankProviderError("item_token_digest_mismatch")
        return plaintext.decode()


class PlaidReadOnlyClient:
    def __init__(
        self,
        *,
        client_id: str,
        secret: str,
        base_url: str = "https://production.plaid.com",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.client_id = client_id
        self.secret = secret
        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.AsyncClient(timeout=30, follow_redirects=False)

    async def _post(self, path: str, payload: dict[str, object]) -> dict[str, Any]:
        try:
            response = await self.client.post(
                self.base_url + path,
                json={"client_id": self.client_id, "secret": self.secret, **payload},
            )
        except httpx.HTTPError as error:
            raise BankProviderError("provider_transport_failed") from error
        try:
            body = response.json()
        except ValueError as error:
            raise BankProviderError("provider_response_invalid") from error
        if response.status_code != 200 or not isinstance(body, dict):
            code = body.get("error_code") if isinstance(body, dict) else None
            raise BankProviderError(str(code or "provider_request_failed"))
        return body

    async def create_link_token(
        self,
        *,
        company_id: UUID,
        user_id: UUID,
        redirect_uri: str,
        webhook_uri: str,
        days_requested: int,
        access_token: str | None = None,
    ) -> str:
        payload: dict[str, object] = {
            "client_name": "TwelveHats",
            "language": "en",
            "country_codes": ["US"],
            "redirect_uri": redirect_uri,
            "webhook": webhook_uri,
            "user": {"client_user_id": f"{company_id}:{user_id}"},
        }
        if access_token:
            payload["access_token"] = access_token
        else:
            payload.update(
                {
                    "products": ["transactions"],
                    "optional_products": ["balance"],
                    "transactions": {"days_requested": days_requested},
                    "account_filters": {
                        "depository": {"account_subtypes": ["checking"]}
                    },
                }
            )
        body = await self._post("/link/token/create", payload)
        token = body.get("link_token")
        if not isinstance(token, str):
            raise BankProviderError("link_token_missing")
        return token

    async def exchange(self, public_token: str) -> tuple[str, str]:
        body = await self._post(
            "/item/public_token/exchange", {"public_token": public_token}
        )
        token, item_id = body.get("access_token"), body.get("item_id")
        if not isinstance(token, str) or not isinstance(item_id, str):
            raise BankProviderError("token_exchange_invalid")
        return token, item_id

    async def item(self, access_token: str) -> dict[str, Any]:
        return await self._post("/item/get", {"access_token": access_token})

    async def balances(self, access_token: str) -> tuple[ProviderAccount, ...]:
        body = await self._post("/accounts/balance/get", {"access_token": access_token})
        now = datetime.now(timezone.utc)
        result = []
        for row in body.get("accounts", []):
            if row.get("type") != "depository" or row.get("subtype") != "checking":
                continue
            balances = row.get("balances") or {}
            current = balances.get("current")
            if current is None:
                raise BankProviderError("balance_current_missing")
            result.append(
                ProviderAccount(
                    str(row["account_id"]),
                    str(row.get("official_name") or row.get("name") or "Checking"),
                    str(row.get("mask") or "unknown"),
                    AccountKind.CHECKING,
                    str(balances.get("iso_currency_code") or "USD"),
                    Decimal(str(current)),
                    Decimal(str(balances["available"]))
                    if balances.get("available") is not None
                    else None,
                    now,
                )
            )
        return tuple(result)

    async def institution(self, institution_id: str) -> str:
        body = await self._post(
            "/institutions/get_by_id",
            {"institution_id": institution_id, "country_codes": ["US"]},
        )
        name = (body.get("institution") or {}).get("name")
        if not isinstance(name, str) or not name.strip():
            raise BankProviderError("institution_identity_missing")
        return name.strip()

    async def sync(self, access_token: str, cursor: str | None) -> SyncPage:
        payload: dict[str, object] = {"access_token": access_token, "count": 500}
        if cursor:
            payload["cursor"] = cursor
        body = await self._post("/transactions/sync", payload)
        as_of = datetime.now(timezone.utc)

        def transaction(row: dict[str, Any]) -> ProviderTransaction:
            category = row.get("personal_finance_category") or {}
            return ProviderTransaction(
                str(row["transaction_id"]),
                str(row["account_id"]),
                Decimal(str(row["amount"])),
                str(row.get("iso_currency_code") or "USD"),
                date.fromisoformat(str(row["date"])),
                date.fromisoformat(str(row["authorized_date"]))
                if row.get("authorized_date")
                else None,
                str(
                    row.get("original_description") or row.get("name") or "Transaction"
                ),
                bool(row.get("pending")),
                str(row["pending_transaction_id"])
                if row.get("pending_transaction_id")
                else None,
                str(category.get("primary")) if category.get("primary") else None,
                str(row["merchant_name"]) if row.get("merchant_name") else None,
            )

        return SyncPage(
            tuple(transaction(row) for row in body.get("added", [])),
            tuple(transaction(row) for row in body.get("modified", [])),
            tuple(str(row["transaction_id"]) for row in body.get("removed", [])),
            str(body["next_cursor"]),
            bool(body.get("has_more")),
            str(body.get("request_id") or "unavailable"),
            as_of,
        )

    async def remove_item(self, access_token: str) -> None:
        await self._post("/item/remove", {"access_token": access_token})

    async def verification_key(self, key_id: str) -> dict[str, Any]:
        body = await self._post("/webhook_verification_key/get", {"key_id": key_id})
        key = body.get("key")
        if not isinstance(key, dict):
            raise BankProviderError("webhook_key_invalid")
        return key


def build_plaid_client(settings: Settings | None = None) -> PlaidReadOnlyClient:
    value = settings or get_settings()
    if not value.banking_provider_enabled:
        raise BankProviderError("provider_disabled")
    return PlaidReadOnlyClient(
        client_id=_read_secret(value.banking_plaid_client_id_file),
        secret=_read_secret(value.banking_plaid_secret_file),
    )


def build_item_cipher(settings: Settings | None = None) -> BankItemCipher:
    return BankItemCipher.from_file(
        (settings or get_settings()).banking_item_token_key_file
    )


@dataclass(frozen=True, slots=True)
class SyncResult:
    added_or_updated: int
    removed: int
    pages: int
    next_cursor_digest: str
    balance_count: int


class BankProviderService:
    async def connect(
        self,
        session: AsyncSession,
        *,
        company_id: UUID,
        user_id: UUID,
        public_token: str,
        client: PlaidReadOnlyClient,
        cipher: BankItemCipher,
    ) -> BankProviderConnection:
        access_token, item_id = await client.exchange(public_token)
        item, accounts = (
            await client.item(access_token),
            await client.balances(access_token),
        )
        institution_id = str((item.get("item") or {}).get("institution_id") or "")
        institution_name = await client.institution(institution_id)
        if "chase" not in institution_name.casefold():
            raise BankProviderError("chase_institution_required")
        if len(accounts) != 2:
            raise BankProviderError("exactly_two_checking_accounts_required")
        key_id, nonce, ciphertext, digest = cipher.seal(company_id, access_token)
        connection = BankProviderConnection(
            id=uuid4(),
            company_id=company_id,
            provider="plaid",
            provider_item_id=item_id,
            institution_id=institution_id,
            institution_name=institution_name,
            token_key_id=key_id,
            token_nonce=nonce,
            token_ciphertext=ciphertext,
            token_digest=digest,
            selected_accounts=[
                {
                    "provider_account_id": value.provider_account_id,
                    "name": value.name,
                    "mask": value.mask,
                    "kind": value.kind.value,
                    "currency": value.currency,
                }
                for value in accounts
            ],
            consent_expires_at=_consent_expiration(item),
            state="pending_account_binding",
            created_by_user_id=user_id,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        session.add(connection)
        await session.flush()
        return connection

    async def sync_connection(
        self,
        session: AsyncSession,
        *,
        connection: BankProviderConnection,
        client: PlaidReadOnlyClient,
        cipher: BankItemCipher,
        max_pages: int = 100,
    ) -> SyncResult:
        if connection.state not in {"active", "pending_account_binding"}:
            raise BankProviderError("connection_not_syncable")
        token = cipher.open(
            connection.company_id,
            key_id=connection.token_key_id,
            nonce=connection.token_nonce,
            ciphertext=connection.token_ciphertext,
            digest=connection.token_digest,
        )
        cursor = None
        if connection.sync_cursor_ciphertext is not None:
            cursor = cipher.open(
                connection.company_id,
                key_id=connection.token_key_id,
                nonce=connection.sync_cursor_nonce or b"",
                ciphertext=connection.sync_cursor_ciphertext,
                digest=connection.sync_cursor_digest or "",
            )
        binding_rows = (
            await session.execute(
                select(BankProviderAccountBinding, BankAccount)
                .join(
                    BankAccount,
                    BankAccount.id == BankProviderAccountBinding.bank_account_id,
                )
                .where(
                    BankProviderAccountBinding.company_id == connection.company_id,
                    BankProviderAccountBinding.connection_id == connection.id,
                    BankAccount.company_id == connection.company_id,
                )
            )
        ).all()
        accounts = {
            binding.provider_account_id: account for binding, account in binding_rows
        }
        selected = {
            str(row["provider_account_id"]) for row in connection.selected_accounts
        }
        if set(accounts) != selected:
            raise BankProviderError("canonical_account_binding_incomplete")
        pages = changed = removed_count = 0
        while pages < max_pages:
            page = await client.sync(token, cursor)
            pages += 1
            if not page.next_cursor or page.next_cursor == cursor:
                raise BankProviderError("sync_cursor_did_not_advance")
            for provider_row in page.added + page.modified:
                account = accounts.get(provider_row.account_id)
                if account is None:
                    raise BankProviderError("provider_account_not_bound")
                evidence = _normalize(provider_row, page.as_of)
                prior = await session.scalar(
                    select(BankTransaction).where(
                        BankTransaction.company_id == connection.company_id,
                        BankTransaction.bank_account_id == account.id,
                        BankTransaction.source_system == "plaid",
                        BankTransaction.external_transaction_id
                        == evidence.external_transaction_id,
                    )
                )
                if prior is None:
                    session.add(
                        BankTransaction(
                            id=uuid4(),
                            company_id=connection.company_id,
                            bank_account_id=account.id,
                            source_system="plaid",
                            **asdict(evidence),
                        )
                    )
                    changed += 1
                elif prior.source_digest != evidence.source_digest:
                    prior.prior_source_digest = prior.source_digest
                    for field in (
                        "source_version",
                        "source_digest",
                        "acquired_at",
                        "source_as_of",
                        "posted_date",
                        "effective_date",
                        "amount",
                        "currency",
                        "direction",
                        "kind",
                        "description",
                        "memo",
                        "state",
                        "related_identity",
                        "group_key",
                    ):
                        setattr(prior, field, getattr(evidence, field))
                    prior.updated_at = page.as_of
                    changed += 1
            removed_count += len(page.removed_ids)
            cursor = page.next_cursor
            if not page.has_more:
                break
        else:
            raise BankProviderError("sync_page_limit_exceeded")
        key_id, nonce, ciphertext, digest = cipher.seal(
            connection.company_id, cursor or ""
        )
        if key_id != connection.token_key_id:
            raise BankProviderError("key_rotation_required_before_sync")
        connection.sync_cursor_nonce = nonce
        connection.sync_cursor_ciphertext = ciphertext
        connection.sync_cursor_digest = digest
        connection.last_sync_at = datetime.now(timezone.utc)
        connection.last_error_code = None
        connection.updated_at = connection.last_sync_at
        balances = await client.balances(token)
        for value in balances:
            account = accounts[value.provider_account_id]
            payload = {
                "account": value.provider_account_id,
                "current": str(value.current_balance),
                "available": str(value.available_balance),
                "currency": value.currency,
                "as_of": value.balance_as_of.isoformat(),
            }
            session.add(
                BankProviderBalanceSnapshot(
                    id=uuid4(),
                    company_id=connection.company_id,
                    bank_account_id=account.id,
                    current_balance=value.current_balance,
                    available_balance=value.available_balance,
                    currency=value.currency,
                    source_as_of=value.balance_as_of,
                    source_digest=hashlib.sha256(
                        json.dumps(payload, sort_keys=True).encode()
                    ).hexdigest(),
                    created_at=datetime.now(timezone.utc),
                )
            )
        return SyncResult(changed, removed_count, pages, digest, len(balances))

    async def verify_webhook(
        self,
        *,
        body: bytes,
        verification: str,
        client: PlaidReadOnlyClient,
    ) -> dict[str, Any]:
        try:
            header = jwt.get_unverified_header(verification)
            if header.get("alg") != "ES256" or not isinstance(header.get("kid"), str):
                raise BankProviderError("webhook_algorithm_invalid")
            jwk = await client.verification_key(header["kid"])
            if jwk.get("alg") != "ES256" or jwk.get("expired_at") is not None:
                raise BankProviderError("webhook_key_invalid")
            key: Any = jwt.algorithms.ECAlgorithm.from_jwk(jwk)
            claims = jwt.decode(
                verification,
                key=key,
                algorithms=["ES256"],
                options={"verify_aud": False},
            )
            if claims.get("request_body_sha256") != hashlib.sha256(body).hexdigest():
                raise BankProviderError("webhook_body_mismatch")
            payload = json.loads(body)
        except BankProviderError:
            raise
        except Exception as error:
            raise BankProviderError("webhook_verification_failed") from error
        if not isinstance(payload, dict):
            raise BankProviderError("webhook_payload_invalid")
        return payload


def _consent_expiration(item: dict[str, Any]) -> datetime | None:
    value = (item.get("item") or {}).get("consent_expiration_time")
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as error:
        raise BankProviderError("consent_expiration_invalid") from error


bank_provider_service = BankProviderService()
