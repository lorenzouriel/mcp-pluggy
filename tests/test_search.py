"""Search: the criteria, the matching rules, and the two ways it can mislead."""

from __future__ import annotations

from datetime import date

import pytest

from pluggy_mcp.tools.accounts import Account
from pluggy_mcp.tools.search import (
    SEARCH_WINDOW_DAYS,
    Criteria,
    CriteriaError,
    SearchResult,
    build_criteria,
    matches,
    render_search,
    search,
)
from pluggy_mcp.tools.transactions import IN, OUT, Row, Window, project, resolve_window

WINDOW = Window(date(2026, 1, 1), date(2026, 12, 31))


def _row(**kwargs) -> Row:
    """A row as project() would build it, so search_key is never hand-written."""
    description = kwargs.pop("description", "")
    account = Account(
        account_id=kwargs.pop("account_id", "aaaa"),
        item_id="item",
        name="Checking",
        kind=kwargs.pop("kind", "BANK"),
        subtype="CHECKING_ACCOUNT",
        currency="BRL",
        balance=0.0,
    )
    txn = {
        "date": kwargs.pop("date", "2026-06-01"),
        "description": description,
        "descriptionRaw": description,
        "amount": kwargs.pop("raw_amount", -10.0),
        "currencyCode": kwargs.pop("currency", "BRL"),
        "category": kwargs.pop("category", "Shopping"),
        "type": kwargs.pop("type", "DEBIT"),
        "id": kwargs.pop("id", "txn"),
    }
    assert not kwargs, f"unused: {kwargs}"
    return project(txn, account, label=account.name)


class TestCriteria:
    def test_no_criterion_is_refused_and_points_at_the_other_tool(self) -> None:
        with pytest.raises(CriteriaError, match="list_transactions"):
            build_criteria()

    def test_whitespace_only_text_is_not_a_criterion(self) -> None:
        with pytest.raises(CriteriaError, match="list_transactions"):
            build_criteria(text="   ")

    def test_text_that_matches_nothing_is_a_valid_search(self) -> None:
        """It reports no matches over a complete scan, which is a real answer."""
        assert build_criteria(text="...").terms == ("...",)

    def test_an_unknown_flow_names_the_two_that_work(self) -> None:
        with pytest.raises(CriteriaError, match="money leaving"):
            build_criteria(flow="debit")

    @pytest.mark.parametrize("flow", ["out", "OUT", " In "])
    def test_flow_is_case_and_space_insensitive(self, flow: str) -> None:
        assert build_criteria(flow=flow).flow in (OUT, IN)

    def test_a_negative_amount_explains_that_direction_is_a_column(self) -> None:
        with pytest.raises(CriteriaError, match="flow"):
            build_criteria(min_amount=-50)

    def test_an_inverted_range_is_refused(self) -> None:
        with pytest.raises(CriteriaError, match="above max_amount"):
            build_criteria(min_amount=500, max_amount=100)

    def test_an_equal_range_is_allowed(self) -> None:
        criteria = build_criteria(min_amount=100, max_amount=100)
        assert criteria.min_amount == criteria.max_amount == 100

    def test_zero_is_a_criterion_not_an_absent_one(self) -> None:
        """0.0 is falsy, so a naive check would drop this filter silently."""
        criteria = build_criteria(max_amount=0)
        assert criteria.stated == ["amount<=0.00"]

    def test_the_criteria_echo_every_filter_applied(self) -> None:
        criteria = build_criteria(
            text="pix uber", category="Travel", min_amount=10, max_amount=20, flow="out"
        )
        assert criteria.stated == [
            "text=pix + uber",
            "category~travel",
            "amount>=10.00",
            "amount<=20.00",
            "flow=out",
        ]


