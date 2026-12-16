import base64
import json
from datetime import date
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from app.accounting.bank_connectivity import AccountKind
from app.accounting.bank_provider import (
    BankItemCipher,
    BankProviderError,
    PlaidReadOnlyClient,
)
from app.accounting.bank_statement_import import (
    legacy_statement_source_digest,
    parse_statement,
)
from app.accounting.banking_schemas import BankStatementParseRequest
from app.accounting.errors import AccountingValidation


def test_item_token_cipher_is_tenant_bound_and_detects_tampering(tmp_path) -> None:
    key = b"k" * 32
    path = tmp_path / "keyring.json"
    path.write_text(
        json.dumps(
            {
                "active_key_id": "k1",
                "keys": {"k1": base64.urlsafe_b64encode(key).decode()},
            }
        )
    )
    cipher = BankItemCipher.from_file(str(path))
    company_id = uuid4()
    key_id, nonce, ciphertext, digest = cipher.seal(
        company_id, "access-production-secret"
    )
    assert (
        cipher.open(
            company_id, key_id=key_id, nonce=nonce, ciphertext=ciphertext, digest=digest
        )
        == "access-production-secret"
    )
    with pytest.raises(BankProviderError, match="item_token_authentication_failed"):
        cipher.open(
            uuid4(), key_id=key_id, nonce=nonce, ciphertext=ciphertext, digest=digest
        )


