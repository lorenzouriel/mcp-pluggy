"""Loans: the outstanding balance, the scheduled remainder, the rates and the term."""

from __future__ import annotations

import pytest

from pluggy_mcp.core.client import ApiError, PagedResult
from pluggy_mcp.tools.loans import (
    COLUMNS,
    NO_LOANS_HINT,
    NO_OPEN_LOANS_HINT,
    Loan,
    LoanFetch,
    fetch_loans,
    render_loans,
)

ITEM = "c153f702-69e9-4093-b1c4-28d68e450b62"


def _raw(**kwargs) -> dict:
    """A contract shaped as Pluggy returns one, with live values as defaults."""
    raw = {
        "id": "ff25da3b-76c2-4287-bdcb-8548a84f3189",
        "contractNumber": "0142294834074381482471296163126014865707",
        "productName": "Credito Pessoal",
        "type": "CREDITO_PESSOAL_SEM_CONSIGNACAO",
        "currencyCode": "BRL",
        "contractAmount": 30000,
        "totalRemainingAmount": 39595.5844,
        "nextInstallmentAmount": 1649.816,
        "CET": 0.301507,
        "contractDate": "2026-11-30T00:00:00.000Z",
        "dueDate": "2028-12-20T00:00:00.000Z",
        "settlementDate": None,
        "installmentPeriodicity": "MONTHLY",
        "interestRates": [
            {
                "preFixedRate": 0.2337,
                "taxPeriodicity": "YEARLY",
                "taxType": "NOMINAL",
                "interestRateType": "COMPOUND",
            },
            {
                "preFixedRate": 0.301507,
                "taxPeriodicity": "YEARLY",
                "taxType": "EFFECTIVE",
                "interestRateType": "COMPOUND",
            },
        ],
        "installments": {
            "paidInstallments": 0,
            "dueInstallments": 24,
            "pastDueInstallments": 0,
            "totalNumberOfInstallments": 24,
            "typeNumberOfInstallments": "MONTH",
            "contractRemainingNumber": 24,
            "typeContractRemaining": "MONTH",
        },
        "payments": {
            "contractOutstandingBalance": 30970.41,
            "contractOutstandingBalanceUpdatedAt": "2026-12-04T20:03:10.425Z",
            "releases": [],
        },
    }
    raw.update(kwargs)
    return raw


def _settled(**kwargs) -> dict:
    """A contract that owes nothing, as the live settled ones look."""
    return _raw(
        id=kwargs.pop("id", "05b2388f-c13a-42d4-b230-b4f1a9af3af5"),
        totalRemainingAmount=0,
        nextInstallmentAmount=None,
        settlementDate="2025-12-01T00:00:00.000Z",
        payments={
            "contractOutstandingBalance": 0,
            "contractOutstandingBalanceUpdatedAt": "2026-11-26T01:30:01.888Z",
            "releases": [],
        },
        **kwargs,
    )


class _FakeApi:
    def __init__(self, pages: dict[str, list[dict]], total: int | None = None):
        self.pages = pages
        self.total = total
        self.calls: list[dict] = []

    async def collect_paged(self, path, params, *, max_records=None):
        self.calls.append({"path": path, "params": dict(params), "max": max_records})
        records = self.pages.get(params["itemId"], [])
        return PagedResult(
            records=records,
            total=self.total if self.total is not None else len(records),
            truncated=False,
        )


class _FailingApi:
    def __init__(self, exc: Exception):
        self.exc = exc

    async def collect_paged(self, path, params, *, max_records=None):
        raise self.exc


def _fetch(*records: dict, **kwargs) -> LoanFetch:
    import asyncio

    api = _FakeApi({ITEM: list(records)})
    return asyncio.run(fetch_loans(api, [ITEM], max_rows=800, **kwargs))


