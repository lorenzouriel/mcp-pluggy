"""Movements in and out of investment positions.

The reason to want these is a return, and the measurement says they cannot
give you one on their own. Three findings, over 332 live movements across 101
positions.

**Summing BUY is not the `invested` column of `list_investments`.** A
position's `amountOriginal` is the cost basis *still held*: it is reduced in
proportion to the units withdrawn. `sum(BUY amount) x remaining quantity /
bought quantity` reproduced it on 94 of the 94 positions where both sides are
reported, with no exceptions. So `sum(BUY)` is everything ever contributed, a
larger figure, and comparing it against a position's balance computes a return
that is wrong by every withdrawal ever made.

**Contributions are not complete.** 5 positions report SELL rows and no BUY at
all, one of them still open with a balance of R$6,868.90, and 1 position
reports no movements whatsoever. A missing BUY is indistinguishable from a
position that was never bought.

**`income_tax` is not the tax withheld.** `amount` is gross and `net` is what
reached the account; `amount - net` accounted for exactly the declared
`incomeTax + iof` on 193 of 329 rows and exceeded it on the other 136, where
`net` is a round figure the bank delivered after withholding more than it
declared. `net` was never above `amount`.

Unlike `/v2/transactions`, which rejects every filter (§5a), this endpoint
accepts `from` and `to` and honours them inclusively on both ends. The window
is still the whole history unless asked otherwise, because narrowing it is how
the BUY that sets the cost basis goes missing.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Sequence

from .client import ApiError, AuthError, PluggyClient, PluggyError
from .investments import Investment
from .transactions import Window

COLUMNS = (
    "date", "position", "type", "amount", "net", "income_tax", "iof",
    "quantity", "unit_price", "currency",
)
ID_COLUMNS = ("investment_id", "movement_id")

BUY = "BUY"
TAX = "TAX"

# A position name identifies a product, not a position (§15), so the label
# carries the purchase date too. The name is kept short deliberately: 94 of 95
# live positions share one, so beyond telling a CDB from a fund it is noise
# repeated on every row.
NAME_LIMIT = 16

NO_POSITIONS_HINT = (
    "No investment position is reported, so there are no movements to read. list_investments "
    "shows which positions each connection exposes."
)

NO_MOVEMENTS_HINT = (
    "No movements are reported for these positions in this window. Pluggy serves these per "
    "position, and a bank that shared a balance without its movement history returns none."
)

UNKNOWN_POSITION_HINT = (
    "No position has that investment_id. Call list_investments with ids=true for the ids, "
    "and include_closed=true to see the withdrawn ones."
)


@dataclass(slots=True)
class Movement:
    """One movement in or out of a position, parsed once."""

    movement_id: str
    investment_id: str
    position: str
    date: str
    kind: str
    amount: float | None
    net: float | None
    income_tax: float | None
    iof: float | None
    quantity: float | None
    unit_price: float | None
    currency: str

    @property
    def is_in(self) -> bool:
        return self.kind == BUY


@dataclass(slots=True)
class MovementFetch:
    """Movements read, what could not be read, and Pluggy's own count."""

    movements: list[Movement] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    total: int = 0
    truncated: bool = False
    positions_read: int = 0
    positions_silent: list[str] = field(default_factory=list)


async def fetch_movements(
    api: PluggyClient,
    positions: Sequence[Investment],
    *,
    max_rows: int,
    window: Window | None = None,
) -> MovementFetch:
    """Read every position's movements concurrently, newest first.

    The fan-out is per position: the path carries the investment id, so there is
    no call that answers for all of them.
    """
    fetch = MovementFetch()
    if not positions:
        return fetch

    params = {}
    if window is not None:
        params = {"from": window.start.isoformat(), "to": window.end.isoformat()}

    async def one(
        position: Investment,
    ) -> tuple[Investment, list[dict[str, Any]] | None, int, bool, str | None]:
        path = f"/investments/{position.investment_id}/transactions"
        try:
            page = await api.collect_paged(path, params, max_records=max_rows)
        except AuthError:
            raise
        except ApiError as exc:
            return position, None, 0, False, f"HTTP {exc.status} ({exc.code or 'no code'})"
        except PluggyError as exc:
            return position, None, 0, False, str(exc)
        return position, page.records, page.total, page.truncated, None

    for position, records, total, truncated, error in await asyncio.gather(
        *(one(p) for p in positions)
    ):
        label = _label(position)
        if error is not None:
            fetch.failures.append(f"{label}: {error}")
            continue
        fetch.positions_read += 1
        fetch.total += total
        fetch.truncated = fetch.truncated or truncated
        if not records:
            fetch.positions_silent.append(label)
            continue
        fetch.movements.extend(_parse(position, label, raw) for raw in records)

    fetch.movements.sort(key=lambda m: (m.date, m.position), reverse=True)
    if len(fetch.movements) > max_rows:
        del fetch.movements[max_rows:]
        fetch.truncated = True
    return fetch


