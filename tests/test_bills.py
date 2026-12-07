"""list_credit_card_bills: the fan-out, the four-decimal noise, and the traps."""

from __future__ import annotations

import httpx
import pytest

from pluggy_mcp.tools.accounts import Account
from pluggy_mcp.tools.bills import (
    BILL_COLUMNS,
    Bill,
    BillFetch,
    fetch_bills,
    render_bills,
)
from pluggy_mcp.core.client import AuthError, PluggyClient

CARD_A = "da4ebf72-fae6-4a84-a42c-bf8596e7db9c"
CARD_B = "e3a62359-2dc0-47a6-9b86-dddcc7ce28f8"
BANK = "e9d2b5a3-ffbd-4c22-8673-48284ea967f3"
ITEM = "9f0d2a3e-1111-4b5c-8d7e-6f5a4b3c2d1e"


def card(account_id: str = CARD_A, name: str = "croma") -> Account:
    return Account(
        account_id=account_id, item_id=ITEM, name=name, kind="CREDIT",
        subtype="CREDIT_CARD", currency="BRL", balance=18047.44,
    )


def bank() -> Account:
    return Account(
        account_id=BANK, item_id=ITEM, name="Nubank", kind="BANK",
        subtype="CHECKING_ACCOUNT", currency="BRL", balance=441.33,
    )


def raw_bill(**extra: object) -> dict:
    payload = {
        "id": "8ccc4d31-c5a2-48c6-be6e-5a98fcaca477",
        "dueDate": "2026-11-23T00:00:00.000Z",
        "billClosingDate": "2026-11-14T00:00:00.000Z",
        "totalAmount": 851.1458,
        "totalAmountCurrencyCode": "BRL",
        "minimumPaymentAmount": 0,
        "allowsInstallments": True,
        "financeCharges": [],
        "payments": [],
    }
    payload.update(extra)
    return payload


def bill(**extra: object) -> Bill:
    fields: dict = {
        "bill_id": "8ccc4d31-c5a2-48c6-be6e-5a98fcaca477",
        "card": "croma",
        "account_id": CARD_A,
        "due_date": "2026-11-23",
        "closing_date": "2026-11-14",
        "total": 851.1458,
        "currency": "BRL",
        "minimum": 0.0,
        "installments": True,
    }
    fields.update(extra)
    return Bill(**fields)


def page(*records: dict) -> httpx.Response:
    return httpx.Response(
        200, json={"results": list(records), "total": len(records), "totalPages": 1, "page": 1}
    )


def client(stub) -> PluggyClient:
    return PluggyClient("id", "secret", transport=stub.transport)


# fetching


async def test_bills_are_read_per_card(stub) -> None:
    """/bills answers 400 without an accountId, so it must be a fan-out."""
    stub.on("/bills", page(raw_bill()), page(raw_bill(id="other")))

    fetch = await fetch_bills(
        client(stub), [card(CARD_A), card(CARD_B, "elite")],
        labels={CARD_A: "croma", CARD_B: "elite"}, max_rows=800,
    )

    assert len(fetch.bills) == 2
    assert {c.url.params.get("accountId") for c in stub.data_calls} == {CARD_A, CARD_B}


async def test_bank_accounts_are_never_asked_for_bills(stub) -> None:
    stub.on("/bills", page(raw_bill()))

    fetch = await fetch_bills(client(stub), [bank()], labels={}, max_rows=800)

    assert fetch.bills == []
    assert stub.data_calls == []


async def test_bills_come_back_newest_due_date_first(stub) -> None:
    stub.on("/bills", page(
        raw_bill(id="a", dueDate="2026-09-21T00:00:00.000Z"),
        raw_bill(id="b", dueDate="2026-11-23T00:00:00.000Z"),
        raw_bill(id="c", dueDate="2026-10-21T00:00:00.000Z"),
    ))

    fetch = await fetch_bills(client(stub), [card()], labels={CARD_A: "croma"}, max_rows=800)

    assert [b.due_date for b in fetch.bills] == ["2026-11-23", "2026-10-21", "2026-09-21"]


