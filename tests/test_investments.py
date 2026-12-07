"""Investments: the net-of-tax balance, the index rate, and closed positions."""

from __future__ import annotations

import pytest

from pluggy_mcp.core.client import PagedResult
from pluggy_mcp.tools.investments import (
    ACTIVE,
    COLUMNS,
    NO_OPEN_POSITIONS_HINT,
    NO_POSITIONS_HINT,
    Investment,
    InvestmentFetch,
    fetch_investments,
    render_investments,
)

ITEM = "9f0d2a3e-1111-4b5c-8d7e-6f5a4b3c2d1e"


def _raw(**kwargs) -> dict:
    """A position shaped as Pluggy returns one, with live values as defaults."""
    raw = {
        "id": "b0257dbe-07e0-4e6a-9542-14cefcfd55f8",
        "name": "CDB - NU FINANCEIRA S.A. - SOCIEDADE DE CREDITO",
        "type": "FIXED_INCOME",
        "subtype": "CDB",
        "currencyCode": "BRL",
        "balance": 8872.67,
        "amountOriginal": 7980.08,
        "taxes": 223.14,
        "rate": 120,
        "rateType": "CDI",
        "status": ACTIVE,
        "purchaseDate": "2026-02-04T03:00:00.000Z",
        "dueDate": "2028-02-04T03:00:00.000Z",
        "date": "2026-12-04T20:00:00.000Z",
    }
    raw.update(kwargs)
    return raw


class _FakeApi:
    def __init__(self, pages: dict[str, list[dict]], total: int | None = None):
        self.pages = pages
        self.total = total
        self.calls: list[dict] = []

    async def collect_paged(self, path, params, *, max_records=None):
        self.calls.append({"path": path, "params": dict(params)})
        records = self.pages.get(params["itemId"], [])
        return PagedResult(
            records=records,
            total=self.total if self.total is not None else len(records),
            truncated=False,
        )


class TestFetch:
    async def test_it_fans_out_per_item_because_the_endpoint_demands_one(self) -> None:
        """/investments answers 400 without an itemId."""
        api = _FakeApi({"a": [_raw()], "b": [_raw(id="other")]})

        fetch = await fetch_investments(api, ["a", "b"], max_rows=800)

        assert len(fetch.positions) == 2
        assert [c["params"]["itemId"] for c in api.calls] == ["a", "b"]

    async def test_closed_positions_are_hidden_but_counted(self) -> None:
        api = _FakeApi({"a": [
            _raw(),
            _raw(id="w1", status="TOTAL_WITHDRAWAL", balance=0, amountOriginal=0, taxes=0),
            _raw(id="w2", status="TOTAL_WITHDRAWAL", balance=0, amountOriginal=0, taxes=0),
        ]})

        fetch = await fetch_investments(api, ["a"], max_rows=800)

        assert len(fetch.positions) == 1
        assert fetch.closed_hidden == 2

    async def test_include_closed_keeps_them_and_hides_none(self) -> None:
        api = _FakeApi({"a": [
            _raw(),
            _raw(id="w1", status="TOTAL_WITHDRAWAL", balance=0),
        ]})

        fetch = await fetch_investments(api, ["a"], max_rows=800, include_closed=True)

        assert len(fetch.positions) == 2
        assert fetch.closed_hidden == 0

    async def test_positions_are_ordered_by_balance(self) -> None:
        api = _FakeApi({"a": [
            _raw(id="small", balance=1.07),
            _raw(id="big", balance=22298.82),
            _raw(id="mid", balance=8872.67),
        ]})

        fetch = await fetch_investments(api, ["a"], max_rows=800)

        assert [p.investment_id for p in fetch.positions] == ["big", "mid", "small"]

    async def test_a_failed_connection_never_sinks_the_others(self) -> None:
        from pluggy_mcp.core.client import ApiError

        class Api(_FakeApi):
            async def collect_paged(self, path, params, *, max_records=None):
                if params["itemId"] == "bad":
                    raise ApiError(500, "SERVER_ERROR", "boom", path)
                return await super().collect_paged(path, params, max_records=max_records)

        api = Api({"good": [_raw()]})
        fetch = await fetch_investments(api, ["bad", "good"], max_rows=800)

        assert len(fetch.positions) == 1
        assert len(fetch.failures) == 1
        assert "500" in fetch.failures[0]

    async def test_an_auth_error_is_not_swallowed_as_one_bad_item(self) -> None:
        from pluggy_mcp.core.client import AuthError

        class Api(_FakeApi):
            async def collect_paged(self, path, params, *, max_records=None):
                raise AuthError("credentials rejected")

        with pytest.raises(AuthError):
            await fetch_investments(Api({}), ["a"], max_rows=800)

    async def test_pluggys_own_total_is_carried_through(self) -> None:
        """/investments is page-numbered, so unlike /v2 it reports a real count."""
        api = _FakeApi({"a": [_raw()]}, total=95)

        fetch = await fetch_investments(api, ["a"], max_rows=800)

        assert fetch.total == 95


