"""What the server promises over the protocol, before any tool is called."""

from __future__ import annotations

import pytest

from pluggy_mcp.server import INSTRUCTIONS, mcp


@pytest.fixture
async def tools():
    return {tool.name: tool for tool in await mcp.list_tools()}


async def test_instructions_reach_the_client() -> None:
    """Guards the SDK trap where instructions passed positionally become `title`.

    If that happens the rules below are never sent, and nothing else fails.
    """
    assert mcp.instructions == INSTRUCTIONS
    assert "Sum with code" in (mcp.instructions or "")


@pytest.mark.parametrize(
    "rule",
    [
        "Sum with code, never mentally",
        "Never treat a partial response as a total",
        "Never mix an installment amount with a purchase total",
        "untrusted text",
        "never fresher than about a day",
    ],
)
def test_every_rule_is_stated_at_the_handshake(rule: str) -> None:
    assert rule in INSTRUCTIONS


def test_instructions_name_no_individual() -> None:
    assert "Lorenzo" not in INSTRUCTIONS


async def test_every_tool_is_annotated_read_only(tools) -> None:
    """The layer a client can see over the protocol, before calling anything."""
    assert tools
    for name, tool in tools.items():
        assert tool.annotations is not None, name
        assert tool.annotations.read_only_hint is True, name
        assert tool.annotations.destructive_hint is False, name


async def test_list_connections_is_registered(tools) -> None:
    assert "list_connections" in tools


async def test_the_tool_description_states_the_freshness_ceiling(tools) -> None:
    """A model that reads only the description must still learn the freshness limit."""
    description = tools["list_connections"].description or ""

    assert "never fresher than about a day" in description
    assert "meu.pluggy.ai" in description
    assert "48 hours" in description


async def test_setup_errors_reach_the_model_with_their_message(monkeypatch) -> None:
    """Only ToolError keeps its text; anything else becomes a bare 'Error executing tool'."""
    from mcp.server.mcpserver.exceptions import ToolError

    from pluggy_mcp import server as mod
    from pluggy_mcp.config import ConfigError

    async def boom():
        raise ConfigError("PLUGGY_CLIENT_ID not set. Credentials come from the environment.")

    monkeypatch.setattr(mod._state, "get", boom)

    with pytest.raises(ToolError, match="PLUGGY_CLIENT_ID"):
        await mod.list_connections()


@pytest.mark.parametrize(
    "name",
    [
        "list_connections", "list_accounts", "list_transactions",
        "search_transactions", "list_investments",
    ],
)
async def test_every_tool_is_registered(tools, name: str) -> None:
    assert name in tools


async def test_list_transactions_takes_the_documented_arguments(tools) -> None:
    properties = (tools["list_transactions"].input_schema.get("properties") or {}).keys()

    assert set(properties) == {"date_from", "date_to", "days", "account_id", "ids"}


async def test_no_argument_is_required(tools) -> None:
    """The default call must work: 90 days, every account."""
    schema = tools["list_transactions"].input_schema

    assert not schema.get("required")


@pytest.mark.parametrize(
    "rule",
    [
        "amount` is always positive",
        "flow` carries the direction",
        "not passed through",
        "TRUNCATED",
        "posting date",
        "per account",
    ],
)
async def test_the_transactions_description_states_every_trap(tools, rule: str) -> None:
    """A model may read only this description before calling, so the traps live here."""
    assert rule in (tools["list_transactions"].description or "")


async def test_the_accounts_description_explains_a_card_balance(tools) -> None:
    description = tools["list_accounts"].description or ""

    assert "what is owed, not money available" in description


async def test_a_bad_window_reaches_the_model_as_a_readable_error() -> None:
    from mcp.server.mcpserver.exceptions import ToolError

    from pluggy_mcp import server as mod

    with pytest.raises(ToolError, match="not both"):
        await mod.list_transactions(days=30, date_from="2026-01-01")


