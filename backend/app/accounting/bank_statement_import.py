"""Non-mutating Chase CSV/OFX/QFX normalization for historical coverage gaps."""

from __future__ import annotations

import csv
import hashlib
import io
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from app.accounting.banking_schemas import (
    BankImportPreviewRequest,
    BankStatementParseRequest,
    BankTransactionIngest,
)
from app.accounting.errors import AccountingValidation


def _date(value: str) -> date:
    text = value.strip()
    for pattern in ("%m/%d/%Y", "%m/%d/%y", "%Y-%m-%d", "%Y%m%d"):
        try:
            return (
                datetime.strptime(text[:10], pattern)
                .replace(tzinfo=timezone.utc)
                .date()
            )
        except ValueError:
            continue
    raise AccountingValidation("statement_date_invalid")


def _kind(description: str) -> str:
    value = description.casefold()
    if "transfer" in value or "online transfer" in value:
        return "transfer"
    if any(term in value for term in ("loan", "principal", "interest payment")):
        return "other"
    if any(
        term in value for term in ("deposit", "ach credit", "remote online deposit")
    ):
        return "deposit"
    return "other"


def _transaction(
    *,
    identity: str,
    posted: date,
    amount: Decimal,
    description: str,
    memo: str | None,
    acquired_at: datetime,
) -> BankTransactionIngest:
    if amount == 0:
        raise AccountingValidation("statement_zero_amount_invalid")
    canonical = "|".join(
        (identity, posted.isoformat(), str(amount), description, memo or "")
    )
    return BankTransactionIngest(
        source_system="chase_statement",
        external_transaction_id=identity,
        source_version="chase.statement.v1",
        source_digest=hashlib.sha256(canonical.encode()).hexdigest(),
        acquired_at=acquired_at,
        source_as_of=acquired_at,
        posted_date=posted,
        amount=abs(amount),
        currency="USD",
        direction="inflow" if amount > 0 else "outflow",
        kind=_kind(description),
        description=description[:500],
        memo=memo[:2000] if memo else None,
        state="posted",
    )


def _csv_rows(content: str, acquired_at: datetime) -> tuple[BankTransactionIngest, ...]:
    reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")))
    if not reader.fieldnames:
        raise AccountingValidation("statement_header_missing")
    fields = {field.strip().casefold(): field for field in reader.fieldnames}
    date_key = fields.get("posting date") or fields.get("date")
    description_key = fields.get("description") or fields.get("memo")
    amount_key = fields.get("amount")
    if not date_key or not description_key or not amount_key:
        raise AccountingValidation("statement_columns_unsupported")
    result = []
    for index, row in enumerate(reader, start=2):
        try:
            posted = _date(row[date_key])
            amount = Decimal(row[amount_key].replace(",", "").replace("$", "").strip())
        except (KeyError, AttributeError, InvalidOperation) as error:
            raise AccountingValidation(f"statement_row_invalid:{index}") from error
        description = row[description_key].strip()
        raw_identity = (
            row.get(fields.get("transaction id", ""))
            or row.get(fields.get("reference", ""))
            or ""
        ).strip()
        identity = (
            raw_identity
            or hashlib.sha256(
                "|".join((posted.isoformat(), str(amount), description)).encode()
            ).hexdigest()
        )
        memo = (
            row.get(fields.get("details", "")) or row.get(fields.get("type", "")) or ""
        ).strip() or None
        result.append(
            _transaction(
                identity=identity,
                posted=posted,
                amount=amount,
                description=description,
                memo=memo,
                acquired_at=acquired_at,
            )
        )
    return tuple(result)


def _ofx_value(block: str, tag: str) -> str | None:
    match = re.search(rf"<{tag}>\s*([^<\r\n]+)", block, flags=re.IGNORECASE)
    return match.group(1).strip() if match else None


def _ofx_rows(content: str, acquired_at: datetime) -> tuple[BankTransactionIngest, ...]:
    blocks = re.findall(
        r"<STMTTRN>(.*?)(?:</STMTTRN>|(?=<STMTTRN>)|$)",
        content,
        flags=re.IGNORECASE | re.DOTALL,
    )
    result = []
    for index, block in enumerate(blocks, start=1):
        posted_raw, amount_raw, identity = (
            _ofx_value(block, "DTPOSTED"),
            _ofx_value(block, "TRNAMT"),
            _ofx_value(block, "FITID"),
        )
        description = (
            _ofx_value(block, "NAME")
            or _ofx_value(block, "MEMO")
            or "Statement transaction"
        )
        if not posted_raw or not amount_raw or not identity:
            raise AccountingValidation(f"statement_ofx_row_invalid:{index}")
        try:
            amount = Decimal(amount_raw)
        except InvalidOperation as error:
            raise AccountingValidation(
                f"statement_ofx_amount_invalid:{index}"
            ) from error
        result.append(
            _transaction(
                identity=identity,
                posted=_date(posted_raw[:8]),
                amount=amount,
                description=description,
                memo=_ofx_value(block, "MEMO"),
                acquired_at=acquired_at,
            )
        )
    return tuple(result)


def parse_statement(request: BankStatementParseRequest) -> BankImportPreviewRequest:
    acquired_at = datetime.now(timezone.utc)
    extension = request.format.casefold()
    rows = (
        _csv_rows(request.content, acquired_at)
        if extension == "csv"
        else _ofx_rows(request.content, acquired_at)
    )
    if not rows:
        raise AccountingValidation("statement_contains_no_transactions")
    dates = tuple(row.posted_date for row in rows)
    return BankImportPreviewRequest(
        statement_identity=request.statement_identity,
        period_start=min(dates),
        period_end=max(dates),
        opening_balance=request.opening_balance,
        ending_balance=request.ending_balance,
        transactions=rows,
    )
