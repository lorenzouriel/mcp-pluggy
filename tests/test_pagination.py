"""Both paginators. Truncation must never be silent."""

from __future__ import annotations

import httpx
import pytest

from pluggy_mcp.core.client import PluggyError, PluggyClient

ACCOUNT = "562b795d-1653-429f-be86-74ead9502813"


def page(records: int, *, page_no: int, total: int, total_pages: int) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "total": total,
            "totalPages": total_pages,
            "page": page_no,
            "results": [{"id": f"p{page_no}-{i}"} for i in range(records)],
        },
    )


def cursor_page(records: int, *, tag: str, next_query: str | None) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "results": [{"id": f"{tag}-{i}"} for i in range(records)],
            "next": next_query,
        },
    )


async def test_paged_walks_every_page(stub) -> None:
    stub.on(
        "/investments",
        page(2, page_no=1, total=5, total_pages=3),
        page(2, page_no=2, total=5, total_pages=3),
        page(1, page_no=3, total=5, total_pages=3),
    )

    async with PluggyClient("id", "secret", transport=stub.transport) as api:
        result = await api.collect_paged("/investments", {"itemId": ACCOUNT})

    assert len(result.records) == 5
    assert result.total == 5
    assert result.truncated is False
    assert len(stub.data_calls) == 3


async def test_paged_truncates_visibly_and_keeps_the_real_total(stub) -> None:
    stub.on(
        "/investments",
        page(500, page_no=1, total=1847, total_pages=4),
        page(500, page_no=2, total=1847, total_pages=4),
    )

    async with PluggyClient("id", "secret", transport=stub.transport) as api:
        result = await api.collect_paged("/investments", max_records=800)

    assert len(result.records) == 800
    assert result.total == 1847
    assert result.truncated is True


async def test_paged_stops_when_a_page_comes_back_empty(stub) -> None:
    """An endpoint claiming more pages than it serves must not loop."""
    stub.on(
        "/investments",
        page(2, page_no=1, total=99, total_pages=50),
        page(0, page_no=2, total=99, total_pages=50),
    )

    async with PluggyClient("id", "secret", transport=stub.transport) as api:
        result = await api.collect_paged("/investments")

    assert len(result.records) == 2
    assert len(stub.data_calls) == 2


async def test_cursor_follows_next_until_null(stub) -> None:
    stub.on(
        "/v2/transactions",
        cursor_page(2, tag="a", next_query=f"?accountId={ACCOUNT}&after=Y3Vyc29yLTE="),
        cursor_page(1, tag="b", next_query=None),
    )

    async with PluggyClient("id", "secret", transport=stub.transport) as api:
        result = await api.collect_cursor("/v2/transactions", {"accountId": ACCOUNT})

    assert len(result.records) == 3
    assert result.next_cursor is None
    assert result.truncated is False


async def test_cursor_is_sent_back_byte_identical(stub) -> None:
    """Pluggy's cursor is opaque. Re-encoding its base64 would corrupt it."""
    nxt = f"?accountId={ACCOUNT}&after=MjAyMC0xMC0xNVQwMDowMDowMC4wMDBafGE4NTM0Yzg1=="
    stub.on(
        "/v2/transactions",
        cursor_page(1, tag="a", next_query=nxt),
        cursor_page(1, tag="b", next_query=None),
    )

    async with PluggyClient("id", "secret", transport=stub.transport) as api:
        await api.collect_cursor("/v2/transactions", {"accountId": ACCOUNT})

    assert str(stub.data_calls[1].url).endswith(nxt)


async def test_cursor_truncates_and_hands_back_the_cursor_to_continue(stub) -> None:
    """No total exists on /v2, so a live cursor is the only signal more remain."""
    nxt = "?after=bmV4dC1wYWdl"
    stub.on("/v2/transactions", cursor_page(500, tag="a", next_query=nxt))

    async with PluggyClient("id", "secret", transport=stub.transport) as api:
        result = await api.collect_cursor("/v2/transactions", max_records=300)

    assert len(result.records) == 300
    assert result.truncated is True
    assert result.next_cursor == nxt


async def test_cursor_resumes_from_a_given_after(stub) -> None:
    stub.on("/v2/transactions", cursor_page(1, tag="a", next_query=None))

    async with PluggyClient("id", "secret", transport=stub.transport) as api:
        await api.collect_cursor("/v2/transactions", {"accountId": ACCOUNT}, after="Y3Vyc29y")

    assert "after=Y3Vyc29y" in stub.data_calls[0].url.query.decode()


async def test_a_repeating_cursor_raises(stub) -> None:
    nxt = "?after=c2FtZQ=="
    stub.on("/v2/transactions", cursor_page(1, tag="a", next_query=nxt))

    async with PluggyClient("id", "secret", transport=stub.transport) as api:
        with pytest.raises(PluggyError, match="repeating"):
            await api.collect_cursor("/v2/transactions")


async def test_a_malformed_cursor_raises(stub) -> None:
    stub.on("/v2/transactions", cursor_page(1, tag="a", next_query="https://evil.example/steal"))

    async with PluggyClient("id", "secret", transport=stub.transport) as api:
        with pytest.raises(PluggyError, match="unexpected cursor"):
            await api.collect_cursor("/v2/transactions")