class TestFetch:
    async def test_it_fans_out_per_item_because_the_endpoint_demands_one(self) -> None:
        """/loans answers 400 without an itemId."""
        api = _FakeApi({"a": [_raw()], "b": [_raw(id="other")]})

        fetch = await fetch_loans(api, ["a", "b"], max_rows=800)

        assert len(fetch.loans) == 2
        assert [c["params"]["itemId"] for c in api.calls] == ["a", "b"]
        assert all(c["path"] == "/loans" for c in api.calls)

    async def test_contracts_owing_nothing_are_hidden_but_counted(self) -> None:
        api = _FakeApi({"a": [_raw(), _settled(), _settled(id="s2")]})

        fetch = await fetch_loans(api, ["a"], max_rows=800)

        assert len(fetch.loans) == 1
        assert fetch.settled_hidden == 2

    async def test_include_settled_keeps_them_and_hides_none(self) -> None:
        api = _FakeApi({"a": [_raw(), _settled()]})

        fetch = await fetch_loans(api, ["a"], max_rows=800, include_settled=True)

        assert len(fetch.loans) == 2
        assert fetch.settled_hidden == 0

    async def test_a_contract_with_no_balance_reported_is_never_hidden(self) -> None:
        """Nothing proves a missing balance is zero, and a loan hidden is a loan missed."""
        api = _FakeApi({"a": [_raw(payments=None)]})

        fetch = await fetch_loans(api, ["a"], max_rows=800)

        assert len(fetch.loans) == 1
        assert fetch.loans[0].outstanding is None

    async def test_the_largest_debt_comes_first(self) -> None:
        api = _FakeApi({"a": [
            _raw(id="small", payments={"contractOutstandingBalance": 10}),
            _raw(id="big", payments={"contractOutstandingBalance": 9000}),
        ]})

        fetch = await fetch_loans(api, ["a"], max_rows=800)

        assert [loan.loan_id for loan in fetch.loans] == ["big", "small"]

    async def test_one_connection_failing_does_not_lose_the_others(self) -> None:
        class Mixed:
            async def collect_paged(self, path, params, *, max_records=None):
                if params["itemId"] == "bad":
                    raise ApiError(500, "OOPS", "boom", path)
                return PagedResult(records=[_raw()], total=1)

        fetch = await fetch_loans(Mixed(), ["good", "bad"], max_rows=800)

        assert len(fetch.loans) == 1
        assert fetch.failures == ["bad: HTTP 500 (OOPS)"]

    async def test_an_auth_failure_is_not_swallowed_as_one_bad_connection(self) -> None:
        from pluggy_mcp.core.client import AuthError

        with pytest.raises(AuthError):
            await fetch_loans(_FailingApi(AuthError("bad key")), ["a"], max_rows=800)


class TestParse:
    def test_outstanding_comes_from_the_payments_block_not_the_top_level(self) -> None:
        """totalRemainingAmount is a different quantity; see the module docstring."""
        loan = _fetch(_raw()).loans[0]

        assert loan.outstanding == 30970.41
        assert loan.scheduled_remaining == 39595.5844

    def test_the_scheduled_remainder_is_the_installments_not_the_payoff(self) -> None:
        loan = _fetch(_raw()).loans[0]

        assert loan.scheduled_remaining > loan.outstanding
        assert round(loan.term * loan.next_installment, 2) == round(
            loan.scheduled_remaining, 2
        )

    def test_a_missing_payments_block_leaves_the_balance_unknown(self) -> None:
        loan = _fetch(_raw(payments=None)).loans[0]

        assert loan.outstanding is None
        assert loan.balance_date == ""

    def test_dates_are_cut_to_the_day(self) -> None:
        loan = _fetch(_raw()).loans[0]

        assert loan.contract_date == "2026-11-30"
        assert loan.due_date == "2028-12-20"
        assert loan.balance_date == "2026-12-04"

    def test_the_term_keeps_its_own_unit(self) -> None:
        loan = _fetch(_raw()).loans[0]

        assert loan.term == 24
        assert loan.term_unit == "MONTH"

    def test_a_long_product_name_is_truncated(self) -> None:
        loan = _fetch(_raw(productName="CP FGTS MAIS CICLOS " * 4)).loans[0]

        assert len(loan.product) == 30
        assert loan.product.endswith("…")