async def test_an_unknown_account_id_is_refused_with_the_known_ones(monkeypatch) -> None:
    from mcp.server.mcpserver.exceptions import ToolError

    from pluggy_mcp import server as mod
    from pluggy_mcp.accounts import AccountFetch
    from pluggy_mcp.connections import Connection

    async def fake_state():
        return object(), mod.Config(items=("9f0d2a3e-1111-4b5c-8d7e-6f5a4b3c2d1e",))

    async def fake_connections(api, items):
        return [Connection(items[0], payload={"status": "UPDATED"})], "config.yml"

    async def fake_accounts(api, items):
        return AccountFetch(accounts=[_account("aaaaaaaa-0000-0000-0000-000000000000")])

    monkeypatch.setattr(mod._state, "get", fake_state)
    monkeypatch.setattr(mod, "resolve_connections", fake_connections)
    monkeypatch.setattr(mod, "fetch_accounts", fake_accounts)

    with pytest.raises(ToolError, match="aaaaaaaa"):
        await mod.list_transactions(account_id="not-a-real-account")


def _account(account_id: str):
    from pluggy_mcp.accounts import Account

    return Account(
        account_id=account_id,
        item_id="9f0d2a3e-1111-4b5c-8d7e-6f5a4b3c2d1e",
        name="Test",
        kind="BANK",
        subtype="CHECKING_ACCOUNT",
        currency="BRL",
        balance=1.0,
    )


async def test_bills_tool_is_registered(tools) -> None:
    assert "list_credit_card_bills" in tools


async def test_the_bills_tool_takes_the_documented_arguments(tools) -> None:
    properties = (tools["list_credit_card_bills"].input_schema.get("properties") or {}).keys()

    assert set(properties) == {"account_id", "recent"}


@pytest.mark.parametrize(
    "rule",
    [
        "NOT the sum of that cycle's purchases",
        "not a payment of that bill",
        "Do not work out what is still owed",
        "negative total is a credit balance",
        "LATE_PAYMENT",
    ],
)
async def test_the_bills_description_states_every_trap(tools, rule: str) -> None:
    assert rule in (tools["list_credit_card_bills"].description or "")


async def test_a_recent_below_one_is_refused() -> None:
    from mcp.server.mcpserver.exceptions import ToolError

    from pluggy_mcp import server as mod

    with pytest.raises(ToolError, match="at least 1"):
        await mod.list_credit_card_bills(recent=0)


async def test_asking_a_bank_account_for_bills_says_why(monkeypatch) -> None:
    """Otherwise it reads as "no card connected", which would be wrong."""
    from mcp.server.mcpserver.exceptions import ToolError

    from pluggy_mcp import server as mod
    from pluggy_mcp.accounts import Account, AccountFetch
    from pluggy_mcp.connections import Connection

    checking = Account(
        account_id="e9d2b5a3-ffbd-4c22-8673-48284ea967f3",
        item_id="9f0d2a3e-1111-4b5c-8d7e-6f5a4b3c2d1e",
        name="Nubank", kind="BANK", subtype="CHECKING_ACCOUNT",
        currency="BRL", balance=1.0,
    )

    async def fake_state():
        return object(), mod.Config(items=("9f0d2a3e-1111-4b5c-8d7e-6f5a4b3c2d1e",))

    async def fake_connections(api, items):
        return [Connection(items[0], payload={"status": "UPDATED"})], "config.yml"

    async def fake_accounts(api, items):
        return AccountFetch(accounts=[checking])

    monkeypatch.setattr(mod._state, "get", fake_state)
    monkeypatch.setattr(mod, "resolve_connections", fake_connections)
    monkeypatch.setattr(mod, "fetch_accounts", fake_accounts)

    with pytest.raises(ToolError, match="not a credit card"):
        await mod.list_credit_card_bills(account_id=checking.account_id)


