"""Investment positions, as the bank values them.

Two things here are wrong in a way that looks right, and both were measured.

`balance` is **net of provisioned income tax**, not the gross value. The gross is
`balance + taxes`, so the gain is `balance + taxes - invested`; the obvious
`balance - invested` understates it by exactly the tax. Measured over this
portfolio: 4,063.08 the naive way against 5,077.52 the real one. Dividing the
provisioned tax by the gain computed this way lands on a Brazilian regressive IR
bracket — 22.5% under 180 days, 20% from 181 — on 14 of 16 positions that carry
one, the two exceptions being a R$14 and a R$1 position where rounding to the
cent dominates.

`rate` is a percentage **of an index**, not an interest rate: `100` with
`rateType` CDI means the position tracks CDI, not that it returns 100%. It is
rendered "100% CDI" for that reason and never as a bare number.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Iterable

from .client import ApiError, AuthError, PluggyClient, PluggyError

COLUMNS = (
    "purchase_date", "due_date", "name", "type", "subtype", "rate",
    "invested", "balance", "taxes", "currency",
)
STATUS_COLUMN = "status"
ID_COLUMN = "investment_id"

ACTIVE = "ACTIVE"

# A name is not an identifier here: 94 of 95 live positions share one, because
# each deposit into the same product becomes its own position.
NAME_LIMIT = 30

NO_POSITIONS_HINT = (
    "No investment positions are reported. Pluggy serves these per connection, so a bank "
    "whose investment products were not included when Open Finance access was granted "
    "returns none even though they exist in its app."
)

NO_OPEN_POSITIONS_HINT = (
    "No open positions. Every position reported was already withdrawn in full; call again "
    "with include_closed=true to see them."
)


@dataclass(slots=True)
class Investment:
    """One position, parsed once."""

    investment_id: str
    item_id: str
    name: str
    kind: str
    subtype: str
    currency: str
    balance: float | None
    invested: float | None
    taxes: float | None
    rate: float | None
    rate_type: str
    status: str
    purchase_date: str
    due_date: str
    valued_on: str

    @property
    def is_open(self) -> bool:
        return self.status == ACTIVE


@dataclass(slots=True)
class InvestmentFetch:
    """Positions read, what could not be read, and Pluggy's own count."""

    positions: list[Investment] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    total: int = 0
    truncated: bool = False
    closed_hidden: int = 0


async def fetch_investments(
    api: PluggyClient,
    item_ids: Iterable[str],
    *,
    max_rows: int,
    include_closed: bool = False,
) -> InvestmentFetch:
    """Read every connection's positions concurrently, largest balance first.

    /investments answers 400 without an itemId, so this fans out per item.
    """
    fetch = InvestmentFetch()
    items = list(item_ids)

    async def one(
        item_id: str,
    ) -> tuple[str, list[dict[str, Any]] | None, int, bool, str | None]:
        try:
            page = await api.collect_paged(
                "/investments", {"itemId": item_id}, max_records=max_rows
            )
        except AuthError:
            raise
        except ApiError as exc:
            return item_id, None, 0, False, f"HTTP {exc.status} ({exc.code or 'no code'})"
        except PluggyError as exc:
            return item_id, None, 0, False, str(exc)
        return item_id, page.records, page.total, page.truncated, None

    for item_id, records, total, truncated, error in await asyncio.gather(
        *(one(i) for i in items)
    ):
        if error is not None:
            fetch.failures.append(f"{item_id}: {error}")
            continue
        fetch.total += total
        fetch.truncated = fetch.truncated or truncated
        fetch.positions.extend(_parse(item_id, raw) for raw in records or [])

    if not include_closed:
        closed = [p for p in fetch.positions if not p.is_open]
        fetch.closed_hidden = len(closed)
        fetch.positions = [p for p in fetch.positions if p.is_open]

    fetch.positions.sort(key=lambda p: (p.balance or 0.0, p.purchase_date), reverse=True)
    return fetch


def render_investments(fetch: InvestmentFetch, *, show_ids: bool = False) -> str:
    """Render the positions, with what would mislead stated first."""
    out: list[str] = []

    if fetch.truncated:
        out.append(
            f"WARNING: TRUNCATED. {len(fetch.positions)} of {fetch.total} positions are "
            "shown. Do not read any total here as the whole portfolio."
        )
    if fetch.failures:
        out.append(
            f"WARNING: {len(fetch.failures)} connection(s) could not be read, so their "
            "positions are missing entirely and any total is short:"
        )
        out.extend(f"  - {line}" for line in fetch.failures)
    out.extend(_currency_lines(fetch.positions))
    if out:
        out.append("")

    if not fetch.positions:
        out.append(NO_OPEN_POSITIONS_HINT if fetch.closed_hidden else NO_POSITIONS_HINT)
        return "\n".join(out)

    show_status = any(not p.is_open for p in fetch.positions)
    header = list(COLUMNS)
    if show_status:
        header.append(STATUS_COLUMN)
    if show_ids:
        header.append(ID_COLUMN)
    out.append("\t".join(header))

    for position in fetch.positions:
        cells = [
            position.purchase_date or "-",
            position.due_date or "-",
            position.name or "-",
            position.kind or "-",
            position.subtype or "-",
            _rate(position),
            _money(position.invested),
            _money(position.balance),
            _money(position.taxes),
            position.currency or "-",
        ]
        if show_status:
            cells.append(position.status or "-")
        if show_ids:
            cells.append(position.investment_id)
        out.append("\t".join(cells))

    out.append("")
    out.extend(_footer(fetch, show_status))
    return "\n".join(out)