async def test_recent_keeps_the_newest_and_marks_truncation(stub) -> None:
    stub.on("/bills", page(
        raw_bill(id="a", dueDate="2026-09-21T00:00:00.000Z"),
        raw_bill(id="b", dueDate="2026-11-23T00:00:00.000Z"),
        raw_bill(id="c", dueDate="2026-10-21T00:00:00.000Z"),
    ))

    fetch = await fetch_bills(
        client(stub), [card()], labels={CARD_A: "croma"}, max_rows=800, recent=2
    )

    assert [b.due_date for b in fetch.bills] == ["2026-11-23", "2026-10-21"]
    assert fetch.truncated


async def test_pluggys_own_count_is_kept(stub) -> None:
    """Unlike /v2/transactions, /bills carries a total, so truncation can state it."""
    stub.on("/bills", httpx.Response(
        200, json={"results": [raw_bill()], "total": 20, "totalPages": 1, "page": 1}
    ))

    fetch = await fetch_bills(client(stub), [card()], labels={CARD_A: "croma"}, max_rows=800)

    assert fetch.total == 20


async def test_one_broken_card_does_not_sink_the_other(stub) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth":
            return httpx.Response(200, json={"apiKey": "k"})
        if request.url.params.get("accountId") == CARD_B:
            return httpx.Response(500, json={"message": "boom"})
        return page(raw_bill())

    api = PluggyClient("id", "secret", transport=httpx.MockTransport(handle))
    fetch = await fetch_bills(
        api, [card(CARD_A), card(CARD_B, "elite")],
        labels={CARD_A: "croma", CARD_B: "elite"}, max_rows=800,
    )

    assert len(fetch.bills) == 1
    assert len(fetch.failures) == 1
    assert "elite" in fetch.failures[0]


async def test_bad_credentials_fail_the_whole_call(stub) -> None:
    stub.fail_auth(401, code="CLIENT_KEYS_UNAUTHORIZED")

    with pytest.raises(AuthError):
        await fetch_bills(client(stub), [card()], labels={}, max_rows=800)


async def test_nested_charges_and_payments_survive(stub) -> None:
    stub.on("/bills", page(raw_bill(
        financeCharges=[{"type": "LATE_PAYMENT_FEE", "amount": 12.5, "currencyCode": "BRL"}],
        payments=[{"paymentDate": "2026-11-18T00:00:00.000Z", "amount": 851.15,
                   "currencyCode": "BRL", "valueType": "FULL_PAYMENT",
                   "paymentMode": "DEBIT_ACCOUNT"}],
    )))

    fetch = await fetch_bills(client(stub), [card()], labels={CARD_A: "croma"}, max_rows=800)

    assert fetch.bills[0].charges[0]["type"] == "LATE_PAYMENT_FEE"
    assert fetch.bills[0].payments[0]["amount"] == 851.15


# the four-decimal noise


@pytest.mark.parametrize(
    "total, shown",
    [
        (851.1458, "851.15"),
        (0.0029, "0.00"),
        (-0.0003, "0.00"),
        (0.0035, "0.00"),
        (-91.3846, "-91.38"),
        (0, "0.00"),
    ],
)
def test_four_decimal_totals_are_rounded_to_money(total: float, shown: str) -> None:
    """Measured: every one of 20 live bills carried four decimal places, and a
    settled bill arrives as 0.0029 rather than 0."""
    out = render_bills(BillFetch(bills=[bill(total=total)]))
    row = out.splitlines()[1].split("\t")

    assert row[BILL_COLUMNS.index("total")] == shown


def test_a_settled_bill_never_renders_as_negative_zero() -> None:
    out = render_bills(BillFetch(bills=[bill(total=-0.0003)]))

    assert "-0.00" not in out


def test_a_missing_total_is_a_dash_not_a_zero() -> None:
    out = render_bills(BillFetch(bills=[bill(total=None)]))
    row = out.splitlines()[1].split("\t")

    assert row[BILL_COLUMNS.index("total")] == "-"