class TestParse:
    async def _one(self, **kwargs) -> Investment:
        api = _FakeApi({"a": [_raw(**kwargs)]})
        fetch = await fetch_investments(api, ["a"], max_rows=800, include_closed=True)
        return fetch.positions[0]

    async def test_timestamps_become_plain_days(self) -> None:
        position = await self._one()

        assert position.purchase_date == "2026-02-04"
        assert position.due_date == "2028-02-04"
        assert position.valued_on == "2026-12-04"

    async def test_a_missing_cost_basis_stays_none_not_zero(self) -> None:
        """A fund reports no amountOriginal; zero would read as pure profit."""
        position = await self._one(amountOriginal=None)

        assert position.invested is None

    async def test_a_long_name_is_shortened(self) -> None:
        position = await self._one(
            name="ABSOLUTE DELFOS FUNDO DE INVESTIMENTO EM COTAS DE FUNDOS RENDA FIXA"
        )

        assert len(position.name) <= 30

    async def test_an_absent_due_date_is_empty_not_invented(self) -> None:
        position = await self._one(dueDate=None)

        assert position.due_date == ""


def _fetch(*positions: dict, **kwargs) -> InvestmentFetch:
    from pluggy_mcp.tools.investments import _parse

    fetch = InvestmentFetch(positions=[_parse(ITEM, raw) for raw in positions])
    fetch.total = len(fetch.positions)
    for key, value in kwargs.items():
        setattr(fetch, key, value)
    return fetch


