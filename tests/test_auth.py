"""Auth caching, the 2h TTL, and the single retry on 401."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from pluggy_mcp.core.client import (
    KEY_REFRESH_MARGIN_SECONDS,
    KEY_TTL_SECONDS,
    ApiError,
    AuthError,
    PluggyClient,
)


def make_client(stub, clock=None) -> PluggyClient:
    kwargs = {"transport": stub.transport}
    if clock is not None:
        kwargs["clock"] = clock
    return PluggyClient("client-id", "client-secret", **kwargs)


async def test_first_call_authenticates_and_sends_the_key(stub) -> None:
    async with make_client(stub) as api:
        await api.get("/accounts")

    assert stub.auth_calls == 1
    assert stub.calls[0].url.path == "/auth"
    assert stub.keys_used == ["key-1"]


async def test_credentials_go_only_to_auth(stub) -> None:
    async with make_client(stub) as api:
        await api.get("/accounts")

    assert b"client-secret" in stub.calls[0].content
    for call in stub.data_calls:
        assert b"client-secret" not in (call.content or b"")


async def test_key_is_reused_across_calls(stub) -> None:
    async with make_client(stub) as api:
        await api.get("/accounts")
        await api.get("/categories")
        await api.get("/accounts")

    assert stub.auth_calls == 1
    assert stub.keys_used == ["key-1", "key-1", "key-1"]


async def test_key_is_kept_until_the_refresh_margin(stub, clock) -> None:
    async with make_client(stub, clock) as api:
        await api.get("/accounts")
        clock.advance(KEY_TTL_SECONDS - KEY_REFRESH_MARGIN_SECONDS - 1)
        await api.get("/accounts")

    assert stub.auth_calls == 1


async def test_key_is_renewed_at_the_refresh_margin(stub, clock) -> None:
    """Renewed five minutes early, so no request carries a key that may die mid-flight."""
    async with make_client(stub, clock) as api:
        await api.get("/accounts")
        clock.advance(KEY_TTL_SECONDS - KEY_REFRESH_MARGIN_SECONDS)
        await api.get("/accounts")

    assert stub.auth_calls == 2
    assert stub.keys_used == ["key-1", "key-2"]


async def test_401_triggers_one_reauth_and_a_retry(stub) -> None:
    stub.on("/accounts", httpx.Response(401, json={"message": "expired"}), httpx.Response(200, json={"results": [{"id": "a"}]}))

    async with make_client(stub) as api:
        payload = await api.get("/accounts")

    assert payload["results"] == [{"id": "a"}]
    assert stub.auth_calls == 2
    assert stub.keys_used == ["key-1", "key-2"]


async def test_a_second_401_raises_instead_of_looping(stub) -> None:
    """A wrong credential pair must not turn into a hammer on /auth."""
    stub.on("/accounts", httpx.Response(401, json={"message": "nope"}))

    async with make_client(stub) as api:
        with pytest.raises(ApiError) as excinfo:
            await api.get("/accounts")

    assert excinfo.value.status == 401
    assert stub.auth_calls == 2
    assert len(stub.data_calls) == 2


async def test_bad_credentials_name_the_env_vars(stub) -> None:
    stub.fail_auth(401, codeDescription="CLIENT_KEYS_UNAUTHORIZED")

    async with make_client(stub) as api:
        with pytest.raises(AuthError, match="PLUGGY_CLIENT_ID"):
            await api.get("/accounts")


async def test_disabled_application_is_reported_as_such(stub) -> None:
    stub.fail_auth(401, codeDescription="CLIENT_DISABLED")

    async with make_client(stub) as api:
        with pytest.raises(AuthError, match="CLIENT_DISABLED"):
            await api.get("/accounts")


async def test_auth_without_an_apikey_is_an_error(stub) -> None:
    stub.fail_auth(200)

    async with make_client(stub) as api:
        with pytest.raises(AuthError, match="no apiKey"):
            await api.get("/accounts")


async def test_concurrent_calls_authenticate_once(stub) -> None:
    """Tools fan out across accounts; a cold start must not stampede /auth."""
    async with make_client(stub) as api:
        await asyncio.gather(*(api.get("/accounts") for _ in range(8)))

    assert stub.auth_calls == 1
    assert stub.keys_used == ["key-1"] * 8


async def test_api_errors_carry_status_code_and_path(stub) -> None:
    stub.on(
        "/accounts",
        httpx.Response(403, json={"codeDescription": "LIST_ITEMS_FEATURE_NOT_ENABLED", "message": "nope"}),
    )

    async with make_client(stub) as api:
        with pytest.raises(ApiError) as excinfo:
            await api.get("/accounts")

    error = excinfo.value
    assert error.status == 403
    assert error.code == "LIST_ITEMS_FEATURE_NOT_ENABLED"
    assert error.path == "/accounts"


async def test_none_params_are_dropped(stub) -> None:
    async with make_client(stub) as api:
        await api.get("/accounts", {"itemId": "abc", "dateFrom": None})

    query = stub.data_calls[0].url.query.decode()
    assert "itemId=abc" in query
    assert "dateFrom" not in query
