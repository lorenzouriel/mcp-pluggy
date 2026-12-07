"""list_connections: the status table, the 48h rule, and the degraded banner."""

from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest

from pluggy_mcp.core.client import PluggyClient
from pluggy_mcp.tools.connections import (
    COLUMNS,
    STALE_AFTER_HOURS,
    Connection,
    fetch_connections,
    render_connections,
)

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)

ITEM_A = "9f0d2a3e-1111-4b5c-8d7e-6f5a4b3c2d1e"
ITEM_B = "2b7c4d5e-6f70-4a81-9b2c-3d4e5f607182"


def item(
    *,
    status: str = "UPDATED",
    last_updated: str | None = "2026-12-04T04:00:00.000Z",
    execution: str | None = "SUCCESS",
    **extra: object,
) -> dict:
    payload = {
        "connector": {"id": 200, "name": "MeuPluggy"},
        "status": status,
        "executionStatus": execution,
        "lastUpdatedAt": last_updated,
        "products": ["ACCOUNTS", "CREDIT_CARDS", "TRANSACTIONS"],
    }
    payload.update(extra)
    return payload


def body(text: str) -> list[str]:
    return [line for line in text.splitlines() if line]


def test_a_healthy_connection_has_no_warning() -> None:
    out = render_connections([Connection(ITEM_A, item())], now=NOW)

    assert "WARNING" not in out
    assert out.splitlines()[0] == "\t".join(COLUMNS)
    row = next(line for line in out.splitlines() if line.startswith(ITEM_A)).split("\t")
    assert row[2] == "UPDATED"
    assert row[4] == "8h"
    assert row[5] == "no"


def test_a_degraded_connection_warns_on_the_first_line() -> None:
    """One broken bank is the normal state, so it degrades rather than failing."""
    connections = [
        Connection(ITEM_A, item()),
        Connection(ITEM_B, item(status="LOGIN_ERROR", last_updated="2026-11-28T03:10:00.000Z")),
    ]

    out = render_connections(connections, now=NOW)
    first = out.splitlines()[0]

    assert first.startswith("WARNING")
    assert "1 of 2" in first
    assert "will be short" in first
    assert ITEM_B in out
    assert "credentials were rejected" in out
    assert "meu.pluggy.ai" in out
    # The healthy one is still returned.
    assert any(line.startswith(ITEM_A) for line in out.splitlines())


def test_an_updated_but_old_connection_is_flagged_stale() -> None:
    """UPDATED with ancient data means the upstream connection is broken."""
    old = "2026-11-30T12:00:00.000Z"  # 4 days before NOW
    out = render_connections([Connection(ITEM_A, item(last_updated=old))], now=NOW)

    assert "stale" in out
    assert "4d" in out
    row = next(line for line in out.splitlines() if line.startswith(ITEM_A)).split("\t")
    assert row[5] == "yes"


@pytest.mark.parametrize(
    "hours, expected_stale",
    [(1, "no"), (47, "no"), (STALE_AFTER_HOURS, "no"), (STALE_AFTER_HOURS + 1, "yes")],
)
def test_the_staleness_boundary(hours: int, expected_stale: str) -> None:
    last = datetime.fromtimestamp(NOW.timestamp() - hours * 3600, tz=timezone.utc)
    stamp = last.strftime("%Y-%m-%dT%H:%M:%S.000Z")

    out = render_connections([Connection(ITEM_A, item(last_updated=stamp))], now=NOW)
    row = next(line for line in out.splitlines() if line.startswith(ITEM_A)).split("\t")

    assert row[5] == expected_stale


def test_a_never_synced_connection_says_so() -> None:
    out = render_connections(
        [Connection(ITEM_A, item(status="WAITING_USER_ACTION", last_updated=None))], now=NOW
    )
    row = next(line for line in out.splitlines() if line.startswith(ITEM_A)).split("\t")

    assert row[3] == "never"
    assert row[5] == "never synced"


