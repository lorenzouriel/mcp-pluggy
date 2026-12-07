"""list_transactions: the window, the flow rule, truncation, and the projection."""

from __future__ import annotations

from datetime import date

import httpx
import pytest

from pluggy_mcp.tools.accounts import Account
from pluggy_mcp.core.client import PluggyClient
from pluggy_mcp.tools.transactions import (
    COLUMNS,
    DEFAULT_WINDOW_DAYS,
    IN,
    OUT,
    UNKNOWN_FLOW,
    Row,
    Statement,
    Window,
    WindowError,
    fetch_statement,
    flow_of,
    project,
    render_statement,
    resolve_window,
)

TODAY = date(2026, 12, 4)
ACC = "e9d2b5a3-ffbd-4c22-8673-48284ea967f3"
CARD = "da4ebf72-fae6-4a84-a42c-bf8596e7db9c"


def bank_account(**extra: object) -> Account:
    fields: dict = {
        "account_id": ACC,
        "item_id": "9f0d2a3e-1111-4b5c-8d7e-6f5a4b3c2d1e",
        "name": "Nubank",
        "kind": "BANK",
        "subtype": "CHECKING_ACCOUNT",
        "currency": "BRL",
        "balance": 441.33,
    }
    fields.update(extra)
    return Account(**fields)


def card_account(**extra: object) -> Account:
    return bank_account(
        account_id=CARD, name="croma", kind="CREDIT", subtype="CREDIT_CARD", **extra
    )


def txn(**extra: object) -> dict:
    payload = {
        "id": "11111111-2222-3333-4444-555555555555",
        "date": "2026-11-20T00:00:00.000Z",
        "amount": -215.21,
        "type": "DEBIT",
        "currencyCode": "BRL",
        "descriptionRaw": "Compra no débito|PAO DE ACUCAR",
        "category": "Groceries",
    }
    payload.update(extra)
    return payload


def row(**extra: object) -> Row:
    fields: dict = {
        "date": "2026-11-20",
        "account": "Nubank",
        "flow": OUT,
        "amount": 215.21,
        "currency": "BRL",
        "description": "mercado",
        "category": "Groceries",
    }
    fields.update(extra)
    return Row(**fields)


def page(*records: dict, nxt: str | None = None) -> httpx.Response:
    return httpx.Response(200, json={"results": list(records), "next": nxt})


# the window


def test_the_default_window_is_ninety_days() -> None:
    window = resolve_window(today=TODAY)

    assert window.end == TODAY
    assert window.days == DEFAULT_WINDOW_DAYS


def test_days_counts_back_from_today() -> None:
    window = resolve_window(days=30, today=TODAY)

    assert window.start == date(2026, 11, 4)
    assert window.end == TODAY


def test_explicit_dates_are_used_as_given() -> None:
    window = resolve_window("2026-01-01", "2026-01-31", today=TODAY)

    assert window.start == date(2026, 1, 1)
    assert window.end == date(2026, 1, 31)


def test_date_from_alone_runs_to_today() -> None:
    window = resolve_window(date_from="2026-11-01", today=TODAY)

    assert window.end == TODAY


def test_date_to_alone_still_spans_the_default_window() -> None:
    window = resolve_window(date_to="2026-06-30", today=TODAY)

    assert window.end == date(2026, 6, 30)
    assert window.days == DEFAULT_WINDOW_DAYS


@pytest.mark.parametrize(
    "kwargs, expected",
    [
        ({"days": 30, "date_from": "2026-01-01"}, "not both"),
        ({"days": 0}, "at least 1"),
        ({"days": -5}, "at least 1"),
        ({"days": 99999}, "at most"),
        ({"date_from": "01/01/2026"}, "YYYY-MM-DD"),
        ({"date_from": "2026-13-45"}, "not a real date"),
        ({"date_from": "2026-02-30"}, "not a real date"),
        ({"date_from": "2026-02-10", "date_to": "2026-02-01"}, "is after"),
        ({"date_from": "1990-01-01", "date_to": "2026-01-01"}, "at most"),
    ],
)
def test_a_window_that_cannot_be_read_is_refused(kwargs: dict, expected: str) -> None:
    with pytest.raises(WindowError, match=expected):
        resolve_window(today=TODAY, **kwargs)