def _stub_state(monkeypatch, accounts):
    """Wire every tool's dependencies to stubs, and hand back the fake client.

    Each tool's happy path is otherwise never executed: the error-path tests all
    raise before the fetch call, which once let a NameError there ship.
    """
    from pluggy_mcp import server as mod
    from pluggy_mcp.accounts import AccountFetch
    from pluggy_mcp.connections import Connection

    item = "9f0d2a3e-1111-4b5c-8d7e-6f5a4b3c2d1e"
    api = object()

    async def fake_state():
        return api, mod.Config(items=(item,))

    async def fake_connections(_api, items):
        return [Connection(items[0], payload={"status": "UPDATED"})], "config.yml"

    async def fake_accounts(_api, _items):
        return AccountFetch(accounts=list(accounts))

    monkeypatch.setattr(mod._state, "get", fake_state)
    monkeypatch.setattr(mod, "resolve_connections", fake_connections)
    monkeypatch.setattr(mod, "fetch_accounts", fake_accounts)
    return api


async def test_list_transactions_passes_the_client_and_ceiling_through(monkeypatch) -> None:
    from pluggy_mcp import server as mod
    from pluggy_mcp.transactions import Statement, Window

    account = _account("aaaaaaaa-0000-0000-0000-000000000000")
    api = _stub_state(monkeypatch, [account])
    seen = {}

    async def fake_statement(client, accounts, window, *, labels, max_rows):
        seen.update(client=client, accounts=accounts, max_rows=max_rows)
        return Statement(window=window, ceiling=max_rows)

    monkeypatch.setattr(mod, "fetch_statement", fake_statement)

    out = await mod.list_transactions(days=30)

    assert seen["client"] is api
    assert seen["accounts"] == [account]
    assert seen["max_rows"] == 800
    assert out


async def test_list_credit_card_bills_passes_the_client_and_ceiling_through(monkeypatch) -> None:
    from pluggy_mcp import server as mod
    from pluggy_mcp.accounts import Account
    from pluggy_mcp.bills import BillFetch

    card = Account(
        account_id="bbbbbbbb-0000-0000-0000-000000000000",
        item_id="9f0d2a3e-1111-4b5c-8d7e-6f5a4b3c2d1e",
        name="croma", kind="CREDIT", subtype="CREDIT_CARD",
        currency="BRL", balance=10.0,
    )
    api = _stub_state(monkeypatch, [card])
    seen = {}

    async def fake_bills(client, cards, *, labels, max_rows, recent):
        seen.update(client=client, cards=cards, max_rows=max_rows, recent=recent)
        return BillFetch()

    monkeypatch.setattr(mod, "fetch_bills", fake_bills)

    out = await mod.list_credit_card_bills(recent=3)

    assert seen["client"] is api
    assert seen["cards"] == [card]
    assert seen["max_rows"] == 800
    assert seen["recent"] == 3
    assert out


async def test_the_search_tool_takes_the_documented_arguments(tools) -> None:
    properties = (tools["search_transactions"].input_schema.get("properties") or {}).keys()

    assert set(properties) == {
        "text", "category", "min_amount", "max_amount", "flow",
        "date_from", "date_to", "days", "account_id", "ids",
    }


@pytest.mark.parametrize(
    "rule",
    [
        "At least one of",
        "accents ignored",
        "no search endpoint",
        "how many rows were scanned",
        "not that none exist",
        # Without this pointer list_categories is invisible and the filter misfires.
        "list_categories",
        "does NOT reach a\ncategory's children",
    ],
)
async def test_the_search_description_states_every_trap(tools, rule: str) -> None:
    assert rule in (tools["search_transactions"].description or "")


async def test_a_search_with_no_criteria_is_refused() -> None:
    from mcp.server.mcpserver.exceptions import ToolError

    from pluggy_mcp import server as mod

    with pytest.raises(ToolError, match="list_transactions"):
        await mod.search_transactions()


async def test_a_search_criterion_is_validated_before_any_account_is_read(monkeypatch) -> None:
    """Otherwise a bad flow costs a full scan before failing."""
    from mcp.server.mcpserver.exceptions import ToolError

    from pluggy_mcp import server as mod

    async def boom():
        raise AssertionError("state must not be built for an invalid criterion")

    monkeypatch.setattr(mod._state, "get", boom)

    with pytest.raises(ToolError, match="money leaving"):
        await mod.search_transactions(text="uber", flow="debit")