class TestRates:
    def test_a_rate_is_rendered_as_a_percentage_never_as_the_raw_fraction(self) -> None:
        """A CET of 2.146577 is 214.66% a year. Printed bare it reads as 2.15%."""
        out = render_loans(_fetch(_raw(CET=2.146577)))

        assert "214.66%" in out
        assert "\t2.146577\t" not in out

    def test_both_rate_rows_are_shown_with_their_kind(self) -> None:
        out = render_loans(_fetch(_raw()))

        assert "23.37%/YEARLY nominal; 30.15%/YEARLY effective" in out

    def test_a_cet_of_zero_renders_as_a_figure_not_as_missing(self) -> None:
        """0.00% is a bank that reported none; '-' would say the field was absent."""
        out = render_loans(_fetch(_raw(CET=0)))

        assert "0.00%" in out
        assert "A cet of 0.00% is a bank that did not report one" in out

    def test_a_rate_row_without_a_figure_is_dropped_not_rendered_empty(self) -> None:
        out = render_loans(_fetch(_raw(interestRates=[{"taxPeriodicity": "YEARLY"}])))

        assert "/YEARLY" not in out.splitlines()[1]


class TestRender:
    def test_the_header_names_every_column(self) -> None:
        out = render_loans(_fetch(_raw()))

        assert out.splitlines()[0].split("\t")[: len(COLUMNS)] == list(COLUMNS)

    def test_ids_are_omitted_unless_asked_for(self) -> None:
        header = render_loans(_fetch(_raw())).splitlines()[0]

        assert "loan_id" not in header
        assert "contract_number" not in header

    def test_ids_adds_the_loan_id_and_the_banks_contract_number(self) -> None:
        out = render_loans(_fetch(_raw()), show_ids=True)

        assert "loan_id\tcontract_number" in out.splitlines()[0]
        assert "0142294834074381482471296163126014865707" in out

    def test_next_installment_appears_only_when_a_contract_reports_one(self) -> None:
        with_it = render_loans(_fetch(_raw())).splitlines()[0]
        without = render_loans(_fetch(_raw(nextInstallmentAmount=None))).splitlines()[0]

        assert "next_installment" in with_it
        assert "next_installment" not in without

    def test_past_due_appears_only_when_a_contract_is_in_arrears(self) -> None:
        quiet = _raw()
        arrears = _raw(id="late", installments={**quiet["installments"], "pastDueInstallments": 2})

        assert "past_due" not in render_loans(_fetch(quiet)).splitlines()[0]
        assert "past_due" in render_loans(_fetch(arrears)).splitlines()[0]

    def test_no_arrears_is_stated_rather_than_left_silent(self) -> None:
        out = render_loans(_fetch(_raw()))

        assert "No contract reports a past-due installment." in out

    def test_a_settled_on_column_appears_only_with_include_settled(self) -> None:
        default = render_loans(_fetch(_raw(), _settled()))
        shown = render_loans(_fetch(_raw(), _settled(), include_settled=True))

        assert "settled_on" not in default.splitlines()[0]
        assert "settled_on" in shown.splitlines()[0]

    def test_an_empty_result_explains_why_it_could_be_empty(self) -> None:
        out = render_loans(_fetch())

        assert NO_LOANS_HINT in out

    def test_all_settled_says_so_rather_than_claiming_no_loans_exist(self) -> None:
        out = render_loans(_fetch(_settled(), _settled(id="s2")))

        assert NO_OPEN_LOANS_HINT in out
        assert NO_LOANS_HINT not in out

    def test_truncation_leads_with_the_real_count(self) -> None:
        fetch = LoanFetch(loans=[Loan(
            loan_id="a", item_id=ITEM, contract_number="1", product="p", kind="k",
            currency="BRL", contracted=1.0, outstanding=1.0, scheduled_remaining=1.0,
            next_installment=None, cet=None,
        )], total=40, truncated=True)

        out = render_loans(fetch)

        assert out.startswith("WARNING: TRUNCATED. 1 of 40 contracts are shown.")

    def test_a_failed_connection_warns_that_a_debt_total_is_short(self) -> None:
        fetch = LoanFetch(failures=["abc: HTTP 500 (OOPS)"])

        out = render_loans(fetch)

        assert "WARNING: 1 connection(s) could not be read" in out
        assert "any debt total is short" in out

    def test_mixed_currencies_are_flagged_and_never_combined(self) -> None:
        out = render_loans(_fetch(_raw(), _raw(id="usd", currencyCode="USD")))

        assert "WARNING: MIXED CURRENCIES" in out
        assert "No exchange rate is available here" in out

    def test_a_single_currency_raises_no_warning(self) -> None:
        assert "MIXED CURRENCIES" not in render_loans(_fetch(_raw()))

    def test_four_decimal_noise_is_collapsed_to_the_cent(self) -> None:
        """And a balance under half a cent counts as owing nothing, so it is hidden."""
        raw = _raw(payments={"contractOutstandingBalance": 0.0029})

        assert NO_OPEN_LOANS_HINT in render_loans(_fetch(raw))

        out = render_loans(_fetch(raw, include_settled=True))
        assert "\t0.00\t" in out
        assert "0.0029" not in out

    def test_a_balance_with_no_date_is_named_in_the_footer(self) -> None:
        out = render_loans(_fetch(_raw(payments={"contractOutstandingBalance": 718.69})))

        assert "report no date at all for the balance" in out
        assert "Credito Pessoal" in out

    def test_what_balance_date_means_is_stated_even_when_one_row_lacks_it(self) -> None:
        """Otherwise the row with no date loses the sentence that explains the column."""
        sentence = "balance_date is when the bank last valued the outstanding balance"

        assert sentence in render_loans(_fetch(_raw()))
        assert sentence in render_loans(
            _fetch(_raw(payments={"contractOutstandingBalance": 718.69}))
        )