@pytest.mark.asyncio
async def test_link_token_is_read_only_checking_and_requests_730_days() -> None:
    captured = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(200, json={"link_token": "link-sandbox"})

    client = PlaidReadOnlyClient(
        client_id="client",
        secret="secret",
        base_url="https://sandbox.plaid.com",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    token = await client.create_link_token(
        company_id=uuid4(),
        user_id=uuid4(),
        redirect_uri="https://app.example/callback",
        webhook_uri="https://app.example/webhook",
        days_requested=730,
    )
    assert token == "link-sandbox"
    assert captured["products"] == ["transactions"]
    assert captured["transactions"] == {"days_requested": 730}
    assert captured["account_filters"] == {
        "depository": {"account_subtypes": ["checking"]}
    }
    assert not (
        {"auth", "transfer", "payment_initiation"}
        & set(captured["products"] + captured["optional_products"])
    )
    assert captured["optional_products"] == ["balance"]


@pytest.mark.asyncio
async def test_balance_adapter_keeps_current_and_available_distinct() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "accounts": [
                    {
                        "account_id": "a1",
                        "type": "depository",
                        "subtype": "checking",
                        "name": "Operating",
                        "mask": "1234",
                        "balances": {
                            "current": 1000.25,
                            "available": 875.25,
                            "iso_currency_code": "USD",
                        },
                    }
                ]
            },
        )

    client = PlaidReadOnlyClient(
        client_id="client",
        secret="secret",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    accounts = await client.balances("opaque")
    assert accounts[0].kind is AccountKind.CHECKING
    assert accounts[0].current_balance == Decimal("1000.25")
    assert accounts[0].available_balance == Decimal("875.25")


def test_chase_csv_gap_import_is_stable_and_transfer_aware() -> None:
    request = BankStatementParseRequest(
        statement_identity="Chase 2025-01",
        format="csv",
        content="Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #\nDEBIT,01/05/2025,Online Transfer to 9876,-250.00,ACH_DEBIT,750.00,\nCREDIT,01/06/2025,Customer Deposit,400.00,ACH_CREDIT,1150.00,\n",
    )
    result = parse_statement(request)
    assert (result.period_start, result.period_end) == (
        date(2025, 1, 5),
        date(2025, 1, 6),
    )
    assert result.transactions[0].kind == "transfer"
    assert result.transactions[0].direction == "outflow"
    assert result.transactions[1].direction == "inflow"
    assert all(len(row.source_digest) == 64 for row in result.transactions)


def test_qfx_gap_import_preserves_fitid() -> None:
    content = (
        "<OFX><STMTRS><CURDEF>USD<BANKID>synthetic-bank<ACCTID>checking-1"
        "<BANKTRANLIST><DTSTART>20250101<DTEND>20250131<STMTTRN>"
        "<TRNTYPE>DEBIT<DTPOSTED>20250107120000<TRNAMT>-45.67"
        "<FITID>chase-fitid-1<NAME>Capital loan payment"
        "<MEMO>Monthly debt service</STMTTRN></BANKTRANLIST>"
        "<LEDGERBAL><BALAMT>-45.67<DTASOF>20250131</LEDGERBAL>"
        "</STMTRS></OFX>"
    )
    result = parse_statement(
        BankStatementParseRequest(
            statement_identity="statement.qfx", format="qfx", content=content
        )
    )
    assert result.transactions[0].external_transaction_id == "chase-fitid-1"
    assert result.transactions[0].amount == Decimal("45.67")
    assert result.transactions[0].direction == "outflow"


def test_csv_preserves_explicit_non_usd_currency_for_account_validation() -> None:
    request = BankStatementParseRequest(
        statement_identity="foreign.csv",
        format="csv",
        content=(
            "Posting Date,Description,Amount,Currency\n"
            "01/05/2025,Foreign transaction,10.00,EUR\n"
        ),
    )
    result = parse_statement(request)
    assert result.transactions[0].currency == "EUR"


def test_ofx_preserves_explicit_non_usd_currency_for_account_validation() -> None:
    content = (
        "<OFX><STMTRS><CURDEF>EUR<BANKID>synthetic-bank<ACCTID>checking-eur"
        "<BANKTRANLIST><DTSTART>20250101<DTEND>20250131"
        "<STMTTRN><DTPOSTED>20250107"
        "<TRNAMT>10.00<FITID>eur-1<NAME>Foreign transaction</STMTTRN>"
        "</BANKTRANLIST><LEDGERBAL><BALAMT>10.00<DTASOF>20250131"
        "</LEDGERBAL></STMTRS></OFX>"
    )
    result = parse_statement(
        BankStatementParseRequest(
            statement_identity="foreign.ofx", format="ofx", content=content
        )
    )
    assert result.transactions[0].currency == "EUR"


def test_ofx_rejects_multiple_statement_currencies() -> None:
    content = (
        "<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>USD"
        "<BANKTRANLIST><STMTTRN><DTPOSTED>20250107<TRNAMT>10.00"
        "<FITID>usd-1<NAME>US transaction</STMTTRN></BANKTRANLIST></STMTRS>"
        "</STMTTRNRS><STMTTRNRS><STMTRS><CURDEF>EUR"
        "<BANKTRANLIST><STMTTRN><DTPOSTED>20250108<TRNAMT>20.00"
        "<FITID>eur-1<NAME>European transaction</STMTTRN></BANKTRANLIST>"
        "</STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>"
    )
    with pytest.raises(AccountingValidation, match="multiple_currencies"):
        parse_statement(
            BankStatementParseRequest(
                statement_identity="multi-currency.ofx", format="ofx", content=content
            )
        )


def test_ofx_1x_unclosed_sections_reject_multiple_currencies() -> None:
    content = (
        "OFXHEADER:100\nDATA:OFXSGML\n\n<OFX><STMTRS><CURDEF>USD"
        "<BANKTRANLIST><STMTTRN><DTPOSTED>20250107<TRNAMT>10.00"
        "<FITID>usd-1<NAME>US transaction</STMTTRN></BANKTRANLIST>"
        "<STMTRS><CURDEF>EUR<BANKTRANLIST><STMTTRN><DTPOSTED>20250108"
        "<TRNAMT>20.00<FITID>eur-1<NAME>European transaction</STMTTRN>"
        "</BANKTRANLIST></OFX>"
    )
    with pytest.raises(AccountingValidation, match="multiple_currencies"):
        parse_statement(
            BankStatementParseRequest(
                statement_identity="unclosed-multi-currency.ofx",
                format="ofx",
                content=content,
            )
        )


def test_csv_fallback_identity_canonicalizes_equivalent_decimal_amounts() -> None:
    def parse(amount: str):
        return parse_statement(
            BankStatementParseRequest(
                statement_identity=f"amount-{amount}",
                format="csv",
                content=(
                    "Posting Date,Description,Amount,Currency\n"
                    f"01/05/2025,Canonical amount,{amount},USD\n"
                ),
            )
        ).transactions[0]

    short = parse("10.0")
    fixed = parse("10.00")
    assert short.external_transaction_id == fixed.external_transaction_id
    assert short.source_digest == fixed.source_digest
    assert short.related_identity == fixed.related_identity
    assert short.related_identity != short.external_transaction_id
    assert legacy_statement_source_digest(short) == legacy_statement_source_digest(
        fixed
    )


@pytest.mark.parametrize(
    "content",
    [
        "Posting Date,Description,Amount,Amount\n01/05/2025,Duplicate,10.00,10.00\n",
        "Posting Date,Description,Amount\n01/05/2025,Wide,10.00,extra\n",
        'Posting Date,Description,Amount\n01/05/2025,Bad grouping,"1,2,3"\n',
        "Posting Date,Description,Amount\n01/05/2025,Subcent,25.015\n",
        "Posting Date,Description,Amount\n01/05/2025,Overflow,10000000000000000.01\n",
        "Posting Date,Description,Amount\n01/05/2025,Bad dollar,1$2.34\n",
    ],
)
def test_csv_rejects_ambiguous_or_out_of_range_evidence(content: str) -> None:
    with pytest.raises(AccountingValidation):
        parse_statement(
            BankStatementParseRequest(
                statement_identity="invalid.csv", format="csv", content=content
            )
        )


def test_csv_digest_uses_unambiguous_versioned_field_encoding() -> None:
    def digest(description: str, details: str) -> str:
        content = (
            "Posting Date,Description,Amount,Transaction ID,Details\n"
            f'01/05/2025,"{description}",10.00,same-id,"{details}"\n'
        )
        return (
            parse_statement(
                BankStatementParseRequest(
                    statement_identity="canonical.csv", format="csv", content=content
                )
            )
            .transactions[0]
            .source_digest
        )

    assert digest("a|b", "c") != digest("a", "b|c")


@pytest.mark.parametrize("amount", ["12.345", "10000000000000000.01"])
def test_ofx_rejects_subcent_and_numeric_overflow(amount: str) -> None:
    with pytest.raises(AccountingValidation):
        parse_statement(
            BankStatementParseRequest(
                statement_identity="invalid.ofx",
                format="ofx",
                content=(
                    "<OFX><STMTRS><CURDEF>USD<ACCTID>checking-1"
                    "<BANKTRANLIST><STMTTRN><DTPOSTED>20250107"
                    f"<TRNAMT>{amount}<FITID>bad-1<NAME>Invalid"
                    "</STMTTRN></BANKTRANLIST></STMTRS></OFX>"
                ),
            )
        )


def test_ofx_digest_binds_account_and_rejects_mixed_statement_accounts() -> None:
    def parse_account(account: str):
        return parse_statement(
            BankStatementParseRequest(
                statement_identity=f"{account}.ofx",
                format="ofx",
                content=(
                    f"<OFX><STMTRS><CURDEF>USD<BANKID>synthetic-bank<ACCTID>{account}"
                    "<BANKTRANLIST><DTSTART>20250101<DTEND>20250131"
                    "<STMTTRN><DTPOSTED>20250107<TRNAMT>10.00"
                    "<FITID>same-id<NAME>Deposit</STMTTRN></BANKTRANLIST>"
                    "<LEDGERBAL><BALAMT>10.00<DTASOF>20250131</LEDGERBAL>"
                    "</STMTRS></OFX>"
                ),
            )
        ).transactions[0]

    checking_one = parse_account("checking-1")
    checking_two = parse_account("checking-2")
    assert checking_one.source_digest != checking_two.source_digest
    assert checking_one.group_key != checking_two.group_key
    mixed = (
        "<OFX><STMTRS><CURDEF>USD<ACCTID>checking-1<BANKTRANLIST>"
        "<STMTTRN><DTPOSTED>20250107<TRNAMT>10.00<FITID>one<NAME>One"
        "</STMTTRN></BANKTRANLIST></STMTRS><STMTRS><CURDEF>USD"
        "<ACCTID>checking-2<BANKTRANLIST><STMTTRN><DTPOSTED>20250108"
        "<TRNAMT>20.00<FITID>two<NAME>Two</STMTTRN></BANKTRANLIST></STMTRS></OFX>"
    )
    with pytest.raises(AccountingValidation, match="multiple_accounts"):
        parse_statement(
            BankStatementParseRequest(
                statement_identity="mixed.ofx", format="ofx", content=mixed
            )
        )