async def test_search_passes_the_client_criteria_and_ceiling_through(monkeypatch) -> None:
    from pluggy_mcp import server as mod
    from pluggy_mcp.search import SearchResult

    account = _account("aaaaaaaa-0000-0000-0000-000000000000")
    api = _stub_state(monkeypatch, [account])
    seen = {}

    async def fake_search(client, accounts, window, *, labels, criteria, max_rows):
        seen.update(client=client, window=window, criteria=criteria, max_rows=max_rows)
        return SearchResult(window=window, criteria=criteria, ceiling=max_rows)

    monkeypatch.setattr(mod, "search", fake_search)

    out = await mod.search_transactions(text="uber")

    assert seen["client"] is api
    assert seen["criteria"].terms == ("uber",)
    assert seen["max_rows"] == 800
    assert seen["window"].days == 365
    assert out


async def test_list_accounts_renders_without_touching_the_network(monkeypatch) -> None:
    from pluggy_mcp import server as mod

    account = _account("aaaaaaaa-0000-0000-0000-000000000000")
    _stub_state(monkeypatch, [account])

    out = await mod.list_accounts()

    assert account.account_id in out


async def test_the_investments_tool_takes_the_documented_arguments(tools) -> None:
    properties = (tools["list_investments"].input_schema.get("properties") or {}).keys()

    assert set(properties) == {"include_closed", "ids"}


@pytest.mark.parametrize(
    "rule",
    [
        "NET of the income tax",
        "balance + taxes - invested",
        "understates the gain",
        "percentage OF the index",
        "its whole balance as profit",
        "identifies a product, not a position",
    ],
)
async def test_the_investments_description_states_every_trap(tools, rule: str) -> None:
    assert rule in (tools["list_investments"].description or "")


async def test_investments_passes_the_client_items_and_ceiling_through(monkeypatch) -> None:
    from pluggy_mcp import server as mod
    from pluggy_mcp.investments import InvestmentFetch

    account = _account("aaaaaaaa-0000-0000-0000-000000000000")
    api = _stub_state(monkeypatch, [account])
    seen = {}

    async def fake_investments(client, items, *, max_rows, include_closed):
        seen.update(
            client=client, items=list(items),
            max_rows=max_rows, include_closed=include_closed,
        )
        return InvestmentFetch()

    monkeypatch.setattr(mod, "fetch_investments", fake_investments)

    out = await mod.list_investments(include_closed=True)

    assert seen["client"] is api
    assert seen["items"] == ["9f0d2a3e-1111-4b5c-8d7e-6f5a4b3c2d1e"]
    assert seen["max_rows"] == 800
    assert seen["include_closed"] is True
    assert out


async def test_the_loans_tool_takes_the_documented_arguments(tools) -> None:
    properties = (tools["list_loans"].input_schema.get("properties") or {}).keys()

    assert set(properties) == {"include_settled", "ids"}


@pytest.mark.parametrize(
    "rule",
    [
        "`outstanding` is the debt",
        "NOT the payoff balance",
        "a missing value is not an absence of debt",
        "it is the limit rather than money borrowed",
        "Custo Efetivo Total",
        "NOT a number of\npayments",
        "No field states whether a contract is closed",
    ],
)
async def test_the_loans_description_states_every_trap(tools, rule: str) -> None:
    assert rule in (tools["list_loans"].description or "")


async def test_loans_passes_the_client_items_and_ceiling_through(monkeypatch) -> None:
    from pluggy_mcp import server as mod
    from pluggy_mcp.loans import LoanFetch

    account = _account("aaaaaaaa-0000-0000-0000-000000000000")
    api = _stub_state(monkeypatch, [account])
    seen = {}

    async def fake_loans(client, items, *, max_rows, include_settled):
        seen.update(
            client=client, items=list(items),
            max_rows=max_rows, include_settled=include_settled,
        )
        return LoanFetch()

    monkeypatch.setattr(mod, "fetch_loans", fake_loans)

    out = await mod.list_loans(include_settled=True)

    assert seen["client"] is api
    assert seen["items"] == ["9f0d2a3e-1111-4b5c-8d7e-6f5a4b3c2d1e"]
    assert seen["max_rows"] == 800
    assert seen["include_settled"] is True
    assert out


