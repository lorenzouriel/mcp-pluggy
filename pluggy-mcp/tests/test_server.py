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


@pytest.mark.parametrize("name", ["list_connections", "list_accounts", "list_transactions"])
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