def test_an_unreachable_item_names_the_config_file() -> None:
    """The likely first-run mistake: an item id that is wrong or not ours."""
    out = render_connections(
        [Connection(ITEM_A, error="no such item for this application; check the id in config.yml")],
        now=NOW,
    )

    assert "UNREACHABLE" in out
    assert "config.yml" in out
    assert ITEM_A in out


def test_notes_carry_detail_only_when_present() -> None:
    healthy = render_connections([Connection(ITEM_A, item())], now=NOW)
    assert "executionStatus" not in healthy
    assert "error:" not in healthy

    broken = render_connections(
        [
            Connection(
                ITEM_A,
                item(
                    status="LOGIN_ERROR",
                    execution="INVALID_CREDENTIALS",
                    error={"code": "INVALID_CREDENTIALS", "message": "Invalid credentials."},
                    consecutiveFailedLoginAttempts=3,
                ),
            )
        ],
        now=NOW,
    )
    assert "executionStatus: INVALID_CREDENTIALS" in broken
    assert "Invalid credentials." in broken
    assert "consecutive failed logins: 3" in broken


def test_a_pending_user_action_is_surfaced_with_its_deadline() -> None:
    out = render_connections(
        [
            Connection(
                ITEM_A,
                item(
                    status="WAITING_USER_ACTION",
                    last_updated=None,
                    userAction={
                        "instructions": "Authorize the device in your bank app",
                        "expiresAt": "2026-12-04T12:45:00.000Z",
                    },
                ),
            )
        ],
        now=NOW,
    )

    assert "Authorize the device in your bank app" in out
    assert "expires 2026-12-04T12:45Z" in out


def test_the_legend_covers_only_the_statuses_present() -> None:
    out = render_connections([Connection(ITEM_A, item())], now=NOW)

    assert "UPDATED: last sync finished successfully" in out
    assert "LOGIN_ERROR:" not in out


def test_the_freshness_ceiling_is_always_stated() -> None:
    out = render_connections([Connection(ITEM_A, item())], now=NOW)

    assert "No tool here can trigger a sync" in out
    assert "Today's spending is not answerable." in out


def test_an_unrecognised_status_is_not_reported_as_healthy() -> None:
    """A status Pluggy adds later must not be silently treated as fine."""
    out = render_connections([Connection(ITEM_A, item(status="MERGING"))], now=NOW)

    assert "WARNING" in out
    assert "unrecognised status" in out


async def test_fetch_reads_every_item_and_survives_one_failure(stub) -> None:
    stub.on(f"/items/{ITEM_A}", httpx.Response(200, json=item()))
    stub.on(
        f"/items/{ITEM_B}",
        httpx.Response(404, json={"code": 404, "message": "Item not found"}),
    )

    async with PluggyClient("id", "secret", transport=stub.transport) as api:
        connections = await fetch_connections(api, [ITEM_A, ITEM_B])

    assert [c.item_id for c in connections] == [ITEM_A, ITEM_B]
    assert connections[0].payload is not None
    assert connections[1].payload is None
    assert "config.yml" in (connections[1].error or "")


async def test_fetch_authenticates_once_for_all_items(stub) -> None:
    for item_id in (ITEM_A, ITEM_B):
        stub.on(f"/items/{item_id}", httpx.Response(200, json=item()))

    async with PluggyClient("id", "secret", transport=stub.transport) as api:
        await fetch_connections(api, [ITEM_A, ITEM_B])

    assert stub.auth_calls == 1


async def test_bad_credentials_fail_the_whole_call_not_each_row(stub) -> None:
    """Otherwise every bank would appear broken at once, which is not what happened."""
    from pluggy_mcp.core.client import AuthError

    stub.fail_auth(401, codeDescription="CLIENT_KEYS_UNAUTHORIZED")

    async with PluggyClient("id", "secret", transport=stub.transport) as api:
        with pytest.raises(AuthError):
            await fetch_connections(api, [ITEM_A, ITEM_B])