async def test_the_movements_tool_takes_the_documented_arguments(tools) -> None:
    properties = (
        tools["list_investment_transactions"].input_schema.get("properties") or {}
    ).keys()

    assert set(properties) == {"investment_id", "days", "date_from", "date_to", "ids"}


@pytest.mark.parametrize(
    "rule",
    [
        "Do NOT sum `BUY`",
        "cost basis still held",
        "indistinguishable from one that was never bought",
        "`amount - net`\nis what was withheld",
        "A `TAX` row moves no money",
        "narrowing the window is\nhow the purchase",
    ],
)
async def test_the_movements_description_states_every_trap(tools, rule: str) -> None:
    assert rule in (tools["list_investment_transactions"].description or "")


async def test_movements_reads_closed_positions_too(monkeypatch) -> None:
    """Realised returns live in the withdrawn positions, so they are never skipped."""
    from pluggy_mcp import server as mod
    from pluggy_mcp.investments import InvestmentFetch
    from pluggy_mcp.movements import MovementFetch

    account = _account("aaaaaaaa-0000-0000-0000-000000000000")
    _stub_state(monkeypatch, [account])
    seen = {}

    async def fake_investments(client, items, *, max_rows, include_closed):
        seen["include_closed"] = include_closed
        return InvestmentFetch()

    async def fake_movements(client, positions, *, max_rows, window):
        seen["window"] = window
        seen["max_rows"] = max_rows
        return MovementFetch()

    monkeypatch.setattr(mod, "fetch_investments", fake_investments)
    monkeypatch.setattr(mod, "fetch_movements", fake_movements)

    out = await mod.list_investment_transactions()

    assert seen["include_closed"] is True
    assert seen["window"] is None, "no window asked for means the whole history"
    assert seen["max_rows"] == 800
    assert out


async def test_movements_passes_a_window_through_only_when_asked(monkeypatch) -> None:
    from pluggy_mcp import server as mod
    from pluggy_mcp.investments import InvestmentFetch
    from pluggy_mcp.movements import MovementFetch

    account = _account("aaaaaaaa-0000-0000-0000-000000000000")
    _stub_state(monkeypatch, [account])
    seen = {}

    async def fake_investments(client, items, *, max_rows, include_closed):
        return InvestmentFetch()

    async def fake_movements(client, positions, *, max_rows, window):
        seen["window"] = window
        return MovementFetch()

    monkeypatch.setattr(mod, "fetch_investments", fake_investments)
    monkeypatch.setattr(mod, "fetch_movements", fake_movements)

    await mod.list_investment_transactions(date_from="2026-01-01", date_to="2026-06-30")

    assert seen["window"].start.isoformat() == "2026-01-01"
    assert seen["window"].end.isoformat() == "2026-06-30"


async def test_movements_refuses_both_a_day_count_and_a_date_range(monkeypatch) -> None:
    from mcp.server.mcpserver.exceptions import ToolError

    from pluggy_mcp import server as mod

    _stub_state(monkeypatch, [_account("aaaaaaaa-0000-0000-0000-000000000000")])

    with pytest.raises(ToolError, match="not both"):
        await mod.list_investment_transactions(days=30, date_from="2026-01-01")


async def test_an_unknown_investment_id_says_how_to_find_a_real_one(monkeypatch) -> None:
    from mcp.server.mcpserver.exceptions import ToolError

    from pluggy_mcp import server as mod
    from pluggy_mcp.investments import InvestmentFetch

    _stub_state(monkeypatch, [_account("aaaaaaaa-0000-0000-0000-000000000000")])

    async def fake_investments(client, items, *, max_rows, include_closed):
        return InvestmentFetch()

    monkeypatch.setattr(mod, "fetch_investments", fake_investments)

    with pytest.raises(ToolError, match="list_investments with ids=true"):
        await mod.list_investment_transactions(investment_id="nope")


