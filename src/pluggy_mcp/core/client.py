"""Read-only HTTP client for the Pluggy API.

Pluggy's API can move money. Three independent things prevent reaching it:
`_request` hard-codes GET and is the only method that issues a request;
`READABLE_PATHS` allowlists readable paths; `FORBIDDEN_SUBSTRINGS` is checked
on every path even when the allowlist matched.
"""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit

import httpx

BASE_URL = "https://api.pluggy.ai"

# An apiKey is valid for 2h. It is cached and reused: POST /auth is rate-limited
# and re-authenticating per call is the usual way to hit that limit.
KEY_TTL_SECONDS = 2 * 60 * 60
KEY_REFRESH_MARGIN_SECONDS = 5 * 60

# 500 records per page on both paginators, so this caps a runaway loop at 100k.
MAX_PAGES = 200

_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"

READABLE_PATHS: tuple[str, ...] = (
    r"/v2/items",
    rf"/items/{_UUID}",
    r"/accounts",
    rf"/accounts/{_UUID}",
    r"/transactions",
    rf"/transactions/{_UUID}",
    r"/v2/transactions",
    r"/bills",
    r"/investments",
    rf"/investments/{_UUID}",
    rf"/investments/{_UUID}/transactions",
    r"/loans",
    rf"/loans/{_UUID}",
    r"/categories",
    rf"/categories/{_UUID}",
)

FORBIDDEN_SUBSTRINGS: tuple[str, ...] = (
    "payment",
    "boleto",
    "smart-transfer",
    "pix",
    "transfer",
    "withdraw",
    "connect_token",
    "connect-token",
    "consent",
    "webhook",
    "identity",
)

_ALLOWED = tuple(re.compile(rf"^{pattern}$") for pattern in READABLE_PATHS)


class PluggyError(Exception):
    """Base class for errors raised by this module."""


class PathNotAllowed(PluggyError):
    """The path is not on the readable allowlist."""


class ForbiddenPath(PluggyError):
    """The path contains a substring that may never be requested."""


class AuthError(PluggyError):
    """POST /auth refused the client credentials."""


class ApiError(PluggyError):
    """Pluggy answered with a non-2xx status."""

    def __init__(self, status: int, code: str | None, message: str, path: str) -> None:
        self.status = status
        self.code = code
        self.path = path
        super().__init__(f"{status} on {path}: {code or ''} {message}".strip())


def api_error_text(exc: ApiError) -> str:
    """What to tell the model about a non-2xx answer, per status.

    Shared by every tool that fans out over items, so that a 404 reads the same
    way whichever one hit it.
    """
    if exc.status == 404:
        return "no such item for this application; check the id in config.yml"
    if exc.status == 403:
        return f"forbidden ({exc.code or 'no code'}); the item may belong to another application"
    return f"HTTP {exc.status} ({exc.code or 'no code'})"


@dataclass(slots=True)
class PagedResult:
    """A page-number listing. `total` is Pluggy's own count, valid even if truncated."""

    records: list[dict[str, Any]]
    total: int
    truncated: bool = False


@dataclass(slots=True)
class CursorResult:
    """A cursor listing. No total: /v2 endpoints do not return one."""

    records: list[dict[str, Any]]
    next_cursor: str | None = None
    truncated: bool = False


def check_path(path: str) -> None:
    """Raise unless `path` is readable. Both checks always run."""
    if not path.startswith("/") or path.startswith("//"):
        raise PathNotAllowed(f"path must be server-relative and start with '/': {path!r}")

    # Query stripped: the path decides the endpoint, and an opaque base64 cursor
    # can contain a forbidden substring by chance.
    bare = urlsplit(path).path
    lowered = bare.lower()

    for needle in FORBIDDEN_SUBSTRINGS:
        if needle in lowered:
            raise ForbiddenPath(
                f"path {bare!r} contains the forbidden substring {needle!r}; "
                "this server cannot reach that surface"
            )

    if not any(rx.match(bare) for rx in _ALLOWED):
        raise PathNotAllowed(f"path {bare!r} is not on the read-only allowlist")


