"""list_accounts: the fan-out per item, balances, and the card columns."""

from __future__ import annotations

import httpx
import pytest

from pluggy_mcp.tools.accounts import (
    CARD_COLUMNS,
    COLUMNS,
    Account,
    AccountFetch,
    fetch_accounts,
    label_accounts,
    render_accounts,
)
from pluggy_mcp.core.client import PluggyClient

ITEM_A = "9f0d2a3e-1111-4b5c-8d7e-6f5a4b3c2d1e"
ITEM_B = "2b7c4d5e-6f70-4a81-9b2c-3d4e5f607182"
ACC_A = "02928752-2dac-421c-a6df-132d4279537b"
ACC_B = "abd0a0d9-c242-4cff-b90b-b47e1a3f241a"


def bank(**extra: object) -> dict:
    payload = {
        "id": ACC_A,
        "name": "Banco Teste",
        "type": "BANK",
        "subtype": "CHECKING_ACCOUNT",
        "currencyCode": "BRL",
        "balance": 441.33,
    }
    payload.update(extra)
    return payload


def card(**extra: object) -> dict:
    payload = {
        "id": ACC_B,
        "name": "cartao-teste",
        "type": "CREDIT",
        "subtype": "CREDIT_CARD",
        "currencyCode": "BRL",
        "balance": 18047.44,
        "creditData": {
            "creditLimit": 23700,
            "availableCreditLimit": 992.56,
            "balanceCloseDate": "2026-12-16",
            "balanceDueDate": "2026-12-23",
        },
    }
    payload.update(extra)
    return payload


def account(**extra: object) -> Account:
    fields: dict = {
        "account_id": ACC_A,
        "item_id": ITEM_A,
        "name": "Banco Teste",
        "kind": "BANK",
        "subtype": "CHECKING_ACCOUNT",
        "currency": "BRL",
        "balance": 100.0,
    }
    fields.update(extra)
    return Account(**fields)


def listing(*records: dict) -> httpx.Response:
    return httpx.Response(200, json={"results": list(records), "total": len(records), "totalPages": 1})


def client(stub) -> PluggyClient:
    return PluggyClient("id", "secret", transport=stub.transport)


# fetching


async def test_accounts_are_read_per_item(stub) -> None:
    """/accounts answers 400 without an itemId, so it must be a fan-out."""
    stub.on("/accounts", listing(bank()), listing(card()))

    fetch = await fetch_accounts(client(stub), [ITEM_A, ITEM_B])

    assert len(fetch.accounts) == 2
    assert not fetch.failures
    item_params = {call.url.params.get("itemId") for call in stub.data_calls}
    assert item_params == {ITEM_A, ITEM_B}


async def test_each_account_remembers_its_item(stub) -> None:
    stub.on("/accounts", listing(bank()))

    fetch = await fetch_accounts(client(stub), [ITEM_A])

    assert fetch.accounts[0].item_id == ITEM_A


async def test_one_broken_item_does_not_sink_the_others(stub) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth":
            return httpx.Response(200, json={"apiKey": "k"})
        if request.url.params.get("itemId") == ITEM_B:
            return httpx.Response(404, json={"code": "ITEM_NOT_FOUND", "message": "nope"})
        return listing(bank())

    api = PluggyClient("id", "secret", transport=httpx.MockTransport(handle))
    fetch = await fetch_accounts(api, [ITEM_A, ITEM_B])

    assert len(fetch.accounts) == 1
    assert len(fetch.failures) == 1
    assert ITEM_B in fetch.failures[0]


async def test_bad_credentials_fail_the_whole_call(stub) -> None:
    """Otherwise one wrong secret reads as every bank being broken at once."""
    from pluggy_mcp.core.client import AuthError

    stub.fail_auth(401, code="CLIENT_KEYS_UNAUTHORIZED")

    with pytest.raises(AuthError):
        await fetch_accounts(client(stub), [ITEM_A, ITEM_B])


async def test_credit_data_survives_the_parse(stub) -> None:
    stub.on("/accounts", listing(card()))

    fetch = await fetch_accounts(client(stub), [ITEM_A])

    assert fetch.accounts[0].is_card
    assert fetch.accounts[0].credit["creditLimit"] == 23700