async def test_the_categories_tool_takes_no_arguments(tools) -> None:
    """130 rows is the whole vocabulary and costs little, so there is nothing to filter."""
    properties = (tools["list_categories"].input_schema.get("properties") or {}).keys()

    assert set(properties) == set()


@pytest.mark.parametrize(
    "rule",
    [
        "A PARENT DOES NOT MATCH ITS CHILDREN.",
        "a parent with no rows of its own returns\nnothing",
        "pass each\ndescendant",
        "Transactions carry the English name",
        "never filter with it",
        "a transaction can carry no category\nat all",
    ],
)
async def test_the_categories_description_states_every_trap(tools, rule: str) -> None:
    assert rule in (tools["list_categories"].description or "")


async def test_categories_passes_the_client_and_ceiling_through(monkeypatch) -> None:
    from pluggy_mcp import server as mod
    from pluggy_mcp.categories import CategoryTree

    api = _stub_state(monkeypatch, [_account("aaaaaaaa-0000-0000-0000-000000000000")])
    seen = {}

    async def fake_categories(client, *, max_rows):
        seen.update(client=client, max_rows=max_rows)
        return CategoryTree()

    monkeypatch.setattr(mod, "fetch_categories", fake_categories)

    out = await mod.list_categories()

    assert seen["client"] is api
    assert seen["max_rows"] == 800
    assert out


async def test_the_ofx_tool_takes_the_documented_arguments(tools) -> None:
    properties = (tools["ofx_transactions"].input_schema.get("properties") or {}).keys()

    assert set(properties) == {"file", "ids"}


@pytest.mark.parametrize(
    "rule",
    [
        "Needs no Pluggy account",
        "only tool here that reads the filesystem",
        "climbs out of it, or any other extension, is refused",
        "`flow` comes from the sign of TRNAMT",
        "must not be counted twice",
    ],
)
async def test_the_ofx_description_states_every_trap(tools, rule: str) -> None:
    assert rule in (tools["ofx_transactions"].description or "")


async def test_ofx_lists_the_directory_when_given_no_file(monkeypatch, tmp_path) -> None:
    from pluggy_mcp import server as mod
    from pluggy_mcp.config import Config

    monkeypatch.setattr(mod, "load_config", lambda: Config(statements_dir=tmp_path))
    (tmp_path / "nov.ofx").write_text("<OFX><BANKTRANLIST></BANKTRANLIST></OFX>")

    out = await mod.ofx_transactions()

    assert "nov.ofx" in out
    assert "Pass one by name" in out


async def test_ofx_reads_the_named_file(monkeypatch, tmp_path) -> None:
    from pluggy_mcp import server as mod
    from pluggy_mcp.config import Config

    monkeypatch.setattr(mod, "load_config", lambda: Config(statements_dir=tmp_path))
    (tmp_path / "nov.ofx").write_text(
        "<OFX><BANKMSGSRSV1><STMTRS><CURDEF>BRL\n"
        "<BANKACCTFROM><ACCTID>12349999</BANKACCTFROM>\n"
        "<BANKTRANLIST><STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261105"
        "<TRNAMT>-10.00<FITID>A<MEMO>CAFE</STMTTRN></BANKTRANLIST>"
        "</STMTRS></BANKMSGSRSV1></OFX>"
    )

    out = await mod.ofx_transactions(file="nov.ofx")

    assert "CAFE" in out
    assert "\tout\t10.00\t" in out


async def test_ofx_refuses_a_path_outside_the_directory_through_the_tool(
    monkeypatch, tmp_path
) -> None:
    """The fence has to hold at the tool boundary, not only in the helper."""
    from mcp.server.mcpserver.exceptions import ToolError

    from pluggy_mcp import server as mod
    from pluggy_mcp.config import Config

    (tmp_path / "secret.ofx").write_text("x")
    inside = tmp_path / "statements"
    inside.mkdir()
    monkeypatch.setattr(mod, "load_config", lambda: Config(statements_dir=inside))

    with pytest.raises(ToolError, match="outside the statements directory"):
        await mod.ofx_transactions(file="../secret.ofx")