# rendering


def test_the_table_carries_every_column() -> None:
    out = render_bills(BillFetch(bills=[bill()]))

    assert "\t".join(BILL_COLUMNS) in out


def test_charges_and_payments_are_separate_tables_only_when_present() -> None:
    plain = render_bills(BillFetch(bills=[bill()]))
    rich = render_bills(BillFetch(bills=[bill(
        charges=[{"type": "IOF", "amount": 3.2, "currencyCode": "BRL", "additionalInfo": "x"}],
        payments=[{"paymentDate": "2026-11-18", "amount": 851.15, "currencyCode": "BRL",
                   "valueType": "FULL_PAYMENT", "paymentMode": "DEBIT_ACCOUNT"}],
    )]))

    assert "finance charges" not in plain
    assert "payments recorded" not in plain
    assert "finance charges" in rich
    assert "payments recorded" in rich


def test_the_total_is_never_presented_as_a_sum_of_purchases() -> None:
    """Measured over 20 bills: grouping transactions by billId reproduced the
    total on none of them, so the tool must say so wherever it reports one."""
    out = render_bills(BillFetch(bills=[bill()]))

    assert "NOT the sum of that cycle's purchases" in out
    assert "reproduces it on none" in out


def test_payments_are_never_presented_as_settling_their_bill() -> None:
    out = render_bills(BillFetch(bills=[bill(payments=[
        {"paymentDate": "2026-11-18", "amount": 851.15, "currencyCode": "BRL",
         "valueType": "FULL_PAYMENT", "paymentMode": "DEBIT_ACCOUNT"},
    ])]))

    assert "not necessarily a payment OF that bill" in out
    assert "Never compute an amount still owed" in out


def test_the_payments_caveat_is_absent_when_no_payments_are_shown() -> None:
    out = render_bills(BillFetch(bills=[bill()]))

    assert "payment OF that bill" not in out


def test_a_negative_total_is_explained_as_a_credit() -> None:
    out = render_bills(BillFetch(bills=[bill(total=-91.3846)]))

    assert "credit balance" in out
    assert "not a debt" in out


def test_late_payment_charges_are_called_out_when_present() -> None:
    out = render_bills(BillFetch(bills=[bill(charges=[
        {"type": "LATE_PAYMENT_INTEREST", "amount": 40.0, "currencyCode": "BRL"},
    ])]))

    assert "LATE_PAYMENT" in out
    assert "expensive" in out


def test_truncation_states_pluggys_real_count() -> None:
    """/bills is page-numbered and carries a total, so unlike transactions the
    real count can be given."""
    out = render_bills(BillFetch(bills=[bill()], total=20, truncated=True))

    assert "1 of 20 bills are shown" in out.splitlines()[0]


def test_a_failed_card_is_warned_about_before_the_data() -> None:
    out = render_bills(BillFetch(bills=[bill()], failures=["elite: HTTP 500"]))
    lines = out.splitlines()

    assert "WARNING" in lines[0]
    assert "missing entirely" in lines[0]
    assert lines.index("\t".join(BILL_COLUMNS)) > 0


def test_no_cards_says_so_rather_than_no_bills() -> None:
    out = render_bills(BillFetch(), cards_present=False)

    assert "No credit-card account is connected" in out


def test_a_card_with_no_bills_is_distinguished_from_no_card() -> None:
    out = render_bills(BillFetch(), cards_present=True)

    assert "This card reports no bills" in out


def test_every_row_has_the_same_column_count_as_the_header() -> None:
    out = render_bills(BillFetch(bills=[bill(), bill(total=None, closing_date="", installments=None)]))
    header, first, second = out.splitlines()[:3]

    assert header.count("\t") == first.count("\t") == second.count("\t")


def test_the_count_names_bills_and_cards() -> None:
    out = render_bills(BillFetch(bills=[
        bill(), bill(bill_id="b2", account_id=CARD_B, card="elite"),
    ]))

    assert "2 bill(s) across 2 card(s)" in out
