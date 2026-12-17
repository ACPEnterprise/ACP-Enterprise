"""Hosted read-only banking provider administration and webhook boundary."""

from __future__ import annotations

import hashlib
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from typing import Annotated
from urllib.parse import urlencode
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.bank_connectivity import assess_historical_coverage
from app.accounting.bank_provider import (
    BankProviderError,
    _consent_expiration,
    bank_provider_service,
    build_item_cipher,
    build_plaid_client,
)
from app.accounting.banking import NormalizedBankEvidence
from app.accounting.models import (
    BankAccount,
    BankProviderAccountBinding,
    BankProviderConnection,
    BankProviderWebhookReceipt,
    BankTransaction,
)
from app.core.config import settings
from app.database.session import get_database_session
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AccountingPermission
from app.platform.permissions.dependencies import require_permission

router = APIRouter(
    prefix="/api/v1/accounting/banking/provider", tags=["Accounting Banking Provider"]
)
DatabaseSession = Annotated[AsyncSession, Depends(get_database_session)]
ProviderAdmin = Annotated[
    AuthorizationContext,
    Depends(require_permission(AccountingPermission.BANK_PROVIDER_ADMIN)),
]
ProviderSync = Annotated[
    AuthorizationContext,
    Depends(require_permission(AccountingPermission.BANK_PROVIDER_SYNC)),
]


class LinkTokenResponse(BaseModel):
    link_token: str
    expiration_minutes: int = 30


class PublicTokenExchange(BaseModel):
    public_token: str = Field(min_length=16, max_length=512)


class ProviderAccountProjection(BaseModel):
    provider_account_id: str
    name: str
    mask: str
    kind: str
    currency: str


class ProviderConnectionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    provider: str
    institution_name: str
    state: str
    selected_accounts: list[dict[str, object]]
    consent_expires_at: datetime | None
    last_sync_at: datetime | None
    last_error_code: str | None


class AccountBinding(BaseModel):
    provider_account_id: str = Field(min_length=1, max_length=180)
    bank_account_id: UUID


class BindAccountsRequest(BaseModel):
    bindings: tuple[AccountBinding, ...] = Field(min_length=2, max_length=2)


class SyncResponse(BaseModel):
    added_or_updated: int
    removed: int
    pages: int
    next_cursor_digest: str
    balance_count: int


class AccountCoverageResponse(BaseModel):
    provider_account_id: str
    bank_account_id: UUID
    requested_start: date
    provider_start: date | None
    provider_end: date | None
    complete_through: date | None
    gap_start: date | None
    gap_end: date | None
    supplemental_formats: tuple[str, ...]
    state: str


def _failure(error: Exception) -> HTTPException:
    if isinstance(error, BankProviderError):
        code = error.code
        if code in {
            "exactly_two_checking_accounts_required",
            "canonical_account_binding_incomplete",
            "provider_account_not_bound",
        }:
            return HTTPException(status.HTTP_409_CONFLICT, code)
        if code in {"provider_disabled", "provider_secret_unconfigured"}:
            return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, code)
    return HTTPException(status.HTTP_502_BAD_GATEWAY, "bank_provider_unavailable")


@router.post("/link-token", response_model=LinkTokenResponse)
async def create_link_token(context: ProviderAdmin) -> LinkTokenResponse:
    try:
        token = await build_plaid_client().create_link_token(
            company_id=context.company.id,
            user_id=context.user.id,
            redirect_uri=settings.banking_oauth_redirect_uri or "",
            webhook_uri=settings.banking_webhook_uri or "",
            days_requested=settings.banking_transactions_days_requested,
        )
    except (BankProviderError, OSError, ValueError) as error:
        raise _failure(error) from error
    return LinkTokenResponse(link_token=token)