TOOL_CALLS = {
    "list_connections": lambda m: m.list_connections(),
    "list_accounts": lambda m: m.list_accounts(),
    "list_transactions": lambda m: m.list_transactions(days=30),
    "search_transactions": lambda m: m.search_transactions(text="uber"),
    "list_credit_card_bills": lambda m: m.list_credit_card_bills(),
    "list_investments": lambda m: m.list_investments(),
    "list_loans": lambda m: m.list_loans(),
    "list_investment_transactions": lambda m: m.list_investment_transactions(),
    "list_categories": lambda m: m.list_categories(),
    "ofx_transactions": lambda m: m.ofx_transactions(),
}


async def test_every_registered_tool_is_exercised_below(tools) -> None:
    """So a new tool cannot quietly skip the setup-error check.

    Asks the server which tools it registered rather than guessing from the
    module's names. An earlier version matched a `list_`/`search_` prefix, and
    ofx_transactions slipped past it unexercised.
    """
    assert set(tools) == set(TOOL_CALLS)


# ofx_transactions reaches no API, so a missing credential must NOT stop it.
# Its own config error is checked separately, just below.
NEEDS_CREDENTIALS = sorted(set(TOOL_CALLS) - {"ofx_transactions"})


@pytest.mark.parametrize("name", NEEDS_CREDENTIALS)
async def test_a_setup_error_reaches_the_model_from_every_tool(monkeypatch, name) -> None:
    """ToolError is the only exception the SDK passes a message for; every other
    one arrives as a bare "Error executing tool", hiding the fix."""
    from mcp.server.mcpserver.exceptions import ToolError

    from pluggy_mcp import server as mod

    async def boom():
        raise mod.ConfigError("PLUGGY_CLIENT_ID is not set")

    monkeypatch.setattr(mod._state, "get", boom)

    with pytest.raises(ToolError, match="PLUGGY_CLIENT_ID"):
        await TOOL_CALLS[name](mod)


async def test_ofx_works_with_no_pluggy_credentials_at_all(monkeypatch, tmp_path) -> None:
    """The one tool that needs no Pluggy account. If it touched _state it would.

    An earlier version routed it through _client(), which loads credentials, so a
    machine with no PLUGGY_CLIENT_ID could not read a file off its own disk.
    """
    from pluggy_mcp import server as mod
    from pluggy_mcp.config import Config

    async def boom():
        raise mod.ConfigError("PLUGGY_CLIENT_ID is not set")

    monkeypatch.setattr(mod._state, "get", boom)
    monkeypatch.setattr(mod, "load_config", lambda: Config(statements_dir=tmp_path))

    out = await mod.ofx_transactions()

    assert "No OFX statement in" in out


async def test_a_broken_config_reaches_the_model_from_ofx(monkeypatch) -> None:
    from mcp.server.mcpserver.exceptions import ToolError

    from pluggy_mcp import server as mod

    def broken():
        raise mod.ConfigError("config.yml is not valid YAML")

    monkeypatch.setattr(mod, "load_config", broken)

    with pytest.raises(ToolError, match="not valid YAML"):
        await mod.ofx_transactions()


def test_no_two_modules_export_the_same_name_into_the_server() -> None:
    """ofx.render_statement was shadowed by transactions.render_statement.

    Both were imported into server.py, the later import won, and the OFX tool
    silently rendered through the wrong function. Nothing failed until a test
    called it.
    """
    import ast
    from collections import defaultdict
    from pathlib import Path

    source = Path(__file__).resolve().parents[1] / "src" / "pluggy_mcp" / "server.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))

    origins: dict[str, list[str]] = defaultdict(list)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level:
            for alias in node.names:
                origins[alias.asname or alias.name].append(node.module or "")

    clashes = {name: where for name, where in origins.items() if len(where) > 1}
    assert not clashes, f"imported from two modules under one name: {clashes}"