class PluggyClient:
    """Read-only access to Pluggy, with cached auth and both paginators.

    Credentials are arguments, never read from the environment here.
    """

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        base_url: str = BASE_URL,
        clock: Callable[[], float] = time.monotonic,
        timeout: float = 30.0,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._base_url = base_url.rstrip("/")
        # monotonic: a key's age must not move with the wall clock (NTP step,
        # laptop suspend).
        self._clock = clock
        self._api_key: str | None = None
        self._key_issued_at = 0.0
        # Collapses the cold-start stampede when tools fan out across accounts.
        self._auth_lock = asyncio.Lock()
        self._http = httpx.AsyncClient(
            base_url=self._base_url,
            transport=transport,
            timeout=timeout,
            headers={"Accept": "application/json"},
        )

    async def __aenter__(self) -> "PluggyClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    # auth
    def _key_is_fresh(self) -> bool:
        if self._api_key is None:
            return False
        return self._clock() - self._key_issued_at < KEY_TTL_SECONDS - KEY_REFRESH_MARGIN_SECONDS

    async def _api_key_for_request(self, *, force_refresh: bool = False) -> str:
        if not force_refresh and self._key_is_fresh():
            return self._api_key  # type: ignore[return-value]

        async with self._auth_lock:
            # Re-checked inside the lock, or the waiters each log in again.
            if not force_refresh and self._key_is_fresh():
                return self._api_key  # type: ignore[return-value]
            await self._authenticate()
            return self._api_key  # type: ignore[return-value]

    async def _authenticate(self) -> None:
        response = await self._http.post(
            "/auth",
            json={"clientId": self._client_id, "clientSecret": self._client_secret},
            headers={"Content-Type": "application/json"},
        )
        if response.status_code == 401:
            code = _error_code(response)
            if code == "CLIENT_DISABLED":
                raise AuthError(
                    "Pluggy reports this application is disabled (CLIENT_DISABLED); "
                    "check it at dashboard.pluggy.ai"
                )
            raise AuthError(
                f"Pluggy rejected the client credentials ({code or 'CLIENT_KEYS_UNAUTHORIZED'}); "
                "check PLUGGY_CLIENT_ID and PLUGGY_CLIENT_SECRET"
            )
        if response.status_code >= 400:
            raise AuthError(f"POST /auth failed with {response.status_code}")

        key = response.json().get("apiKey")
        if not key:
            raise AuthError("POST /auth returned no apiKey")
        self._api_key = key
        self._key_issued_at = self._clock()

    # requests
    async def _request(self, path: str, params: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """GET `path`. The only method here that issues a request."""
        check_path(path)

        # `or None`, never an empty dict: httpx reads `params={}` as "replace the
        # query with nothing", which would strip a cursor already in the path.
        query = _clean(params) or None

        api_key = await self._api_key_for_request()
        response = await self._http.get(path, params=query, headers={"X-API-KEY": api_key})

        if response.status_code == 401:
            # Key expired mid-session or was revoked. Retry exactly once: a loop
            # would hammer /auth with a bad credential pair.
            api_key = await self._api_key_for_request(force_refresh=True)
            response = await self._http.get(path, params=query, headers={"X-API-KEY": api_key})

        if response.status_code >= 400:
            raise ApiError(
                response.status_code, _error_code(response), _error_message(response), path
            )
        return response.json()

    async def get(self, path: str, params: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Read one resource or one unpaginated listing."""
        return await self._request(path, params)

    async def collect_paged(
        self,
        path: str,
        params: Mapping[str, Any] | None = None,
        *,
        max_records: int | None = None,
        page_size: int = 500,
    ) -> PagedResult:
        """Walk a `page`/`pageSize` listing. Stops at `totalPages` or `max_records`."""
        records: list[dict[str, Any]] = []
        total = 0
        page = 1
        truncated = False

        while page <= MAX_PAGES:
            payload = await self._request(
                path, {**_clean(params), "page": page, "pageSize": page_size}
            )
            total = int(payload.get("total") or 0)
            batch = payload.get("results") or []
            records.extend(batch)

            if max_records is not None and len(records) >= max_records:
                del records[max_records:]
                truncated = True
                break

            total_pages = int(payload.get("totalPages") or 1)
            # `not batch` guards an endpoint claiming more pages than it serves.
            if page >= total_pages or not batch:
                break
            page += 1

        if max_records is not None and total > len(records):
            truncated = True
        return PagedResult(records=records, total=total or len(records), truncated=truncated)

    async def collect_cursor(
        self,
        path: str,
        params: Mapping[str, Any] | None = None,
        *,
        max_records: int | None = None,
        after: str | None = None,
    ) -> CursorResult:
        """Walk a `/v2` cursor listing, passing `next` through as received."""
        records: list[dict[str, Any]] = []
        truncated = False
        seen: set[str] = set()

        query = {**_clean(params), **({"after": after} if after else {})}
        next_query: str | None = None
        pages = 0

        while pages < MAX_PAGES:
            if next_query is None:
                payload = await self._request(path, query)
            else:
                # Appended to the path, not passed as params: httpx would
                # re-encode the opaque cursor and corrupt it.
                payload = await self._request(f"{path}{next_query}")

            records.extend(payload.get("results") or [])
            next_query = payload.get("next") or None
            pages += 1

            if max_records is not None and len(records) >= max_records:
                del records[max_records:]
                truncated = True
                break
            if next_query is None:
                break
            if not next_query.startswith("?"):
                raise PluggyError(f"unexpected cursor from Pluggy: {next_query!r}")
            if next_query in seen:
                raise PluggyError("Pluggy returned a repeating pagination cursor")
            seen.add(next_query)
        else:
            truncated = True

        return CursorResult(
            records=records,
            next_cursor=next_query if truncated else None,
            truncated=truncated,
        )


def _clean(params: Mapping[str, Any] | None) -> dict[str, Any]:
    """Drop None values, so optional filters can be passed unconditionally."""
    if not params:
        return {}
    return {k: v for k, v in params.items() if v is not None}


def _error_body(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


def _error_code(response: httpx.Response) -> str | None:
    body = _error_body(response)
    code = body.get("codeDescription") or body.get("code")
    return str(code) if code is not None else None


def _error_message(response: httpx.Response) -> str:
    body = _error_body(response)
    return str(body.get("message") or response.text[:200])