class TestMatching:
    def test_accents_are_ignored_in_both_directions(self) -> None:
        row = _row(description="Transferência enviada pelo Pix")

        assert matches(row, Criteria(text="transferencia"))
        assert matches(row, Criteria(text="TRANSFERÊNCIA"))

    def test_every_term_is_required_but_they_need_not_be_adjacent(self) -> None:
        row = _row(description="Transferência enviada pelo Pix|ELETROPAULO METROPOLITANA")

        assert matches(row, Criteria(text="pix eletropaulo"))
        assert not matches(row, Criteria(text="pix eletropaulo uber"))

    def test_text_matches_beyond_the_printed_truncation(self) -> None:
        """1.8% of live descriptions are longer than the column, and the cut tail
        holds real search terms."""
        row = _row(
            description=(
                "Transferência enviada pelo Pix|ELETROPAULO METROPOLITANA "
                "ELETRICIDADE DE SAO PAULO S A"
            )
        )

        assert "eletricidade" not in row.description.casefold()
        assert matches(row, Criteria(text="eletricidade"))

    def test_category_matches_on_part_of_the_name(self) -> None:
        row = _row(category="Food and drinks")

        assert matches(row, Criteria(category="food"))
        assert not matches(row, Criteria(category="travel"))

    def test_the_amount_range_is_inclusive_at_both_ends(self) -> None:
        row = _row(raw_amount=-100.0)

        assert matches(row, Criteria(min_amount=100))
        assert matches(row, Criteria(max_amount=100))
        assert not matches(row, Criteria(min_amount=100.01))

    def test_the_range_reads_the_magnitude_not_the_sign(self) -> None:
        """A card signs a purchase positive and a bank negative; both are 100."""
        bank = _row(raw_amount=-100.0)
        card = _row(raw_amount=100.0, kind="CREDIT")

        assert matches(bank, Criteria(min_amount=99, max_amount=101))
        assert matches(card, Criteria(min_amount=99, max_amount=101))

    def test_flow_filters_on_the_derived_direction(self) -> None:
        leaving = _row(type="DEBIT")
        arriving = _row(type="CREDIT")

        assert matches(leaving, Criteria(flow=OUT))
        assert not matches(leaving, Criteria(flow=IN))
        assert matches(arriving, Criteria(flow=IN))

    def test_criteria_combine_as_and(self) -> None:
        row = _row(description="Uber trip", raw_amount=-25.0)

        assert matches(row, Criteria(text="uber", max_amount=30))
        assert not matches(row, Criteria(text="uber", max_amount=10))


class _FakeApi:
    """Returns a fixed page per account, as collect_cursor would."""

    def __init__(self, pages: dict[str, list[dict]], truncated: set[str] = frozenset()):
        self.pages = pages
        self.truncated = truncated

    async def collect_cursor(self, path, params, *, max_records):
        from pluggy_mcp.core.client import CursorResult

        account_id = params["accountId"]
        return CursorResult(
            records=self.pages.get(account_id, []),
            next_cursor=None,
            truncated=account_id in self.truncated,
        )


def _account(account_id: str = "aaaa", name: str = "Checking") -> Account:
    return Account(
        account_id=account_id,
        item_id="item",
        name=name,
        kind="BANK",
        subtype="CHECKING_ACCOUNT",
        currency="BRL",
        balance=0.0,
    )


def _txn(description: str, amount: float = -10.0, day: str = "2026-06-01") -> dict:
    return {
        "id": description,
        "date": day,
        "description": description,
        "descriptionRaw": description,
        "amount": amount,
        "currencyCode": "BRL",
        "category": "Shopping",
        "type": "DEBIT",
    }


class TestSearch:
    async def test_it_filters_and_counts_what_it_scanned(self) -> None:
        account = _account()
        api = _FakeApi({"aaaa": [_txn("Uber trip"), _txn("Padaria"), _txn("Uber eats")]})

        result = await search(
            api, [account], WINDOW,
            labels={"aaaa": "Checking"}, criteria=Criteria(text="uber"), max_rows=800,
        )

        assert result.scanned == 3
        assert result.matched == 2
        assert len(result.rows) == 2

    async def test_the_ceiling_caps_matches_not_the_scan(self) -> None:
        """The whole point: a ceiling applied to the scan would under-report
        matches without ever saying so."""
        account = _account()
        api = _FakeApi({"aaaa": [_txn("Padaria")] * 50 + [_txn("Uber trip")] * 5})

        result = await search(
            api, [account], WINDOW,
            labels={"aaaa": "Checking"}, criteria=Criteria(text="uber"), max_rows=3,
        )

        assert result.scanned == 55
        assert result.matched == 5
        assert len(result.rows) == 3
        assert result.over_ceiling

    async def test_matches_are_newest_first(self) -> None:
        account = _account()
        api = _FakeApi({"aaaa": [
            _txn("Uber a", day="2026-03-01"),
            _txn("Uber b", day="2026-09-01"),
            _txn("Uber c", day="2026-06-01"),
        ]})

        result = await search(
            api, [account], WINDOW,
            labels={"aaaa": "Checking"}, criteria=Criteria(text="uber"), max_rows=800,
        )

        assert [row.date for row in result.rows] == ["2026-09-01", "2026-06-01", "2026-03-01"]

    async def test_a_capped_account_marks_the_scan_incomplete(self) -> None:
        account = _account()
        api = _FakeApi({"aaaa": [_txn("Uber trip")]}, truncated={"aaaa"})

        result = await search(
            api, [account], WINDOW,
            labels={"aaaa": "Checking"}, criteria=Criteria(text="uber"), max_rows=800,
        )

        assert result.scan_incomplete
        assert result.capped_accounts == ["Checking"]

    async def test_a_complete_scan_with_no_matches_is_not_incomplete(self) -> None:
        account = _account()
        api = _FakeApi({"aaaa": [_txn("Padaria")]})

        result = await search(
            api, [account], WINDOW,
            labels={"aaaa": "Checking"}, criteria=Criteria(text="uber"), max_rows=800,
        )

        assert result.matched == 0
        assert not result.scan_incomplete


