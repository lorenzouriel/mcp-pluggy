"""Per-connection status and data freshness."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

from .client import ApiError, AuthError, PluggyClient, PluggyError

# Meu Pluggy refreshes roughly every 24h and nothing here can trigger a sync, so
# a gap beyond two cycles is a broken connection rather than a late one.
STALE_AFTER_HOURS = 48

STATUS_MEANING: dict[str, str] = {
    "UPDATED": "last sync finished successfully",
    "UPDATING": "a sync is running now; data may be incomplete until it finishes",
    "LOGIN_ERROR": "credentials were rejected; auto-sync has stopped until they are re-entered",
    "OUTDATED": "credentials are valid but the last sync failed; it can be retried",
    "WAITING_USER_INPUT": "waiting on an MFA code or similar to continue",
    "WAITING_USER_ACTION": "waiting on an action in the bank's own app to continue",
}

UNREACHABLE = "UNREACHABLE"
COLUMNS = ("item", "connector", "status", "last_updated_at", "age", "stale", "products")

_FIX_HINT = "Fix these at meu.pluggy.ai; this server cannot trigger a sync."

NO_ITEMS_HINT = (
    "Pluggy reports no connections for this application. The MeuPluggy connector can be "
    "enabled without any connection having been created from it, which is the usual cause. "
    "In the Pluggy Dashboard open your application, create a connection, pick the MeuPluggy "
    "connector (not your own bank, not Sandbox), sign in to Meu Pluggy and authorize it. "
    "The connection then appears under Connected Items."
)


class DiscoveryUnavailable(PluggyError):
    """This application may not list its own items, so ids must be configured."""


@dataclass(slots=True)
class Connection:
    """One configured item: either its payload, or why it could not be read."""

    item_id: str
    payload: dict[str, Any] | None = None
    error: str | None = None


async def fetch_connections(api: PluggyClient, item_ids: Iterable[str]) -> list[Connection]:
    """Read every item concurrently. One failure never sinks the others."""

    async def one(item_id: str) -> Connection:
        try:
            return Connection(item_id, payload=await api.get(f"/items/{item_id}"))
        except AuthError:
            # Not this item's fault and not survivable: reporting it per row would
            # look like every bank broke at once.
            raise
        except ApiError as exc:
            return Connection(item_id, error=_api_error_text(exc))
        except PluggyError as exc:
            return Connection(item_id, error=str(exc))

    return list(await asyncio.gather(*(one(item_id) for item_id in item_ids)))


async def discover_connections(api: PluggyClient) -> list[Connection]:
    """Ask Pluggy which items this application has.

    Listing is opt-in per team, so a 403 means ids have to be configured instead.
    """
    try:
        listing = await api.collect_cursor("/v2/items")
    except ApiError as exc:
        if exc.status in (403, 404, 405):
            raise DiscoveryUnavailable(
                f"this application cannot list its own items ({exc.code or exc.status}); "
                "put the item ids in config.yml instead"
            ) from exc
        raise

    full: list[Connection] = []
    needs_fetch: list[str] = []
    for item in listing.records:
        item_id = str(item.get("id") or "").strip()
        if not item_id:
            continue
        # The listing usually carries the whole item. Fall back to reading it when
        # it does not, so the table never shows blanks for a healthy connection.
        if item.get("status") and item.get("connector"):
            full.append(Connection(item_id, payload=item))
        else:
            needs_fetch.append(item_id)

    if needs_fetch:
        full.extend(await fetch_connections(api, needs_fetch))
    return full


async def resolve_connections(
    api: PluggyClient, item_ids: Sequence[str]
) -> tuple[list[Connection], str]:
    """Configured ids win; with none, discover them. Returns the rows and their origin."""
    if item_ids:
        return await fetch_connections(api, item_ids), "config.yml"
    return await discover_connections(api), "discovered from Pluggy"


def degraded_lines(connections: Sequence[Connection]) -> list[str]:
    """One line per connection that is not delivering data; empty when all are fine.

    For tools that return data rather than status: a short month is the failure
    this prevents, and it is otherwise entirely plausible.
    """
    lines: list[str] = []
    for conn in connections:
        if conn.payload is None:
            lines.append(f"{conn.item_id} {UNREACHABLE}: {conn.error}")
            continue
        status = str(conn.payload.get("status") or "UNKNOWN")
        if status != "UPDATED":
            lines.append(
                f"{conn.item_id} {status}: {STATUS_MEANING.get(status, 'unrecognised status')}"
            )
    if lines:
        lines.append(f"{_FIX_HINT} Call list_connections for the full picture.")
    return lines


def render_connections(
    connections: Sequence[Connection],
    *,
    now: datetime | None = None,
    origin: str | None = None,
) -> str:
    """Render the status table, with anything wrong stated before the data."""
    moment = now or datetime.now(timezone.utc)

    if not connections:
        return NO_ITEMS_HINT

    rows: list[tuple[str, ...]] = []
    broken: list[str] = []
    stale: list[str] = []
    notes: list[str] = []
    statuses: list[str] = []

    for conn in connections:
        if conn.payload is None:
            rows.append((conn.item_id, "-", UNREACHABLE, "-", "-", "-", "-"))
            broken.append(f"{conn.item_id} {UNREACHABLE}: {conn.error}")
            statuses.append(UNREACHABLE)
            continue

        item = conn.payload
        status = str(item.get("status") or "UNKNOWN")
        statuses.append(status)

        last = _parse_time(item.get("lastUpdatedAt"))
        age_hours = None if last is None else (moment - last).total_seconds() / 3600
        is_stale = age_hours is None or age_hours > STALE_AFTER_HOURS

        rows.append(
            (
                conn.item_id,
                str((item.get("connector") or {}).get("name") or "-"),
                status,
                _format_time(last),
                _format_age(age_hours),
                "never synced" if age_hours is None else ("yes" if is_stale else "no"),
                ",".join(item.get("products") or []) or "-",
            )
        )

        if status != "UPDATED":
            broken.append(
                f"{conn.item_id} {status} "
                f"(last data {_format_time(last)}, {_format_age(age_hours)} ago): "
                f"{STATUS_MEANING.get(status, 'unrecognised status')}"
            )
        elif is_stale:
            stale.append(
                f"{conn.item_id} reports UPDATED but its newest data is "
                f"{_format_age(age_hours)} old"
            )

        notes.extend(_item_notes(conn.item_id, item))

    out: list[str] = []

    if broken:
        out.append(
            f"WARNING: {len(broken)} of {len(connections)} connections are not delivering "
            "data. Any total covering them will be short, and a month may come back "
            "smaller than it really was."
        )
        out.extend(f"  - {line}" for line in broken)
        out.append(f"  {_FIX_HINT}")
    if stale:
        out.append(
            f"WARNING: {len(stale)} connection(s) are stale "
            f"(no new data in over {STALE_AFTER_HOURS}h):"
        )
        out.extend(f"  - {line}" for line in stale)
        out.append(f"  {_FIX_HINT}")
    if out:
        out.append("")

    out.append("\t".join(COLUMNS))
    out.extend("\t".join(row) for row in rows)

    if notes:
        out.append("")
        out.extend(notes)

    present = [s for s in dict.fromkeys(statuses) if s in STATUS_MEANING]
    if present:
        out.append("")
        out.extend(f"{status}: {STATUS_MEANING[status]}" for status in present)

    out.append("")
    if origin:
        out.append(f"{len(connections)} connection(s), {origin}.")
    out.append(
        "No tool here can trigger a sync, so this is as fresh as the data gets. "
        "Today's spending is not answerable."
    )
    return "\n".join(out)


def _item_notes(item_id: str, item: dict[str, Any]) -> list[str]:
    """Detail worth seeing, emitted only when present, to keep the table lean."""
    notes: list[str] = []
    short = item_id[:8]

    execution = item.get("executionStatus")
    if execution and execution != "SUCCESS":
        notes.append(f"{short} executionStatus: {execution}")

    error = item.get("error")
    if isinstance(error, dict) and (error.get("message") or error.get("code")):
        notes.append(f"{short} error: {error.get('code') or ''} {error.get('message') or ''}".strip())
    elif isinstance(error, str) and error:
        notes.append(f"{short} error: {error}")

    action = item.get("userAction")
    if isinstance(action, dict) and action.get("instructions"):
        expires = _parse_time(action.get("expiresAt"))
        suffix = f" (expires {_format_time(expires)})" if expires else ""
        notes.append(f"{short} action needed: {action['instructions']}{suffix}")

    detail = item.get("statusDetail")
    if detail:
        notes.append(f"{short} statusDetail: {detail}")

    consent = _parse_time(item.get("consentExpiresAt"))
    if consent is not None:
        notes.append(f"{short} consent expires {_format_time(consent)}")

    failures = item.get("consecutiveFailedLoginAttempts") or 0
    if isinstance(failures, int) and failures > 0:
        notes.append(f"{short} consecutive failed logins: {failures}")

    return notes


def _api_error_text(exc: ApiError) -> str:
    if exc.status == 404:
        return "no such item for this application; check the id in config.yml"
    if exc.status == 403:
        return f"forbidden ({exc.code or 'no code'}); the item may belong to another application"
    return f"HTTP {exc.status} ({exc.code or 'no code'})"


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _format_time(moment: datetime | None) -> str:
    if moment is None:
        return "never"
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def _format_age(hours: float | None) -> str:
    if hours is None:
        return "never"
    if hours < 0:
        return "0h"
    if hours < 48:
        return f"{int(hours)}h"
    return f"{int(hours // 24)}d"