# the flow rule, which is the whole reason this module exists


@pytest.mark.parametrize("kind, expected", [("DEBIT", OUT), ("CREDIT", IN)])
def test_type_decides_direction_on_a_bank_account(kind: str, expected: str) -> None:
    assert flow_of(txn(type=kind, amount=-1.0), bank_account()) == expected


@pytest.mark.parametrize("kind, expected", [("DEBIT", OUT), ("CREDIT", IN)])
def test_type_decides_direction_on_a_card_too(kind: str, expected: str) -> None:
    """Measured over 1,481 live rows: `type` holds its meaning where the sign flips."""
    assert flow_of(txn(type=kind, amount=1.0), card_account()) == expected


def test_a_card_purchase_is_out_despite_a_positive_amount() -> None:
    """The trap this column exists for: a card purchase arrives positive."""
    assert flow_of(txn(type="DEBIT", amount=499.24), card_account()) == OUT


def test_a_bank_debit_is_out_despite_a_negative_amount() -> None:
    assert flow_of(txn(type="DEBIT", amount=-499.24), bank_account()) == OUT


@pytest.mark.parametrize(
    "account, amount, expected",
    [
        (bank_account(), -10.0, OUT),
        (bank_account(), 10.0, IN),
        (card_account(), 10.0, OUT),
        (card_account(), -10.0, IN),
    ],
)
def test_without_a_type_the_sign_is_read_per_account_kind(
    account: Account, amount: float, expected: str
) -> None:
    assert flow_of(txn(type=None, amount=amount), account) == expected


@pytest.mark.parametrize("amount", [None, 0, "nonsense"])
def test_an_undecidable_direction_is_marked_not_guessed(amount: object) -> None:
    assert flow_of(txn(type=None, amount=amount), bank_account()) == UNKNOWN_FLOW


# the projection


def test_amount_is_always_a_magnitude() -> None:
    assert project(txn(amount=-215.21), bank_account(), label="n").amount == 215.21
    assert project(txn(amount=215.21), card_account(), label="n").amount == 215.21


def test_payment_data_never_reaches_a_row() -> None:
    """The CPF, branch and account number are dropped by construction."""
    raw = txn(
        paymentData={
            "payer": {"documentNumber": {"value": "123.456.789-00"}, "branchNumber": "0001"},
            "receiver": {"accountNumber": "9876543"},
        }
    )

    projected = project(raw, bank_account(), label="n")

    for secret in ("123.456.789-00", "0001", "9876543"):
        assert secret not in str(projected)


def test_the_card_number_is_dropped() -> None:
    raw = txn(creditCardMetadata={"cardNumber": "0369", "billId": "abc"})

    assert "0369" not in str(project(raw, card_account(), label="n"))


def test_tabs_and_newlines_are_stripped_from_descriptions() -> None:
    """A tab would split one row into phantom columns and corrupt the whole table."""
    raw = txn(descriptionRaw="PIX\tENVIADO\nto\tsomeone")

    projected = project(raw, bank_account(), label="n")

    assert "\t" not in projected.description
    assert "\n" not in projected.description


def test_a_long_description_is_capped() -> None:
    projected = project(txn(descriptionRaw="x" * 400), bank_account(), label="n")

    assert len(projected.description) <= 64


def test_the_date_is_the_day_not_the_timestamp() -> None:
    projected = project(txn(date="2026-11-20T13:45:12.001Z"), bank_account(), label="n")

    assert projected.date == "2026-11-20"


def test_purchase_date_is_emitted_only_when_it_differs() -> None:
    same = project(
        txn(date="2026-12-03T12:00:00Z", creditCardMetadata={"purchaseDate": "2026-12-03T12:16:19Z"}),
        card_account(),
        label="n",
    )
    differs = project(
        txn(date="2026-11-30T00:00:00Z", creditCardMetadata={"purchaseDate": "2026-10-31T15:29:36Z"}),
        card_account(),
        label="n",
    )

    assert same.purchase_date == ""
    assert differs.purchase_date == "2026-10-31"


