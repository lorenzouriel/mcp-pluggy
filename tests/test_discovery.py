"""Item discovery: ask Pluggy which connections the application has."""

from __future__ import annotations

import httpx
import pytest

from pluggy_mcp.core.client import PluggyClient
from pluggy_mcp.tools.connections import (
    NO_ITEMS_HINT,
    DiscoveryUnavailable,
    discover_connections,
    render_connections,
    resolve_connections,
)

ITEM_A = "eb496963-ae65-42ef-afce-9a944fecce75"
ITEM_B = "254d6604-1119-413b-a174-6f6895dccf07"


def full_item(item_id: str) -> dict:
    return {
        "id": item_id,
        "connector": {"id": 200, "name": "MeuPluggy"},
        "status": "UPDATED",
        "executionStatus": "SUCCESS",
        "lastUpdatedAt": "2026-12-04T04:00:00.000Z",
        "products": ["ACCOUNTS", "TRANSACTIONS"],
    }


def listing(*items: dict, next_query: str | None = None) -> httpx.Response:
    return httpx.Response(200, json={"results": list(items), "next": next_query})


def client(stub) -> PluggyClient:
    return PluggyClient("id", "secret", transport=stub.transport)


async def test_discovery_uses_the_listing_payload_directly(stub) -> None:
    """The listing carries whole items, so no follow-up read is needed."""
    stub.on("/v2/items", listing(full_item(ITEM_A), full_item(ITEM_B)))

    async with client(stub) as api:
        connections = await discover_connections(api)

    assert [c.item_id for c in connections] == [ITEM_A, ITEM_B]
    assert all(c.payload is not None for c in connections)
    # One listing call, no per-item reads.
    assert [c.url.path for c in stub.data_calls] == ["/v2/items"]


async def test_discovery_reads_an_item_the_listing_left_thin(stub) -> None:
    """Guards against a listing that returns ids without status or connector."""
    stub.on("/v2/items", listing({"id": ITEM_A}))
    stub.on(f"/items/{ITEM_A}", httpx.Response(200, json=full_item(ITEM_A)))

    async with client(stub) as api:
        connections = await discover_connections(api)

    assert len(connections) == 1
    assert (connections[0].payload or {}).get("status") == "UPDATED"
    assert f"/items/{ITEM_A}" in [c.url.path for c in stub.data_calls]


async def test_discovery_follows_pagination(stub) -> None:
    stub.on(
        "/v2/items",
        listing(full_item(ITEM_A), next_query="?after=Y3Vyc29y"),
        listing(full_item(ITEM_B)),
    )

    async with client(stub) as api:
        connections = await discover_connections(api)

    assert len(connections) == 2


async def test_discovery_skips_an_entry_with_no_id(stub) -> None:
    stub.on("/v2/items", listing({"status": "UPDATED"}, full_item(ITEM_A)))

    async with client(stub) as api:
        connections = await discover_connections(api)

    assert [c.item_id for c in connections] == [ITEM_A]


@pytest.mark.parametrize("status", [403, 404, 405])
async def test_a_closed_listing_tells_you_to_configure_ids(stub, status: int) -> None:
    """Listing is opt-in per team, so it may simply not be available."""
    stub.on(
        "/v2/items",
        httpx.Response(status, json={"codeDescription": "LIST_ITEMS_FEATURE_NOT_ENABLED"}),
    )

    async with client(stub) as api:
        with pytest.raises(DiscoveryUnavailable, match="config.yml"):
            await discover_connections(api)


async def test_other_errors_are_not_mistaken_for_a_closed_listing(stub) -> None:
    stub.on("/v2/items", httpx.Response(500, json={"message": "boom"}))

    async with client(stub) as api:
        with pytest.raises(Exception) as excinfo:
            await discover_connections(api)

    assert not isinstance(excinfo.value, DiscoveryUnavailable)


async def test_configured_ids_win_over_discovery(stub) -> None:
    """An explicit list stays authoritative, so discovery can never widen it."""
    stub.on(f"/items/{ITEM_A}", httpx.Response(200, json=full_item(ITEM_A)))

    async with client(stub) as api:
        connections, origin = await resolve_connections(api, [ITEM_A])

    assert origin == "config.yml"
    assert [c.item_id for c in connections] == [ITEM_A]
    assert "/v2/items" not in [c.url.path for c in stub.data_calls]


async def test_no_configured_ids_falls_back_to_discovery(stub) -> None:
    stub.on("/v2/items", listing(full_item(ITEM_A)))

    async with client(stub) as api:
        connections, origin = await resolve_connections(api, [])

    assert origin == "discovered from Pluggy"
    assert [c.item_id for c in connections] == [ITEM_A]


async def test_an_empty_application_explains_the_dashboard_step(stub) -> None:
    """Zero items is the state we actually hit: connector enabled, none connected."""
    stub.on("/v2/items", listing())

    async with client(stub) as api:
        connections, _ = await resolve_connections(api, [])

    assert connections == []
    rendered = render_connections(connections)
    assert rendered == NO_ITEMS_HINT
    assert "Connected Items" in rendered
    assert "not Sandbox" in rendered


def test_the_origin_is_stated_in_the_output() -> None:
    from pluggy_mcp.tools.connections import Connection

    out = render_connections(
        [Connection(ITEM_A, payload=full_item(ITEM_A))], origin="discovered from Pluggy"
    )

    assert "1 connection(s), discovered from Pluggy." in out