class TestRender:
    def _result(self, **kwargs) -> SearchResult:
        defaults = dict(window=WINDOW, criteria=Criteria(text="uber"), ceiling=800)
        defaults.update(kwargs)
        return SearchResult(**defaults)

    def test_the_reach_states_what_was_searched_and_scanned(self) -> None:
        out = render_search(
            self._result(rows=[_row(description="Uber trip")], scanned=120, matched=1)
        )

        assert "searched: text=uber" in out
        assert "scanned 120 row(s)" in out
        assert "every row in the window" in out
        assert "matched 1 row(s), 1 shown" in out

    def test_truncation_is_stated_before_the_rows(self) -> None:
        rows = [_row(description=f"Uber {n}") for n in range(3)]
        out = render_search(self._result(rows=rows, scanned=900, matched=40, ceiling=3))

        assert out.splitlines()[0].startswith("WARNING: TRUNCATED")
        assert "3 of 40 matches" in out
        assert out.index("WARNING") < out.index("\tdescription\t")

    def test_an_incomplete_scan_warns_that_matches_may_be_uncounted(self) -> None:
        out = render_search(
            self._result(
                rows=[_row(description="Uber trip")],
                scanned=2000, matched=1, capped_accounts=["Checking"],
            )
        )

        assert "INCOMPLETE SCAN" in out
        assert "never examined" in out
        assert "cut short" in out

    def test_no_matches_after_a_full_scan_says_none_exist(self) -> None:
        out = render_search(self._result(scanned=120, matched=0))

        assert "Every row in the window was examined" in out
        assert "accents and case are already ignored" in out

    def test_no_matches_after_a_cut_scan_refuses_to_say_none_exist(self) -> None:
        out = render_search(self._result(scanned=2000, matched=0, capped_accounts=["Checking"]))

        assert "not as 'none exist'" in out

    def test_a_failed_account_says_it_was_not_searched(self) -> None:
        out = render_search(
            self._result(rows=[_row(description="Uber")], scanned=10, matched=1,
                         failures=["Nubank: HTTP 500 (no code)"])
        )

        assert "could not be read, so they were not searched" in out
        assert "Nubank" in out

    def test_the_footer_carries_the_flow_rule(self) -> None:
        out = render_search(self._result(rows=[_row(description="Uber")], scanned=10, matched=1))

        assert "flow=out for spending" in out

    def test_the_footer_refuses_a_period_total(self) -> None:
        out = render_search(self._result(rows=[_row(description="Uber")], scanned=10, matched=1))

        assert "not a period" in out

    def test_mixed_currencies_are_warned_about(self) -> None:
        rows = [
            _row(description="Uber BR", currency="BRL"),
            _row(description="Uber US", currency="USD"),
        ]
        out = render_search(self._result(rows=rows, scanned=10, matched=2))

        assert "MIXED CURRENCIES" in out

    def test_the_table_uses_the_same_columns_as_a_statement(self) -> None:
        from pluggy_mcp.tools.transactions import COLUMNS

        out = render_search(self._result(rows=[_row(description="Uber")], scanned=1, matched=1))
        header = next(line for line in out.splitlines() if line.startswith("date\t"))

        assert header.split("\t")[: len(COLUMNS)] == list(COLUMNS)

    def test_every_row_has_as_many_cells_as_the_header(self) -> None:
        rows = [_row(description="Uber"), _row(description="Padaria")]
        out = render_search(self._result(rows=rows, scanned=2, matched=2))
        table = [line for line in out.splitlines() if line.startswith(("date\t", "2026-"))]

        assert len({line.count("\t") for line in table}) == 1

    def test_ids_are_omitted_unless_asked_for(self) -> None:
        result = self._result(rows=[_row(description="Uber")], scanned=1, matched=1)

        assert "transaction_id" not in render_search(result)
        assert "transaction_id" in render_search(result, show_ids=True)


class TestWindow:
    def test_the_default_window_is_a_year(self) -> None:
        window = resolve_window(default_days=SEARCH_WINDOW_DAYS, today=date(2026, 12, 5))

        assert window.days == 365

    def test_the_statement_default_is_untouched(self) -> None:
        assert resolve_window(today=date(2026, 12, 5)).days == 90