class TestRender:
    def test_the_rate_is_a_share_of_an_index_never_a_bare_number(self) -> None:
        """100 alone reads as a 100% return, which is the dangerous reading."""
        out = render_investments(_fetch(_raw(rate=100, rateType="CDI")))
        row = next(line for line in out.splitlines() if line.startswith("2026-02-04"))

        assert "100% CDI" in row
        assert "\t100\t" not in row

    def test_an_absent_rate_renders_as_a_dash(self) -> None:
        out = render_investments(_fetch(_raw(rate=None, rateType=None)))
        row = next(line for line in out.splitlines() if line.startswith("2026-02-04"))

        assert "\t-\t" in row

    def test_a_fractional_rate_keeps_its_decimals(self) -> None:
        out = render_investments(_fetch(_raw(rate=107.5)))

        assert "107.5% CDI" in out

    def test_the_footer_gives_the_gain_formula_and_names_the_wrong_one(self) -> None:
        out = render_investments(_fetch(_raw()))

        assert "balance + taxes - invested" in out
        assert "understates" in out

    def test_the_footer_quotes_no_figure_from_the_portfolio_it_was_measured_on(self) -> None:
        """Those numbers go stale and belong to one portfolio, not every one."""
        out = render_investments(_fetch(_raw()))

        assert "4,063.08" not in out
        assert "5,077.52" not in out

    def test_the_footer_explains_what_rate_means(self) -> None:
        out = render_investments(_fetch(_raw()))

        assert "percentage OF the index" in out
        assert "does not mean a 100% return" in out

    def test_a_position_without_a_cost_basis_is_called_out_by_name(self) -> None:
        out = render_investments(_fetch(_raw(name="ABSOLUTE DELFOS", amountOriginal=None)))

        assert "no invested figure" in out
        assert "ABSOLUTE DELFOS" in out
        assert "entire balance as profit" in out

    def test_nothing_is_said_about_cost_basis_when_every_position_has_one(self) -> None:
        out = render_investments(_fetch(_raw()))

        assert "no invested figure" not in out

    def test_the_footer_warns_that_a_name_is_not_an_identity(self) -> None:
        out = render_investments(_fetch(_raw(), _raw(id="second")))

        assert "name does not identify a position" in out

    def test_hidden_closed_positions_are_reported_with_the_way_to_see_them(self) -> None:
        out = render_investments(_fetch(_raw(), closed_hidden=74))

        assert "74 fully withdrawn position(s) are not shown" in out
        assert "include_closed=true" in out
        assert "changes no total" in out

    def test_the_status_column_appears_only_when_a_closed_position_is_shown(self) -> None:
        open_only = render_investments(_fetch(_raw()))
        with_closed = render_investments(
            _fetch(_raw(), _raw(id="w", status="TOTAL_WITHDRAWAL", balance=0))
        )

        assert "status" not in open_only.splitlines()[0]
        assert "status" in with_closed.splitlines()[0]

    def test_truncation_states_the_real_count_because_this_endpoint_gives_one(self) -> None:
        out = render_investments(_fetch(_raw(), truncated=True, total=95))

        assert out.splitlines()[0].startswith("WARNING: TRUNCATED")
        assert "1 of 95 positions" in out

    def test_a_failed_connection_is_stated_before_the_table(self) -> None:
        out = render_investments(_fetch(_raw(), failures=["item-x: HTTP 500 (no code)"]))

        assert out.splitlines()[0].startswith("WARNING")
        assert "any total is short" in out
        assert out.index("WARNING") < out.index("purchase_date")

    def test_mixed_currencies_are_warned_about(self) -> None:
        out = render_investments(
            _fetch(_raw(), _raw(id="usd", currencyCode="USD"))
        )

        assert "MIXED CURRENCIES" in out

    def test_no_positions_at_all_explains_why(self) -> None:
        out = render_investments(InvestmentFetch())

        assert NO_POSITIONS_HINT in out

    def test_all_positions_closed_says_so_rather_than_none_exist(self) -> None:
        out = render_investments(InvestmentFetch(closed_hidden=74))

        assert NO_OPEN_POSITIONS_HINT in out
        assert "include_closed=true" in out

    def test_the_valuation_date_is_stated_not_implied_to_be_today(self) -> None:
        out = render_investments(_fetch(_raw()))

        assert "as the bank valued them on 2026-12-04" in out

    def test_a_spread_of_valuation_dates_is_shown_as_a_range(self) -> None:
        out = render_investments(
            _fetch(_raw(), _raw(id="b", date="2026-11-30T03:00:00.000Z"))
        )

        assert "2026-11-30 to 2026-12-04" in out

    def test_ids_are_omitted_unless_asked_for(self) -> None:
        """Checked on the header: the footer names the column in prose."""
        fetch = _fetch(_raw())

        assert "investment_id" not in render_investments(fetch).splitlines()[0]
        assert "investment_id" in render_investments(fetch, show_ids=True).splitlines()[0]

    def test_every_row_has_as_many_cells_as_the_header(self) -> None:
        out = render_investments(
            _fetch(_raw(), _raw(id="b", amountOriginal=None, rate=None, dueDate=None)),
            show_ids=True,
        )
        table = [line for line in out.splitlines()
                 if line.startswith(("purchase_date", "2026-02-04"))]

        assert len(table) == 3
        assert len({line.count("\t") for line in table}) == 1

    def test_the_header_is_the_documented_column_set(self) -> None:
        out = render_investments(_fetch(_raw()))

        assert out.splitlines()[0].split("\t") == list(COLUMNS)


class TestTheArithmeticTheFooterTeaches:
    """The live identity the footer states, held to the numbers it quotes."""

    def test_taxes_bridge_net_balance_to_gross_on_a_live_position(self) -> None:
        balance, taxes, invested = 8872.67, 223.14, 7980.08
        gross = balance + taxes
        gain = gross - invested

        assert round(gain, 2) == 1115.73
        assert round(taxes / gain, 3) == 0.200  # the 181-360 day IR bracket

    def test_the_naive_gain_understates_by_exactly_the_tax(self) -> None:
        balance, taxes, invested = 104407.39, 1014.44, 100344.31
        naive = balance - invested
        real = balance + taxes - invested

        assert round(naive, 2) == 4063.08
        assert round(real, 2) == 5077.52
        assert round(real - naive, 2) == round(taxes, 2)
