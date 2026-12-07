"""Investment movements: the cost basis that cannot be summed, and the real withholding."""

from __future__ import annotations

import pytest

from pluggy_mcp.core.client import ApiError, AuthError, PagedResult
from pluggy_mcp.tools.investments import ACTIVE, Investment
from pluggy_mcp.tools.movements import (
    COLUMNS,
    NO_MOVEMENTS_HINT,
    NO_POSITIONS_HINT,
    MovementFetch,
    fetch_movements,
    render_movements,
)
from pluggy_mcp.tools.transactions import resolve_window

POSITION_ID = "b0257dbe-07e0-4e6a-9542-14cefcfd55f8"


def _position(**kwargs) -> Investment:
    defaults = dict(
        investment_id=POSITION_ID,
        item_id="9f0d2a3e-1111-4b5c-8d7e-6f5a4b3c2d1e",
        name="CDB - NU FINANCEIRA S.A. - SOCIEDADE DE CREDITO",
        kind="FIXED_INCOME",
        subtype="CDB",
        currency="BRL",
        balance=8872.67,
        invested=7980.08,
        taxes=223.14,
        rate=120.0,
        rate_type="CDI",
        status=ACTIVE,
        purchase_date="2026-02-04",
        due_date="2028-02-04",
        valued_on="2026-12-04",
    )
    defaults.update(kwargs)
    return Investment(**defaults)


def _raw(**kwargs) -> dict:
    """A movement shaped as Pluggy returns one, with live values as defaults."""
    raw = {
        "id": "9a7b7093-ef8e-405d-a00c-df229bfb57a9",
        "amount": 2002.81,
        "netAmount": 2000.0,
        "description": None,
        "value": 0.01001524,
        "quantity": 199976.23621601,
        "tradeDate": "2026-12-03T00:00:00.000Z",
        "date": "2026-12-03T00:00:00.000Z",
        "type": "SELL",
        "movementType": "DEBIT",
        "indexerPercentage": None,
        "expenses": {"incomeTax": 0.07, "iof": 2.74, "other": None},
    }
    raw.update(kwargs)
    return raw


class _FakeApi:
    def __init__(self, pages: dict[str, list[dict]], total: int | None = None):
        self.pages = pages
        self.total = total
        self.calls: list[dict] = []

    async def collect_paged(self, path, params, *, max_records=None):
        self.calls.append({"path": path, "params": dict(params), "max": max_records})
        position_id = path.split("/")[2]
        records = self.pages.get(position_id, [])
        return PagedResult(
            records=records,
            total=self.total if self.total is not None else len(records),
            truncated=False,
        )


def _fetch(*records: dict, **kwargs) -> MovementFetch:
    import asyncio

    api = _FakeApi({POSITION_ID: list(records)})
    positions = kwargs.pop("positions", [_position()])
    max_rows = kwargs.pop("max_rows", 800)
    return asyncio.run(fetch_movements(api, positions, max_rows=max_rows, **kwargs))