class TestTheArithmeticTheFooterTeaches:
    """The footer tells the model how to read these figures. It has to be right."""

    def test_the_scheduled_remainder_exceeds_the_payoff_by_future_interest(self) -> None:
        outstanding, scheduled = 30970.41, 39595.5844

        assert round(scheduled - outstanding, 2) == 8625.17
        assert scheduled > outstanding

    def test_the_term_times_the_installment_reproduces_the_scheduled_remainder(self) -> None:
        """To the cent, not exactly: which is why it is a schedule and not a balance."""
        assert round(24 * 1649.816, 2) == round(39595.5844, 2)
        assert round(24 * 1649.816, 4) != 39595.5844

    def test_a_term_in_months_at_yearly_periodicity_is_not_a_payment_count(self) -> None:
        """69 MONTH paid YEARLY is about 6 payments, not 69."""
        loan = _fetch(_raw(
            installmentPeriodicity="YEARLY",
            installments={
                "paidInstallments": 2,
                "totalNumberOfInstallments": 69,
                "typeNumberOfInstallments": "MONTH",
                "pastDueInstallments": 0,
            },
        )).loans[0]
        row = render_loans(_fetch(_raw(
            installmentPeriodicity="YEARLY",
            installments={
                "paidInstallments": 2,
                "totalNumberOfInstallments": 69,
                "typeNumberOfInstallments": "MONTH",
                "pastDueInstallments": 0,
            },
        ))).splitlines()[1].split("\t")

        assert loan.term == 69 and loan.term_unit == "MONTH"
        assert "69 MONTH" in row
        assert "YEARLY" in row

    def test_the_footer_quotes_no_figure_from_the_portfolio_it_was_measured_on(self) -> None:
        """A measured figure in a footer reads as live and is wrong for anyone else."""
        out = render_loans(_fetch(_raw()))
        footer = out.split("\n\n")[-1]

        for figure in ("30970.41", "39595", "8625", "33377", "42670", "718.69"):
            assert figure not in footer
        # Counts are measurements too: "15 of 17 contracts" reads as this call's data.
        for count in ("of 17", "of 16", "14x", "27.8%"):
            assert count not in footer