def test_an_installment_row_carries_its_position() -> None:
    projected = project(
        txn(creditCardMetadata={"installmentNumber": 3, "totalInstallments": 12}),
        card_account(),
        label="n",
    )

    assert projected.installment == "3/12"


def test_an_installment_without_numbers_is_still_marked() -> None:
    """Measured live: 68 rows say INSTALLMENT and carry no numbers. Leaving them
    blank would hide exactly the rows that must not be summed with purchases."""
    projected = project(
        txn(creditCardMetadata={"paymentType": "INSTALLMENT"}), card_account(), label="n"
    )

    assert projected.installment == "yes"


def test_an_ordinary_row_has_no_installment_marker() -> None:
    assert project(txn(), bank_account(), label="n").installment == ""


# fetching


async def test_the_window_is_sent_to_pluggy(stub) -> None:
    stub.on("/v2/transactions", page(txn()))
    api = PluggyClient("id", "secret", transport=stub.transport)

    await fetch_statement(
        api,
        [bank_account()],
        Window(date(2026, 11, 4), TODAY),
        labels={ACC: "Nubank"},
        max_rows=800,
    )

    params = stub.data_calls[0].url.params
    assert params["accountId"] == ACC
    assert params["dateFrom"] == "2026-11-04"
    assert params["dateTo"] == "2026-12-04"


async def test_accounts_are_read_concurrently_and_merged(stub) -> None:
    stub.on("/v2/transactions", page(txn()), page(txn(amount=-9.0)))
    api = PluggyClient("id", "secret", transport=stub.transport)

    statement = await fetch_statement(
        api,
        [bank_account(), card_account()],
        Window(date(2026, 11, 4), TODAY),
        labels={ACC: "Nubank", CARD: "croma"},
        max_rows=800,
    )

    assert len(statement.rows) == 2
    assert {r.account for r in statement.rows} == {"Nubank", "croma"}


async def test_rows_come_back_newest_first(stub) -> None:
    stub.on(
        "/v2/transactions",
        page(txn(date="2026-11-01"), txn(date="2026-11-30"), txn(date="2026-11-15")),
    )
    api = PluggyClient("id", "secret", transport=stub.transport)

    statement = await fetch_statement(
        api, [bank_account()], Window(date(2026, 11, 1), TODAY), labels={}, max_rows=800
    )

    assert [r.date for r in statement.rows] == ["2026-11-30", "2026-11-15", "2026-11-01"]


async def test_the_ceiling_drops_the_oldest_rows(stub) -> None:
    stub.on(
        "/v2/transactions",
        page(txn(date="2026-11-01"), txn(date="2026-11-30"), txn(date="2026-11-15")),
    )
    api = PluggyClient("id", "secret", transport=stub.transport)

    statement = await fetch_statement(
        api, [bank_account()], Window(date(2026, 11, 1), TODAY), labels={}, max_rows=2
    )

    assert [r.date for r in statement.rows] == ["2026-11-30", "2026-11-15"]
    assert statement.truncated
    assert statement.fetched == 3


async def test_one_failed_account_is_recorded_not_raised(stub) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth":
            return httpx.Response(200, json={"apiKey": "k"})
        if request.url.params.get("accountId") == CARD:
            return httpx.Response(500, json={"message": "boom"})
        return page(txn())

    api = PluggyClient("id", "secret", transport=httpx.MockTransport(handle))
    statement = await fetch_statement(
        api,
        [bank_account(), card_account()],
        Window(date(2026, 11, 4), TODAY),
        labels={ACC: "Nubank", CARD: "croma"},
        max_rows=800,
    )

    assert len(statement.rows) == 1
    assert len(statement.failures) == 1
    assert "croma" in statement.failures[0]


# rendering


def test_the_header_carries_the_core_columns() -> None:
    out = render_statement(
        Statement(rows=[row()], window=Window(date(2026, 11, 4), TODAY)), today=TODAY
    )

    assert "\t".join(COLUMNS) in out