@router.get("/oauth/callback", include_in_schema=False)
async def plaid_oauth_callback(request: Request) -> RedirectResponse:
    query = urlencode({key: value for key, value in request.query_params.items()})
    destination = "/banking?plaid_oauth=resume"
    if query:
        destination += "&" + query
    response = RedirectResponse(destination, status_code=303)
    response.headers.update(
        {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
    )
    return response


@router.post(
    "/exchange",
    response_model=ProviderConnectionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def exchange_public_token(
    payload: PublicTokenExchange,
    context: ProviderAdmin,
    session: DatabaseSession,
) -> ProviderConnectionResponse:
    try:
        connection = await bank_provider_service.connect(
            session,
            company_id=context.company.id,
            user_id=context.user.id,
            public_token=payload.public_token,
            client=build_plaid_client(),
            cipher=build_item_cipher(),
        )
        await session.commit()
        return ProviderConnectionResponse.model_validate(connection)
    except (BankProviderError, OSError, ValueError, IntegrityError) as error:
        await session.rollback()
        raise _failure(error) from error


@router.get("/connections", response_model=tuple[ProviderConnectionResponse, ...])
async def list_connections(
    context: ProviderAdmin, session: DatabaseSession
) -> tuple[ProviderConnectionResponse, ...]:
    rows = await session.scalars(
        select(BankProviderConnection)
        .where(BankProviderConnection.company_id == context.company.id)
        .order_by(BankProviderConnection.created_at.desc())
    )
    return tuple(ProviderConnectionResponse.model_validate(row) for row in rows.all())


@router.post(
    "/connections/{connection_id}/bindings", response_model=ProviderConnectionResponse
)
async def bind_accounts(
    connection_id: UUID,
    payload: BindAccountsRequest,
    context: ProviderAdmin,
    session: DatabaseSession,
) -> ProviderConnectionResponse:
    connection = await session.scalar(
        select(BankProviderConnection).where(
            BankProviderConnection.id == connection_id,
            BankProviderConnection.company_id == context.company.id,
        )
    )
    if connection is None or connection.state == "revoked":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "connection_not_found")
    selected = {
        str(row["provider_account_id"]): row for row in connection.selected_accounts
    }
    provider_account_ids = {item.provider_account_id for item in payload.bindings}
    if len(provider_account_ids) != 2 or provider_account_ids != set(selected):
        raise HTTPException(status.HTTP_409_CONFLICT, "selected_accounts_mismatch")
    if len({item.bank_account_id for item in payload.bindings}) != 2:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "canonical_accounts_must_be_distinct"
        )
    for binding in payload.bindings:
        account = await session.scalar(
            select(BankAccount).where(
                BankAccount.id == binding.bank_account_id,
                BankAccount.company_id == context.company.id,
                BankAccount.account_type == "checking",
            )
        )
        if account is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "bank_account_not_found")
        session.add(
            BankProviderAccountBinding(
                id=uuid4(),
                company_id=context.company.id,
                connection_id=connection.id,
                provider_account_id=binding.provider_account_id,
                bank_account_id=account.id,
                created_by_user_id=context.user.id,
                created_at=datetime.now(timezone.utc),
            )
        )
    connection.state = "active"
    connection.updated_at = datetime.now(timezone.utc)
    await session.commit()
    return ProviderConnectionResponse.model_validate(connection)


@router.post("/connections/{connection_id}/sync", response_model=SyncResponse)
async def synchronize(
    connection_id: UUID,
    context: ProviderSync,
    session: DatabaseSession,
) -> SyncResponse:
    connection = await session.scalar(
        select(BankProviderConnection).where(
            BankProviderConnection.id == connection_id,
            BankProviderConnection.company_id == context.company.id,
        )
    )
    if connection is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "connection_not_found")
    try:
        result = await bank_provider_service.sync_connection(
            session,
            connection=connection,
            client=build_plaid_client(),
            cipher=build_item_cipher(),
        )
        await session.commit()
        return SyncResponse(**asdict(result))
    except (BankProviderError, OSError, ValueError, IntegrityError) as error:
        await session.rollback()
        raise _failure(error) from error


@router.get(
    "/connections/{connection_id}/coverage",
    response_model=tuple[AccountCoverageResponse, ...],
)
async def historical_coverage(
    connection_id: UUID,
    context: ProviderAdmin,
    session: DatabaseSession,
) -> tuple[AccountCoverageResponse, ...]:
    connection = await session.scalar(
        select(BankProviderConnection).where(
            BankProviderConnection.id == connection_id,
            BankProviderConnection.company_id == context.company.id,
        )
    )
    if connection is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "connection_not_found")
    bindings = (
        await session.scalars(
            select(BankProviderAccountBinding).where(
                BankProviderAccountBinding.company_id == context.company.id,
                BankProviderAccountBinding.connection_id == connection.id,
            )
        )
    ).all()
    today = datetime.now(ZoneInfo(context.company.timezone)).date()
    requested_start = today - timedelta(
        days=settings.banking_transactions_days_requested - 1
    )
    result = []
    for binding in bindings:
        rows = (
            await session.scalars(
                select(BankTransaction).where(
                    BankTransaction.company_id == context.company.id,
                    BankTransaction.bank_account_id == binding.bank_account_id,
                    BankTransaction.source_system == "plaid",
                )
            )
        ).all()
        evidence = tuple(
            NormalizedBankEvidence(
                external_transaction_id=row.external_transaction_id,
                related_identity=row.related_identity,
                group_key=row.group_key,
                source_version=row.source_version,
                source_digest=row.source_digest,
                acquired_at=row.acquired_at,
                source_as_of=row.source_as_of,
                posted_date=row.posted_date,
                effective_date=row.effective_date,
                amount=row.amount,
                currency=row.currency,
                direction=row.direction,
                kind=row.kind,
                description=row.description,
                memo=row.memo,
                state=row.state,
            )
            for row in rows
        )
        coverage = assess_historical_coverage(
            requested_start=requested_start, evidence=evidence, today=today
        )
        result.append(
            AccountCoverageResponse(
                provider_account_id=binding.provider_account_id,
                bank_account_id=binding.bank_account_id,
                **asdict(coverage),
            )
        )
    return tuple(result)