async def test_a_missing_balance_is_none_not_zero(stub) -> None:
    stub.on("/accounts", listing(bank(balance=None)))

    fetch = await fetch_accounts(client(stub), [ITEM_A])

    assert fetch.accounts[0].balance is None


# labels


def test_labels_use_names_not_uuids() -> None:
    labels = label_accounts([account(name="Nubank")])

    assert labels[ACC_A] == "Nubank"


def test_colliding_names_are_disambiguated() -> None:
    """Two Santander accounts would otherwise be indistinguishable in a row."""
    labels = label_accounts(
        [
            account(account_id=ACC_A, name="Banco Santander"),
            account(account_id=ACC_B, name="Banco Santander"),
        ]
    )

    assert labels[ACC_A] != labels[ACC_B]
    assert ACC_A[:4] in labels[ACC_A]


def test_a_nameless_account_falls_back_to_its_id() -> None:
    labels = label_accounts([account(name="")])

    assert labels[ACC_A] == ACC_A


# rendering


def test_the_table_carries_every_column() -> None:
    fetch = AccountFetch(accounts=[account()])

    out = render_accounts(fetch)

    assert "\t".join(COLUMNS) in out
    assert ACC_A in out


def test_card_columns_appear_only_when_a_card_is_present() -> None:
    bank_only = render_accounts(AccountFetch(accounts=[account()])).splitlines()[0]
    with_card = render_accounts(
        AccountFetch(
            accounts=[
                account(),
                account(
                    account_id=ACC_B,
                    kind="CREDIT",
                    subtype="CREDIT_CARD",
                    credit={"creditLimit": 300, "balanceDueDate": "2026-12-23"},
                ),
            ]
        )
    ).splitlines()[0]

    # The header, not the whole output: the footer prose mentions limits too.
    for column in CARD_COLUMNS:
        assert column not in bank_only
        assert column in with_card


def test_a_bank_row_leaves_the_card_columns_empty_not_misaligned() -> None:
    out = render_accounts(
        AccountFetch(
            accounts=[
                account(),
                account(account_id=ACC_B, kind="CREDIT", subtype="CREDIT_CARD", credit={}),
            ]
        )
    )
    header, bank_row, card_row = out.splitlines()[:3]

    assert header.count("\t") == bank_row.count("\t") == card_row.count("\t")


def test_a_failed_item_is_warned_about_before_the_data() -> None:
    fetch = AccountFetch(accounts=[account()], failures=[f"{ITEM_B}: HTTP 404"])

    out = render_accounts(fetch)
    lines = out.splitlines()

    assert "WARNING" in lines[0]
    assert "incomplete" in lines[0]
    assert lines.index("\t".join(COLUMNS)) > 0


def test_a_zero_balance_is_called_out_as_possibly_unreported() -> None:
    """Measured live: a MeuPluggy proxy passes transactions without a balance,
    which arrives as 0.00 and reads exactly like an empty account."""
    out = render_accounts(AccountFetch(accounts=[account(balance=0.0)]))

    assert "0.00" in out
    assert "before calling the account empty" in out


def test_a_missing_balance_is_called_unknown_not_zero() -> None:
    out = render_accounts(AccountFetch(accounts=[account(balance=None)]))

    assert "not as zero" in out


def test_a_healthy_table_carries_no_balance_caveat() -> None:
    out = render_accounts(AccountFetch(accounts=[account(balance=12.5)]))

    assert "not as zero" not in out
    assert "before calling the account empty" not in out


def test_no_accounts_explains_the_authorisation_cause() -> None:
    out = render_accounts(AccountFetch())

    assert "not included" in out
    assert "meu.pluggy.ai" in out


def test_a_cards_balance_is_explained_as_debt() -> None:
    out = render_accounts(AccountFetch(accounts=[account()]))

    assert "what is owed, not money available" in out


def test_the_count_names_accounts_and_connections() -> None:
    out = render_accounts(
        AccountFetch(accounts=[account(), account(account_id=ACC_B, item_id=ITEM_B)])
    )

    assert "2 account(s) across 2 connection(s)" in out