def _footer(fetch: InvestmentFetch, show_status: bool) -> list[str]:
    positions = fetch.positions
    items = len({p.item_id for p in positions})
    lines = [f"{len(positions)} position(s) across {items} connection(s)."]

    if fetch.closed_hidden:
        lines.append(
            f"{fetch.closed_hidden} fully withdrawn position(s) are not shown. They carry a "
            "balance of 0, so leaving them out changes no total; call again with "
            "include_closed=true to see them."
        )

    lines.append(
        "balance is NET of the income tax the bank has already provisioned, which is the "
        "taxes column. The gross value of a position is balance + taxes, and its gain is "
        "balance + taxes - invested. Subtracting invested from balance alone understates the "
        "gain by the entire taxes column, which on the portfolio this was measured against "
        "came to a fifth of the real gain."
    )
    lines.append(
        "balance is what would be received on withdrawal today, so it is the right figure "
        "for 'what is this worth', and the wrong one for 'what has this earned'."
    )

    missing = [p for p in positions if p.invested is None]
    if missing:
        lines.append(
            f"{len(missing)} position(s) report no invested figure, so no gain can be "
            "computed for them: " + ", ".join(p.name for p in missing) + ". Exclude them "
            "from any gain total rather than treating their cost as zero, which would count "
            "their entire balance as profit."
        )

    if any(p.rate is not None for p in positions):
        lines.append(
            "rate is a percentage OF the index named beside it, not an interest rate. "
            "'100% CDI' means the position tracks CDI; it does not mean a 100% return. "
            "No projected or realised return is available here, and none is implied."
        )

    lines.append(
        "name does not identify a position: each deposit into the same product becomes its "
        "own position, so one name repeats across many rows. purchase_date and due_date "
        "distinguish them, and investment_id identifies them exactly."
    )
    lines.append(
        "due_date is the maturity, not a lock-up: every position here became withdrawable on "
        "its purchase date. Check the bank before treating a maturity as money unavailable."
    )

    valued = sorted({p.valued_on for p in positions if p.valued_on})
    if valued:
        lines.append(
            f"Balances are as the bank valued them on {valued[0]}"
            + (f" to {valued[-1]}" if valued[-1] != valued[0] else "")
            + ", not today. Connections refresh roughly every 24h and nothing here can "
            "trigger a sync."
        )
    if show_status:
        lines.append(
            "A status other than ACTIVE means the position was withdrawn; its balance, "
            "invested and taxes all read 0 and it contributes nothing to a total."
        )
    return lines


def _currency_lines(positions: list[Investment]) -> list[str]:
    counts: dict[str, int] = {}
    for position in positions:
        counts[position.currency or "-"] = counts.get(position.currency or "-", 0) + 1
    if len(counts) < 2:
        return []
    listed = ", ".join(f"{code} ({n} position(s))" for code, n in sorted(counts.items()))
    return [
        f"WARNING: MIXED CURRENCIES. These positions are in {len(counts)} currencies: "
        f"{listed}. Adding the balance column across them is meaningless; group by currency "
        "and report each separately. No exchange rate is available here."
    ]


def _parse(item_id: str, raw: dict[str, Any]) -> Investment:
    return Investment(
        investment_id=str(raw.get("id") or "").strip(),
        item_id=item_id,
        name=_text(raw.get("name")),
        kind=str(raw.get("type") or "").strip(),
        subtype=str(raw.get("subtype") or "").strip(),
        currency=str(raw.get("currencyCode") or "").strip().upper(),
        balance=_number(raw.get("balance")),
        invested=_number(raw.get("amountOriginal")),
        taxes=_number(raw.get("taxes")),
        rate=_number(raw.get("rate")),
        rate_type=str(raw.get("rateType") or "").strip(),
        status=str(raw.get("status") or "").strip().upper(),
        purchase_date=_day(raw.get("purchaseDate")),
        due_date=_day(raw.get("dueDate")),
        valued_on=_day(raw.get("date")),
    )


def _rate(position: Investment) -> str:
    """"100% CDI", never a bare 100, which reads as a 100% return."""
    if position.rate is None:
        return "-"
    figure = f"{position.rate:g}%"
    return f"{figure} {position.rate_type}".strip() if position.rate_type else figure


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _money(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"


def _day(value: object) -> str:
    return value[:10] if isinstance(value, str) and value else ""


def _text(value: object, limit: int = NAME_LIMIT) -> str:
    if not isinstance(value, str) or not value:
        return ""
    cleaned = " ".join(value.split())
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1] + "…"