@router.post(
    "/connections/{connection_id}/recovery-link-token", response_model=LinkTokenResponse
)
async def recovery_link_token(
    connection_id: UUID,
    context: ProviderAdmin,
    session: DatabaseSession,
) -> LinkTokenResponse:
    connection = await session.scalar(
        select(BankProviderConnection).where(
            BankProviderConnection.id == connection_id,
            BankProviderConnection.company_id == context.company.id,
        )
    )
    if connection is None or connection.state == "revoked":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "connection_not_found")
    cipher = build_item_cipher()
    token = cipher.open(
        connection.company_id,
        key_id=connection.token_key_id,
        nonce=connection.token_nonce,
        ciphertext=connection.token_ciphertext,
        digest=connection.token_digest,
    )
    link_token = await build_plaid_client().create_link_token(
        company_id=context.company.id,
        user_id=context.user.id,
        redirect_uri=settings.banking_oauth_redirect_uri or "",
        webhook_uri=settings.banking_webhook_uri or "",
        days_requested=settings.banking_transactions_days_requested,
        access_token=token,
    )
    return LinkTokenResponse(link_token=link_token)


@router.post(
    "/connections/{connection_id}/recovery-complete",
    response_model=ProviderConnectionResponse,
)
async def recovery_complete(
    connection_id: UUID,
    context: ProviderAdmin,
    session: DatabaseSession,
) -> ProviderConnectionResponse:
    connection = await session.scalar(
        select(BankProviderConnection).where(
            BankProviderConnection.id == connection_id,
            BankProviderConnection.company_id == context.company.id,
        )
    )
    if connection is None or connection.state == "revoked":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "connection_not_found")
    cipher = build_item_cipher()
    token = cipher.open(
        connection.company_id,
        key_id=connection.token_key_id,
        nonce=connection.token_nonce,
        ciphertext=connection.token_ciphertext,
        digest=connection.token_digest,
    )
    try:
        item = await build_plaid_client().item(token)
    except (BankProviderError, OSError, ValueError) as error:
        raise _failure(error) from error
    connection.state = "active"
    connection.last_error_code = None
    connection.consent_expires_at = _consent_expiration(item)
    connection.updated_at = datetime.now(timezone.utc)
    await session.commit()
    return ProviderConnectionResponse.model_validate(connection)


@router.delete("/connections/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_connection(
    connection_id: UUID,
    context: ProviderAdmin,
    session: DatabaseSession,
) -> None:
    connection = await session.scalar(
        select(BankProviderConnection).where(
            BankProviderConnection.id == connection_id,
            BankProviderConnection.company_id == context.company.id,
        )
    )
    if connection is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "connection_not_found")
    if connection.state != "revoked":
        cipher = build_item_cipher()
        token = cipher.open(
            connection.company_id,
            key_id=connection.token_key_id,
            nonce=connection.token_nonce,
            ciphertext=connection.token_ciphertext,
            digest=connection.token_digest,
        )
        await build_plaid_client().remove_item(token)
        connection.state = "revoked"
        connection.revoked_by_user_id = context.user.id
        connection.revoked_at = datetime.now(timezone.utc)
        connection.updated_at = connection.revoked_at
        await session.commit()


@router.post("/webhooks/plaid", status_code=status.HTTP_202_ACCEPTED)
async def plaid_webhook(
    request: Request,
    session: DatabaseSession,
    plaid_verification: Annotated[
        str | None, Header(alias="Plaid-Verification")
    ] = None,
) -> dict[str, str]:
    if not plaid_verification:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "webhook_signature_required")
    body = await request.body()
    try:
        payload = await bank_provider_service.verify_webhook(
            body=body, verification=plaid_verification, client=build_plaid_client()
        )
        item_id = str(payload.get("item_id") or "")
        code = str(payload.get("webhook_code") or "")
        webhook_type = str(payload.get("webhook_type") or "")
        if not item_id or not code or not webhook_type:
            raise BankProviderError("webhook_identity_missing")
        connection = await session.scalar(
            select(BankProviderConnection).where(
                BankProviderConnection.provider == "plaid",
                BankProviderConnection.provider_item_id == item_id,
            )
        )
        if connection is None:
            return {"status": "accepted"}
        session.add(
            BankProviderWebhookReceipt(
                id=uuid4(),
                company_id=connection.company_id,
                connection_id=connection.id,
                provider="plaid",
                provider_item_id=item_id,
                webhook_type=webhook_type,
                webhook_code=code,
                body_digest=hashlib.sha256(body).hexdigest(),
                received_at=datetime.now(timezone.utc),
            )
        )
        if code in {
            "ITEM_LOGIN_REQUIRED",
            "PENDING_DISCONNECT",
            "PENDING_EXPIRATION",
        }:
            connection.state = "login_required"
            connection.last_error_code = code
            connection.updated_at = datetime.now(timezone.utc)
        await session.commit()
    except IntegrityError:
        await session.rollback()  # idempotent replay
    except (BankProviderError, OSError, ValueError) as error:
        await session.rollback()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "webhook_rejected") from error
    return {"status": "accepted"}