class TestFetch:
    async def test_it_fans_out_per_position_because_the_path_carries_the_id(self) -> None:
        a, b = _position(), _position(investment_id="other", purchase_date="2025-04-09")
        api = _FakeApi({POSITION_ID: [_raw()], "other": [_raw(id="m2")]})

        fetch = await fetch_movements(api, [a, b], max_rows=800)

        assert len(fetch.movements) == 2
        assert [c["path"] for c in api.calls] == [
            f"/investments/{POSITION_ID}/transactions",
            "/investments/other/transactions",
        ]

    async def test_no_window_sends_no_date_parameters(self) -> None:
        """The whole history is the default, so a window is never invented."""
        api = _FakeApi({POSITION_ID: [_raw()]})

        await fetch_movements(api, [_position()], max_rows=800)

        assert api.calls[0]["params"] == {}

    async def test_a_window_is_passed_to_the_endpoint_which_accepts_it(self) -> None:
        """Unlike /v2/transactions, this endpoint honours from and to."""
        api = _FakeApi({POSITION_ID: [_raw()]})
        window = resolve_window(date_from="2026-01-01", date_to="2026-06-30")

        await fetch_movements(api, [_position()], max_rows=800, window=window)

        assert api.calls[0]["params"] == {"from": "2026-01-01", "to": "2026-06-30"}

    async def test_a_position_with_no_movements_is_counted_not_dropped_silently(self) -> None:
        api = _FakeApi({POSITION_ID: []})

        fetch = await fetch_movements(api, [_position()], max_rows=800)

        assert fetch.movements == []
        assert fetch.positions_read == 1
        assert len(fetch.positions_silent) == 1

    async def test_no_positions_at_all_reads_nothing(self) -> None:
        api = _FakeApi({})

        fetch = await fetch_movements(api, [], max_rows=800)

        assert fetch.movements == [] and api.calls == []

    async def test_the_newest_movement_comes_first(self) -> None:
        api = _FakeApi({POSITION_ID: [
            _raw(id="old", tradeDate="2025-04-10T00:00:00.000Z"),
            _raw(id="new", tradeDate="2026-12-03T00:00:00.000Z"),
        ]})

        fetch = await fetch_movements(api, [_position()], max_rows=800)

        assert [m.movement_id for m in fetch.movements] == ["new", "old"]

    async def test_the_ceiling_keeps_the_most_recent_and_says_so(self) -> None:
        api = _FakeApi({POSITION_ID: [
            _raw(id="old", tradeDate="2025-04-10T00:00:00.000Z"),
            _raw(id="new", tradeDate="2026-12-03T00:00:00.000Z"),
        ]})

        fetch = await fetch_movements(api, [_position()], max_rows=1)

        assert [m.movement_id for m in fetch.movements] == ["new"]
        assert fetch.truncated
        assert fetch.total == 2

    async def test_one_position_failing_does_not_lose_the_others(self) -> None:
        class Mixed:
            async def collect_paged(self, path, params, *, max_records=None):
                if "bad" in path:
                    raise ApiError(500, "OOPS", "boom", path)
                return PagedResult(records=[_raw()], total=1)

        fetch = await fetch_movements(
            Mixed(), [_position(), _position(investment_id="bad")], max_rows=800
        )

        assert len(fetch.movements) == 1
        assert len(fetch.failures) == 1
        assert "HTTP 500 (OOPS)" in fetch.failures[0]

    async def test_an_auth_failure_is_not_swallowed_as_one_bad_position(self) -> None:
        class Failing:
            async def collect_paged(self, path, params, *, max_records=None):
                raise AuthError("bad key")

        with pytest.raises(AuthError):
            await fetch_movements(Failing(), [_position()], max_rows=800)


class TestParse:
    def test_the_gross_and_net_figures_are_kept_apart(self) -> None:
        movement = _fetch(_raw()).movements[0]

        assert movement.amount == 2002.81
        assert movement.net == 2000.0

    def test_the_declared_tax_and_iof_come_from_the_expenses_block(self) -> None:
        movement = _fetch(_raw()).movements[0]

        assert movement.income_tax == 0.07
        assert movement.iof == 2.74

    def test_a_missing_expenses_block_leaves_the_tax_unknown_not_zero(self) -> None:
        movement = _fetch(_raw(expenses=None)).movements[0]

        assert movement.income_tax is None
        assert movement.iof is None

    def test_the_date_is_the_trade_date_cut_to_the_day(self) -> None:
        movement = _fetch(_raw()).movements[0]

        assert movement.date == "2026-12-03"

    def test_the_currency_comes_from_the_position_since_the_row_carries_none(self) -> None:
        movement = _fetch(_raw(), positions=[_position(currency="USD")]).movements[0]

        assert movement.currency == "USD"

    def test_the_label_carries_the_purchase_date_because_names_repeat(self) -> None:
        movement = _fetch(_raw()).movements[0]

        assert movement.position.endswith("(2026-02-04)")

    def test_a_position_with_no_purchase_date_still_gets_a_label(self) -> None:
        movement = _fetch(_raw(), positions=[_position(purchase_date="")]).movements[0]

        assert movement.position and "(" not in movement.position


