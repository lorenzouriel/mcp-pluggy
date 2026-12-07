"""The read-only guarantee. If one of these fails, stop and fix it first."""

from __future__ import annotations

import re

import pytest

from pluggy_mcp.core import client as mod
from pluggy_mcp.core.client import (
    FORBIDDEN_SUBSTRINGS,
    READABLE_PATHS,
    ForbiddenPath,
    PathNotAllowed,
    PluggyClient,
    check_path,
)

ITEM = "9f0d2a3e-1111-4b5c-8d7e-6f5a4b3c2d1e"
ACCOUNT = "562b795d-1653-429f-be86-74ead9502813"


@pytest.mark.parametrize(
    "path",
    [
        f"/items/{ITEM}",
        "/accounts",
        f"/accounts/{ACCOUNT}",
        f"/accounts?itemId={ITEM}",
        "/transactions",
        f"/transactions/{ACCOUNT}",
        "/v2/transactions",
        f"/v2/transactions?accountId={ACCOUNT}&dateFrom=2026-01-01",
        f"/bills?accountId={ACCOUNT}",
        f"/investments?itemId={ITEM}",
        f"/investments/{ACCOUNT}",
        f"/investments/{ACCOUNT}/transactions",
        f"/loans?itemId={ITEM}",
        "/categories",
    ],
)
def test_readable_paths_are_allowed(path: str) -> None:
    check_path(path)


@pytest.mark.parametrize(
    "path",
    [
        "/payments",
        "/payments/requests",
        "/payments/customers",
        "/payments/receipts",
        "/boletos",
        "/smart-transfers/preauthorizations",
        "/pix-biometric/consents",
        "/payment-intents",
        "/webhooks",
        "/connect_token",
        "/identity",
        f"/identity?itemId={ITEM}",
    ],
)
def test_money_and_pii_paths_are_forbidden(path: str) -> None:
    with pytest.raises(ForbiddenPath):
        check_path(path)


@pytest.mark.parametrize(
    "path",
    [
        "/connectors",
        "/connectors/200",
        "/items",
        "/accounts/not-a-uuid",
        "/accountsmore",
        "/v3/transactions",
        "/",
        "",
        "accounts",
        "//evil.example/accounts",
        "https://evil.example/accounts",
        f"/accounts/{ACCOUNT}/../../something",
    ],
)
def test_unknown_paths_are_rejected(path: str) -> None:
    with pytest.raises((PathNotAllowed, ForbiddenPath)):
        check_path(path)


def test_forbidden_check_survives_a_wide_open_allowlist(monkeypatch: pytest.MonkeyPatch) -> None:
    """The second layer only earns its place by being redundant.

    Widen the allowlist to match anything, as a careless future edit might, and
    the payment routes must still be unreachable.
    """
    monkeypatch.setattr(mod, "_ALLOWED", (re.compile(r"^.*$"),))

    check_path("/anything-at-all")  # the allowlist is now useless, as intended

    for path in ("/payments", "/boletos", "/smart-transfers/x", "/pix-biometric/y"):
        with pytest.raises(ForbiddenPath):
            check_path(path)


def test_no_readable_path_contains_a_forbidden_substring() -> None:
    """Guards against adding a substring that silently kills a real endpoint.

    "transfer" is the live example: it must not match "/transactions".
    """
    for pattern in READABLE_PATHS:
        for needle in FORBIDDEN_SUBSTRINGS:
            assert needle not in pattern.lower(), f"{needle!r} disables {pattern!r}"


def test_forbidden_substring_in_a_cursor_does_not_block_pagination() -> None:
    """Cursors are opaque base64 and can contain 'pix' by chance.

    Only the path is checked, so a cursor that happens to spell a forbidden word
    must not break pagination at random.
    """
    check_path("/v2/transactions?after=MjAycGl4cGF5bWVudHRyYW5zZmVy")
    check_path(f"/accounts?itemId={ITEM}&q=payment")


async def test_rejected_path_issues_no_request_at_all(stub) -> None:
    """The check runs before auth, so a bad path costs no network call."""
    async with PluggyClient("id", "secret", transport=stub.transport) as api:
        with pytest.raises(ForbiddenPath):
            await api.get("/payments/requests")

    assert stub.calls == []
    assert stub.auth_calls == 0


def test_client_exposes_no_way_to_choose_a_method() -> None:
    """GET is a literal inside _request, not an argument anywhere above it."""
    import inspect

    for name in ("get", "collect_paged", "collect_cursor", "_request"):
        params = inspect.signature(getattr(PluggyClient, name)).parameters
        assert "method" not in params


def test_the_item_listing_is_readable_but_the_v1_route_is_not() -> None:
    """/v2/items is the cursor listing used for discovery; /items is POST-only."""
    check_path("/v2/items")
    check_path("/v2/items?after=Y3Vyc29y")

    with pytest.raises(PathNotAllowed):
        check_path("/items")