def test_sparse_columns_are_absent_when_no_row_uses_them() -> None:
    out = render_statement(
        Statement(rows=[row()], window=Window(date(2026, 11, 4), TODAY)), today=TODAY
    )
    header = out.splitlines()[0]

    assert "purchase_date" not in header
    assert "installment" not in header


def test_a_sparse_column_appears_for_the_whole_table_once_any_row_needs_it() -> None:
    statement = Statement(
        rows=[row(), row(installment="3/12")], window=Window(date(2026, 11, 4), TODAY)
    )

    out = render_statement(statement, today=TODAY)
    header, first, second = out.splitlines()[:3]

    assert "installment" in header
    # The row that does not use it still has the column, or the TSV misaligns.
    assert first.count("\t") == second.count("\t") == header.count("\t")


def test_ids_are_omitted_by_default_and_added_on_request() -> None:
    statement = Statement(rows=[row(transaction_id="abc")], window=Window(date(2026, 11, 4), TODAY))

    assert "transaction_id" not in render_statement(statement, today=TODAY)
    assert "transaction_id" in render_statement(statement, show_ids=True, today=TODAY)


def test_truncation_leads_the_response_and_forbids_summing() -> None:
    statement = Statement(
        rows=[row(date="2026-11-30"), row(date="2026-11-20")],
        window=Window(date(2026, 1, 1), TODAY),
        fetched=1847,
        ceiling=800,
    )

    out = render_statement(statement, today=TODAY)
    first = out.splitlines()[0]

    assert "TRUNCATED" in first
    assert "Do not sum" in first


def test_truncation_admits_the_real_count_is_unknown() -> None:
    """A /v2 cursor listing returns no total, so §5's real count cannot be given.
    Saying so beats implying the shown rows are all of them."""
    statement = Statement(
        rows=[row()], window=Window(date(2026, 1, 1), TODAY), fetched=1847, ceiling=800
    )

    out = render_statement(statement, today=TODAY)

    assert "no total" in out
    assert "unknown" in out


def test_truncation_states_the_window_actually_covered() -> None:
    statement = Statement(
        rows=[row(date="2026-11-30"), row(date="2026-11-20")],
        window=Window(date(2026, 1, 1), TODAY),
        fetched=5000,
        ceiling=2,
    )

    out = render_statement(statement, today=TODAY)

    assert "2026-11-20 to 2026-11-30" in out
    assert "narrower than the window requested" in out


def test_an_account_that_hit_its_own_ceiling_is_named() -> None:
    statement = Statement(
        rows=[row()],
        window=Window(date(2026, 1, 1), TODAY),
        capped_accounts=["croma"],
        ceiling=800,
    )

    out = render_statement(statement, today=TODAY)

    assert "TRUNCATED" in out
    assert "croma" in out


def test_a_complete_response_carries_no_truncation_warning() -> None:
    statement = Statement(rows=[row()], window=Window(date(2026, 11, 4), TODAY), fetched=1)

    assert "TRUNCATED" not in render_statement(statement, today=TODAY)


def test_a_degraded_connection_is_warned_about_before_the_data() -> None:
    statement = Statement(rows=[row()], window=Window(date(2026, 11, 4), TODAY), fetched=1)

    out = render_statement(statement, degraded=["item-x LOGIN_ERROR: rejected"], today=TODAY)
    lines = out.splitlines()

    assert "WARNING" in lines[0]
    assert lines.index("\t".join(COLUMNS)) > 0


def test_a_failed_account_is_warned_about_before_the_data() -> None:
    statement = Statement(
        rows=[row()],
        window=Window(date(2026, 11, 4), TODAY),
        fetched=1,
        failures=["croma: HTTP 500"],
    )

    out = render_statement(statement, today=TODAY)

    assert "WARNING" in out.splitlines()[0]
    assert "short by an unknown amount" in out


def test_the_flow_rule_is_always_explained() -> None:
    out = render_statement(
        Statement(rows=[row()], window=Window(date(2026, 11, 4), TODAY)), today=TODAY
    )

    assert "amount is always positive" in out
    assert "flow=out" in out


