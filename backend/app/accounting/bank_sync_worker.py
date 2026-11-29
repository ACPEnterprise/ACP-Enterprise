"""Bounded read-only bank acquisition worker.

The worker is event/schedule triggered; it does not poll continuously and it never
moves money or posts Accounting entries.
"""

from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select

from app.accounting.bank_provider import (
    BankProviderError,
    bank_provider_service,
    build_item_cipher,
    build_plaid_client,
)
from app.accounting.models import BankProviderConnection
from app.database.session import AsyncSessionFactory

LOGGER = logging.getLogger(__name__)


async def run_once() -> int:
    client, cipher = build_plaid_client(), build_item_cipher()
    async with AsyncSessionFactory() as session:
        identities = tuple(
            (
                await session.scalars(
                    select(BankProviderConnection.id).where(
                        BankProviderConnection.provider == "plaid",
                        BankProviderConnection.state == "active",
                    )
                )
            ).all()
        )
    completed = 0
    for identity in identities:
        async with AsyncSessionFactory() as session:
            connection = await session.scalar(
                select(BankProviderConnection).where(
                    BankProviderConnection.id == identity
                )
            )
            if connection is None or connection.state != "active":
                continue
            try:
                await bank_provider_service.sync_connection(
                    session,
                    connection=connection,
                    client=client,
                    cipher=cipher,
                )
                await session.commit()
                completed += 1
            except BankProviderError as error:
                await session.rollback()
                LOGGER.warning(
                    "bank sync held connection=%s code=%s", identity, error.code
                )
    return completed


if __name__ == "__main__":
    raise SystemExit(0 if asyncio.run(run_once()) >= 0 else 1)