def render_movements(
    fetch: MovementFetch, *, show_ids: bool = False, positions_present: bool = True
) -> str:
    """Render the movements, with what would mislead stated first."""
    out: list[str] = []

    if fetch.truncated:
        out.append(
            f"WARNING: TRUNCATED. {len(fetch.movements)} of {fetch.total} movements are "
            "shown, the most recent first. Do not read any total here as a position's whole "
            "history."
        )
    if fetch.failures:
        out.append(
            f"WARNING: {len(fetch.failures)} position(s) could not be read, so their "
            "movements are missing entirely and any total is short:"
        )
        out.extend(f"  - {line}" for line in fetch.failures)
    out.extend(_currency_lines(fetch.movements))
    if out:
        out.append("")

    if not fetch.movements:
        out.append(NO_POSITIONS_HINT if not positions_present else NO_MOVEMENTS_HINT)
        return "\n".join(out)

    header = list(COLUMNS)
    if show_ids:
        header.extend(ID_COLUMNS)
    out.append("\t".join(header))

    for movement in fetch.movements:
        cells = [
            movement.date or "-",
            movement.position,
            movement.kind or "-",
            _money(movement.amount),
            _money(movement.net),
            _money(movement.income_tax),
            _money(movement.iof),
            _figure(movement.quantity),
            _figure(movement.unit_price),
            movement.currency or "-",
        ]
        if show_ids:
            cells.extend([movement.investment_id, movement.movement_id])
        out.append("\t".join(cells))

    out.append("")
    out.extend(_footer(fetch))
    return "\n".join(out)


def _footer(fetch: MovementFetch) -> list[str]:
    movements = fetch.movements
    positions = len({m.investment_id for m in movements})
    lines = [
        f"{len(movements)} movement(s) across {positions} position(s), "
        f"{fetch.positions_read} position(s) read."
    ]

    if fetch.positions_silent:
        lines.append(
            f"{len(fetch.positions_silent)} position(s) report no movements at all, so "
            "nothing here accounts for how they were funded: "
            + ", ".join(fetch.positions_silent[:8])
            + ("..." if len(fetch.positions_silent) > 8 else "")
        )

    lines.append(
        "type is the direction: BUY put money into the position, SELL took it out. TAX moves "
        "no money at all, so it is neither. Pluggy also returns a movementType of CREDIT or "
        "DEBIT, which carried no information beyond type on any row measured and is not "
        "printed."
    )
    lines.append(
        "DO NOT sum BUY and call it the amount invested. The invested column of "
        "list_investments is the cost basis still held, reduced in proportion to the units "
        "withdrawn, so it is smaller than everything ever contributed. Summing BUY here and "
        "comparing it against a position's balance computes a return that is wrong by every "
        "withdrawal made. Use the invested column for a gain, and these rows for when money "
        "moved."
    )
    lines.append(
        "A BUY can be missing: a position may report SELL rows and no purchase at all, which "
        "is indistinguishable here from one that was never bought. Never infer a cost basis "
        "from the absence of a BUY."
    )
    lines.append(
        "amount is the gross figure removed from or added to the position. net is what "
        "reached the account. amount - net is what was actually withheld, and it is NOT the "
        "income_tax column: the declared tax accounted for the whole gap on well under half "
        "the rows measured and fell short on the rest. Read amount - net as the withholding, "
        "and income_tax only as what the bank declared."
    )
    if any(m.kind == TAX for m in movements):
        lines.append(
            "A TAX row is tax taken in units, not in cash: no money reached an account, net "
            "is absent, and the position's quantity fell. Do not count it as a withdrawal."
        )
    lines.append(
        "amount is quantity x unit_price to the cent, so a row can be checked against "
        "itself. The same product does NOT reconcile at the position level, where balance "
        "is net of provisioned tax and the product is gross (see list_investments)."
    )
    lines.append(
        "date is the trade date. position is a name plus a purchase date, because one product "
        "name repeats across many positions; pass ids=true to join these rows to "
        "list_investments exactly."
    )
    lines.append(
        "The window is the whole reported history unless one was asked for. Narrowing it is "
        "how the BUY that sets a position's cost basis goes missing, so widen before "
        "concluding a position was never funded."
    )
    return lines


def _currency_lines(movements: list[Movement]) -> list[str]:
    counts: dict[str, int] = {}
    for movement in movements:
        counts[movement.currency or "-"] = counts.get(movement.currency or "-", 0) + 1
    if len(counts) < 2:
        return []
    listed = ", ".join(f"{code} ({n} movement(s))" for code, n in sorted(counts.items()))
    return [
        f"WARNING: MIXED CURRENCIES. These movements are in {len(counts)} currencies: "
        f"{listed}. Adding the amount columns across them is meaningless; group by currency "
        "and report each separately. No exchange rate is available here."
    ]


def _label(position: Investment) -> str:
    """A name plus its purchase date: the name alone identifies a product, not a position."""
    name = position.name or position.investment_id[:8]
    if len(name) > NAME_LIMIT:
        name = name[: NAME_LIMIT - 1] + "…"
    return f"{name} ({position.purchase_date})" if position.purchase_date else name


def _parse(position: Investment, label: str, raw: dict[str, Any]) -> Movement:
    expenses = raw.get("expenses") if isinstance(raw.get("expenses"), dict) else {}
    return Movement(
        movement_id=str(raw.get("id") or "").strip(),
        investment_id=position.investment_id,
        position=label,
        date=_day(raw.get("tradeDate") or raw.get("date")),
        kind=str(raw.get("type") or "").strip().upper(),
        amount=_number(raw.get("amount")),
        net=_number(raw.get("netAmount")),
        income_tax=_number(expenses.get("incomeTax")),
        iof=_number(expenses.get("iof")),
        quantity=_number(raw.get("quantity")),
        unit_price=_number(raw.get("value")),
        currency=position.currency,
    )


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _money(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"


def _figure(value: float | None) -> str:
    """Eight decimals, because that is what the identity below needs.

    Units and unit prices arrive with eight. amount = quantity x unit_price then
    holds to the cent on 331 of 332 live rows; rounded to five it holds on 159,
    and the footer sends the model to that very check.
    """
    return "-" if value is None else f"{value:.8f}".rstrip("0").rstrip(".")


def _day(value: object) -> str:
    return value[:10] if isinstance(value, str) and value else ""