class TestRender:
    def test_the_header_names_every_column(self) -> None:
        out = render_movements(_fetch(_raw()))

        assert out.splitlines()[0].split("\t")[: len(COLUMNS)] == list(COLUMNS)

    def test_ids_are_omitted_unless_asked_for(self) -> None:
        header = render_movements(_fetch(_raw())).splitlines()[0]

        assert "movement_id" not in header
        assert "investment_id" not in header

    def test_ids_adds_both_so_the_rows_can_be_joined_to_the_positions(self) -> None:
        out = render_movements(_fetch(_raw()), show_ids=True)

        assert "investment_id\tmovement_id" in out.splitlines()[0]
        assert POSITION_ID in out.splitlines()[1]

    def test_an_absent_tax_renders_as_unknown_not_as_zero(self) -> None:
        row = render_movements(_fetch(_raw(type="BUY", expenses={}))).splitlines()[1]

        assert "\t-\t" in row
        assert "0.00\t0.00" not in row

    def test_units_keep_every_decimal_the_identity_needs(self) -> None:
        """Rounded to five places, amount = quantity x unit_price breaks on most rows."""
        row = render_movements(_fetch(_raw())).splitlines()[1]

        assert "199976.23621601" in row
        assert "0.01001524" in row

    def test_no_positions_says_so_rather_than_blaming_the_window(self) -> None:
        out = render_movements(_fetch(), positions_present=False)

        assert NO_POSITIONS_HINT in out

    def test_positions_with_no_rows_blames_the_window_not_the_positions(self) -> None:
        out = render_movements(_fetch())

        assert NO_MOVEMENTS_HINT in out
        assert NO_POSITIONS_HINT not in out

    def test_truncation_leads_with_the_real_count(self) -> None:
        fetch = _fetch(
            _raw(id="a", tradeDate="2026-12-03T00:00:00.000Z"),
            _raw(id="b", tradeDate="2025-04-10T00:00:00.000Z"),
            max_rows=1,
        )

        out = render_movements(fetch)

        assert out.startswith("WARNING: TRUNCATED. 1 of 2 movements are shown")

    def test_a_failed_position_warns_that_a_total_is_short(self) -> None:
        out = render_movements(MovementFetch(failures=["x: HTTP 500 (OOPS)"]))

        assert "WARNING: 1 position(s) could not be read" in out
        assert "any total is short" in out

    def test_a_silent_position_is_named_in_the_footer(self) -> None:
        out = render_movements(_fetch(_raw(), positions=[
            _position(), _position(investment_id="quiet", purchase_date="2026-11-06"),
        ]))

        assert "report no movements at all" in out
        assert "2026-11-06" in out

    def test_mixed_currencies_are_flagged_and_never_combined(self) -> None:
        api = _FakeApi({POSITION_ID: [_raw()], "usd": [_raw(id="u")]})
        import asyncio

        fetch = asyncio.run(fetch_movements(
            api, [_position(), _position(investment_id="usd", currency="USD")], max_rows=800
        ))

        out = render_movements(fetch)

        assert "WARNING: MIXED CURRENCIES" in out
        assert "No exchange rate is available here" in out

    def test_a_single_currency_raises_no_warning(self) -> None:
        assert "MIXED CURRENCIES" not in render_movements(_fetch(_raw()))

    def test_the_tax_row_warning_appears_only_when_one_is_present(self) -> None:
        plain = render_movements(_fetch(_raw()))
        taxed = render_movements(_fetch(_raw(type="TAX", netAmount=None)))

        assert "taken in units" not in plain
        assert "taken in units" in taxed


class TestTheArithmeticTheFooterTeaches:
    """The footer tells the model how to read these rows. It has to be right."""

    def test_the_withholding_is_the_gap_and_not_the_declared_tax(self) -> None:
        """Measured: the declared tax covered the gap on 193 of 329 rows, not all."""
        amount, net, income_tax, iof = 4712.13, 4700.0, 1.59, 0.0

        assert round(amount - net, 2) == 12.13
        assert round(income_tax + iof, 2) == 1.59
        assert round(amount - net, 2) != round(income_tax + iof, 2)

    def test_the_cost_basis_is_proportional_to_the_units_still_held(self) -> None:
        """sum(BUY) x remaining/bought reproduced `invested` on 94 of 94 positions."""
        bought_amount, bought_units, sold_units = 30000.0, 3_000_000.0, 770_610.0
        invested = 22293.9

        held = bought_units - sold_units
        assert round(bought_amount * held / bought_units, 1) == round(invested, 1)
        # And the naive sum is larger by every withdrawal made.
        assert bought_amount > invested

    def test_the_printed_row_reconciles_not_just_the_parsed_one(self) -> None:
        """The footer tells the model to multiply the printed columns, so they must survive.

        Rounded to five decimals this check fails by R$0.95 on this very row.
        """
        cells = render_movements(_fetch(_raw())).splitlines()[1].split("\t")
        columns = dict(zip(COLUMNS, cells))

        product = float(columns["quantity"]) * float(columns["unit_price"])
        assert round(product, 2) == round(float(columns["amount"]), 2)

    def test_a_movement_reconciles_against_itself(self) -> None:
        movement = _fetch(_raw()).movements[0]

        assert round(movement.quantity * movement.unit_price, 2) == round(movement.amount, 2)

    def test_the_footer_quotes_no_figure_from_the_portfolio_it_was_measured_on(self) -> None:
        """A measured figure in a footer reads as live and is wrong for anyone else."""
        footer = render_movements(_fetch(_raw())).split("\n\n")[-1]

        for figure in ("4712.13", "22293", "30000", "6868.90", "332", "193", "329", "94"):
            assert figure not in footer
