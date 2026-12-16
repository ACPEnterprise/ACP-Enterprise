"""Non-mutating Chase CSV/OFX/QFX normalization for historical coverage gaps."""

from __future__ import annotations

import csv
import hashlib
import io
import json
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


def _currency(value: str | None) -> str:
    currency = (value or "USD").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise AccountingValidation("statement_currency_invalid")
    return currency


def _canonical_amount(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _validated_amount(value: str, row_index: int) -> Decimal:
    text = value.strip()
    if text.startswith("-$"):
        text = f"-{text[2:]}"
    elif text.startswith("$"):
        text = text[1:]
    elif "$" in text:
        raise AccountingValidation(f"statement_row_invalid:{row_index}")
    if not (
        re.fullmatch(r"-?\d+(?:\.\d+)?", text)
        or re.fullmatch(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?", text)
    ):
        raise AccountingValidation(f"statement_row_invalid:{row_index}")
    try:
        amount = Decimal(text.replace(",", ""))
    except InvalidOperation as error:
        raise AccountingValidation(f"statement_row_invalid:{row_index}") from error
    exponent = amount.as_tuple().exponent
    if (
        not amount.is_finite()
        or not isinstance(exponent, int)
        or exponent < -2
        or abs(amount) >= Decimal(10000000000000000)
    ):
        raise AccountingValidation(f"statement_row_amount_invalid:{row_index}")
    return amount


def _canonical_fields(*values: str) -> str:
    return json.dumps(values, ensure_ascii=False, separators=(",", ":"))


def legacy_statement_source_digest(row: BankTransactionIngest) -> str:
    identity = row.related_identity or row.external_transaction_id
    signed_amount = row.amount if row.direction == "inflow" else -row.amount
    canonical = "|".join(
        (
            identity,
            row.posted_date.isoformat(),
            _canonical_amount(signed_amount),
            row.currency,
            row.description,
            row.memo or "",
        )
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def statement_source_digest(
    row: BankTransactionIngest, *, account_identity: str | None = None
) -> str:
    """Recompute the immutable Chase statement-row digest from its semantics."""

    if row.source_system != "chase_statement":
        raise AccountingValidation("statement_source_system_invalid")
    if row.source_version not in {"chase.statement.v2", "chase.statement.v3"}:
        raise AccountingValidation("statement_source_version_invalid")
    if row.source_version == "chase.statement.v3" and not account_identity:
        raise AccountingValidation("statement_account_identity_required")
    if row.source_version == "chase.statement.v2" and account_identity is not None:
        raise AccountingValidation("statement_account_identity_unexpected")
    signed_amount = row.amount if row.direction == "inflow" else -row.amount
    fields = (
        row.source_version,
        row.external_transaction_id,
        row.posted_date.isoformat(),
        _canonical_amount(signed_amount),
        row.currency,
        row.description,
        row.memo or "",
    )
    canonical = _canonical_fields(
        *(fields + ((account_identity,) if account_identity is not None else ()))
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def statement_related_identity(row: BankTransactionIngest) -> str:
    signed_amount = row.amount if row.direction == "inflow" else -row.amount
    return hashlib.sha256(
        "|".join(
            (
                row.posted_date.isoformat(),
                _canonical_amount(signed_amount),
                row.currency,
                row.description,
            )
        ).encode()
    ).hexdigest()


def statement_v2_identity(row: BankTransactionIngest) -> str:
    signed_amount = row.amount if row.direction == "inflow" else -row.amount
    return hashlib.sha256(
        _canonical_fields(
            "chase.statement.identity.v2",
            row.posted_date.isoformat(),
            _canonical_amount(signed_amount),
            row.currency,
            row.description,
        ).encode()
    ).hexdigest()


def statement_kind(description: str) -> str:
    return _kind(description)


def _transaction(
    *,
    identity: str,
    posted: date,
    amount: Decimal,
    description: str,
    memo: str | None,
    currency: str,
    acquired_at: datetime,
    account_identity: str | None = None,
) -> BankTransactionIngest:
    if amount == 0:
        raise AccountingValidation("statement_zero_amount_invalid")
    if len(description) > 500 or (memo is not None and len(memo) > 2000):
        raise AccountingValidation("statement_row_text_unrepresentable")
    source_version = "chase.statement.v3" if account_identity else "chase.statement.v2"
    canonical_fields = (
        source_version,
        identity,
        posted.isoformat(),
        _canonical_amount(amount),
        currency,
        description,
        memo or "",
    )
    canonical = _canonical_fields(
        *(canonical_fields + ((account_identity,) if account_identity else ()))
    )
    return BankTransactionIngest(
        source_system="chase_statement",
        external_transaction_id=identity,
        source_version=source_version,
        source_digest=hashlib.sha256(canonical.encode()).hexdigest(),
        acquired_at=acquired_at,
        source_as_of=acquired_at,
        posted_date=posted,
        amount=abs(amount),
        currency=currency,
        direction="inflow" if amount > 0 else "outflow",
        kind=_kind(description),
        description=description,
        memo=memo,
        group_key=(
            f"statement-account:{hashlib.sha256(account_identity.encode()).hexdigest()}"
            if account_identity
            else None
        ),
        state="posted",
    )


def _csv_rows(content: str, acquired_at: datetime) -> tuple[BankTransactionIngest, ...]:
    reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")))
    if not reader.fieldnames:
        raise AccountingValidation("statement_header_missing")
    normalized_fields = [field.strip().casefold() for field in reader.fieldnames]
    if len(normalized_fields) != len(set(normalized_fields)):
        raise AccountingValidation("statement_header_duplicate")
    fields = {field.strip().casefold(): field for field in reader.fieldnames}
    date_key = fields.get("posting date") or fields.get("date")
    description_key = fields.get("description") or fields.get("memo")
    amount_key = fields.get("amount")
    currency_key = fields.get("currency") or fields.get("currency code")
    if not date_key or not description_key or not amount_key:
        raise AccountingValidation("statement_columns_unsupported")
    result = []
    for index, row in enumerate(reader, start=2):
        if None in row or any(value is None for value in row.values()):
            raise AccountingValidation(f"statement_row_width_invalid:{index}")
        try:
            posted = _date(row[date_key])
            amount = _validated_amount(row[amount_key], index)
        except (KeyError, AttributeError) as error:
            raise AccountingValidation(f"statement_row_invalid:{index}") from error
        description = row[description_key].strip()
        try:
            currency = _currency(row.get(currency_key) if currency_key else None)
        except (AttributeError, AccountingValidation) as error:
            raise AccountingValidation(
                f"statement_row_currency_invalid:{index}"
            ) from error
        raw_identity = (
            row.get(fields.get("transaction id", ""))
            or row.get(fields.get("reference", ""))
            or ""
        ).strip()
        legacy_identity = (
            raw_identity
            or hashlib.sha256(
                "|".join(
                    (
                        posted.isoformat(),
                        _canonical_amount(amount),
                        currency,
                        description,
                    )
                ).encode()
            ).hexdigest()
        )
        identity = (
            raw_identity
            or hashlib.sha256(
                _canonical_fields(
                    "chase.statement.identity.v2",
                    posted.isoformat(),
                    _canonical_amount(amount),
                    currency,
                    description,
                ).encode()
            ).hexdigest()
        )
        memo = (
            row.get(fields.get("details", "")) or row.get(fields.get("type", "")) or ""
        ).strip() or None
        transaction = _transaction(
            identity=identity,
            posted=posted,
            amount=amount,
            description=description,
            memo=memo,
            currency=currency,
            acquired_at=acquired_at,
        )
        if legacy_identity != identity:
            transaction = transaction.model_copy(
                update={"related_identity": legacy_identity}
            )
        result.append(transaction)
    return tuple(result)


def _ofx_value(block: str, tag: str) -> str | None:
    match = re.search(rf"<{tag}>\s*([^<\r\n]+)", block, flags=re.IGNORECASE)
    return match.group(1).strip() if match else None


def _ofx_rows(
    content: str, acquired_at: datetime, *, statement_format: str
) -> tuple[tuple[BankTransactionIngest, ...], dict[str, object]]:
    statement_sections = re.findall(
        r"<STMTRS>(.*?)(?:</STMTRS>|(?=<STMTRS>)|$)",
        content,
        flags=re.IGNORECASE | re.DOTALL,
    )
    sections = statement_sections or [content]
    section_account_identities = tuple(
        _ofx_value(section, "ACCTID") for section in sections
    )
    if any(section_account_identities) and not all(section_account_identities):
        raise AccountingValidation("statement_ofx_account_identity_missing")
    if len({value for value in section_account_identities if value}) > 1:
        raise AccountingValidation("statement_ofx_multiple_accounts")
    for tag, error in (
        ("BANKID", "statement_ofx_bank_identity_missing"),
        ("DTSTART", "statement_ofx_period_missing"),
        ("DTEND", "statement_ofx_period_missing"),
        ("BALAMT", "statement_ofx_ledger_balance_missing"),
        ("DTASOF", "statement_ofx_balance_date_missing"),
    ):
        values = tuple(_ofx_value(section, tag) for section in sections)
        if any(values) and not all(values):
            raise AccountingValidation(error)
    result = []
    row_index = 0
    account_identities: set[str] = set()
    bank_identities: set[str] = set()
    declared_starts: set[date] = set()
    declared_ends: set[date] = set()
    ledger_balances: set[str] = set()
    ledger_dates: set[date] = set()
    currencies: set[str] = set()
    for section in sections:
        currency_raw = _ofx_value(section, "CURDEF")
        if currency_raw is None:
            raise AccountingValidation("statement_ofx_currency_missing")
        currency = _currency(currency_raw)
        currencies.add(currency)
        account_identity = _ofx_value(section, "ACCTID")
        if account_identity:
            account_identities.add(account_identity)
        if len(account_identities) > 1:
            raise AccountingValidation("statement_ofx_multiple_accounts")
        bank_identity = _ofx_value(section, "BANKID")
        if bank_identity:
            bank_identities.add(bank_identity)
        start_raw = _ofx_value(section, "DTSTART")
        end_raw = _ofx_value(section, "DTEND")
        if start_raw:
            declared_starts.add(_date(start_raw[:8]))
        if end_raw:
            declared_ends.add(_date(end_raw[:8]))
        ledger_block = re.search(
            r"<LEDGERBAL>(.*?)(?:</LEDGERBAL>|$)",
            section,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if ledger_block:
            balance_raw = _ofx_value(ledger_block.group(1), "BALAMT")
            ledger_date_raw = _ofx_value(ledger_block.group(1), "DTASOF")
            if balance_raw:
                ledger_balances.add(
                    _canonical_amount(_validated_amount(balance_raw, row_index + 1))
                )
            if ledger_date_raw:
                ledger_dates.add(_date(ledger_date_raw[:8]))
        blocks = re.findall(
            r"<STMTTRN>(.*?)(?:</STMTTRN>|(?=<STMTTRN>)|$)",
            section,
            flags=re.IGNORECASE | re.DOTALL,
        )
        for block in blocks:
            row_index += 1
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
                raise AccountingValidation(f"statement_ofx_row_invalid:{row_index}")
            amount = _validated_amount(amount_raw, row_index)
            result.append(
                _transaction(
                    identity=identity,
                    posted=_date(posted_raw[:8]),
                    amount=amount,
                    description=description,
                    memo=_ofx_value(block, "MEMO"),
                    currency=currency,
                    acquired_at=acquired_at,
                    account_identity=account_identity,
                )
            )
    for values, error in (
        (bank_identities, "statement_ofx_multiple_banks"),
        (declared_starts, "statement_ofx_multiple_periods"),
        (declared_ends, "statement_ofx_multiple_periods"),
        (ledger_balances, "statement_ofx_multiple_balances"),
        (ledger_dates, "statement_ofx_multiple_balance_dates"),
        (currencies, "statement_ofx_multiple_currencies"),
    ):
        if len(values) > 1:
            raise AccountingValidation(error)
    required = (
        (account_identities, "statement_ofx_account_identity_missing"),
        (bank_identities, "statement_ofx_bank_identity_missing"),
        (declared_starts, "statement_ofx_period_missing"),
        (declared_ends, "statement_ofx_period_missing"),
        (ledger_balances, "statement_ofx_ledger_balance_missing"),
        (ledger_dates, "statement_ofx_balance_date_missing"),
        (currencies, "statement_ofx_currency_missing"),
    )
    for values, error in required:
        if not values:
            raise AccountingValidation(error)
    declared_start = next(iter(declared_starts))
    declared_end = next(iter(declared_ends))
    ledger_date = next(iter(ledger_dates))
    if declared_start > declared_end:
        raise AccountingValidation("statement_ofx_period_reversed")
    if ledger_date != declared_end:
        raise AccountingValidation("statement_ofx_balance_date_mismatch")
    if any(
        row.posted_date < declared_start or row.posted_date > declared_end
        for row in result
    ):
        raise AccountingValidation("statement_ofx_transaction_outside_period")
    evidence: dict[str, object] = {
        "contract": "chase.statement.provenance.v1",
        "format": statement_format,
        "raw_content_sha256": hashlib.sha256(content.encode()).hexdigest(),
        "account_identity": next(iter(account_identities), None),
        "bank_identity": next(iter(bank_identities), None),
        "declared_period_start": (declared_start.isoformat()),
        "declared_period_end": (declared_end.isoformat()),
        "ledger_balance": next(iter(ledger_balances), None),
        "ledger_balance_as_of": (ledger_date.isoformat()),
        "currency": next(iter(currencies), None),
    }
    return tuple(result), evidence


def parse_statement(request: BankStatementParseRequest) -> BankImportPreviewRequest:
    acquired_at = datetime.now(timezone.utc)
    extension = request.format.casefold()
    if extension == "csv":
        rows = _csv_rows(request.content, acquired_at)
        source_evidence: dict[str, object] = {
            "contract": "chase.statement.provenance.v1",
            "format": "csv",
            "raw_content_sha256": hashlib.sha256(request.content.encode()).hexdigest(),
        }
    else:
        rows, source_evidence = _ofx_rows(
            request.content, acquired_at, statement_format=extension
        )
    if not rows:
        raise AccountingValidation("statement_contains_no_transactions")
    dates = tuple(row.posted_date for row in rows)
    period_start = source_evidence.get("declared_period_start") or min(dates)
    period_end = source_evidence.get("declared_period_end") or max(dates)
    ledger_balance = source_evidence.get("ledger_balance")
    if (
        request.ending_balance is not None
        and ledger_balance is not None
        and Decimal(str(ledger_balance)) != request.ending_balance
    ):
        raise AccountingValidation("statement_ledger_balance_conflict")
    return BankImportPreviewRequest(
        statement_identity=request.statement_identity,
        period_start=period_start,
        period_end=period_end,
        opening_balance=request.opening_balance,
        ending_balance=(
            request.ending_balance
            if request.ending_balance is not None
            else Decimal(str(ledger_balance))
            if ledger_balance is not None
            else None
        ),
        source_evidence=source_evidence,
        transactions=rows,
    )