def test_the_double_counting_trap_is_always_stated() -> None:
    out = render_statement(
        Statement(rows=[row()], window=Window(date(2026, 11, 4), TODAY)), today=TODAY
    )

    assert "appears twice" in out
    assert "never blend" in out


def test_the_installment_rule_is_stated_only_when_installments_are_present() -> None:
    plain = render_statement(
        Statement(rows=[row()], window=Window(date(2026, 11, 4), TODAY)), today=TODAY
    )
    with_inst = render_statement(
        Statement(rows=[row(installment="3/12")], window=Window(date(2026, 11, 4), TODAY)),
        today=TODAY,
    )

    assert "never the full purchase" not in plain
    assert "never the full purchase" in with_inst


def test_the_legend_maps_labels_back_to_account_ids() -> None:
    statement = Statement(rows=[row(account="Nubank")], window=Window(date(2026, 11, 4), TODAY))

    out = render_statement(
        statement, accounts=[bank_account()], labels={ACC: "Nubank"}, today=TODAY
    )

    assert ACC in out
    assert "BANK/CHECKING_ACCOUNT" in out


def test_a_window_ending_today_warns_that_today_is_incomplete() -> None:
    today_window = render_statement(
        Statement(rows=[row()], window=Window(date(2026, 11, 4), TODAY)), today=TODAY
    )
    past_window = render_statement(
        Statement(rows=[row()], window=Window(date(2026, 1, 1), date(2026, 1, 31))), today=TODAY
    )

    assert "last day or two is probably incomplete" in today_window
    assert "last day or two is probably incomplete" not in past_window


def test_no_rows_says_so_without_implying_none_exist() -> None:
    statement = Statement(
        rows=[], window=Window(date(2026, 11, 4), TODAY), failures=["croma: HTTP 500"]
    )

    out = render_statement(statement, today=TODAY)

    assert "none retrieved" in out


def test_no_rows_and_no_problems_is_stated_plainly() -> None:
    out = render_statement(
        Statement(rows=[], window=Window(date(2026, 11, 4), TODAY)), today=TODAY
    )

    assert "No transactions between 2026-11-04 and 2026-12-04" in out
    assert "none retrieved" not in out


def test_every_row_has_the_same_column_count_as_the_header() -> None:
    """A ragged TSV silently shifts values into the wrong columns."""
    statement = Statement(
        rows=[
            row(),
            row(purchase_date="2026-10-31", installment="3/12"),
            row(description="", category="-"),
        ],
        window=Window(date(2026, 11, 4), TODAY),
    )

    out = render_statement(statement, show_ids=True, today=TODAY)
    table = [line for line in out.splitlines() if "\t" in line and not line.startswith("  ")]
    header, *rows = table[: 1 + len(statement.rows)]

    assert all(line.count("\t") == header.count("\t") for line in rows)


def test_mixed_currencies_are_warned_about_before_the_data() -> None:
    """Measured live: a BRL card carries foreign purchases in USD. Summing the
    amount column across them adds dollars to reais."""
    statement = Statement(
        rows=[row(currency="BRL"), row(currency="USD", amount=81.73)],
        window=Window(date(2026, 11, 4), TODAY),
        fetched=2,
    )

    out = render_statement(statement, today=TODAY)
    lines = out.splitlines()

    assert "MIXED CURRENCIES" in lines[0]
    assert "BRL (1 row(s))" in lines[0]
    assert "USD (1 row(s))" in lines[0]
    assert lines.index("\t".join(COLUMNS)) > 0


def test_no_currency_warning_when_the_table_is_uniform() -> None:
    statement = Statement(
        rows=[row(), row()], window=Window(date(2026, 11, 4), TODAY), fetched=2
    )

    assert "MIXED CURRENCIES" not in render_statement(statement, today=TODAY)


def test_no_exchange_rate_is_invented() -> None:
    """There is no rate in the data, so the rows must stay unconverted."""
    statement = Statement(
        rows=[row(currency="BRL"), row(currency="USD", amount=81.73)],
        window=Window(date(2026, 11, 4), TODAY),
    )

    out = render_statement(statement, today=TODAY)

    assert "81.73" in out
    assert "no exchange rate is available" in out
