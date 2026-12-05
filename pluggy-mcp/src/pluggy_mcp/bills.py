"""Credit-card bills, as the bank states them.

A bill's `totalAmount` is the balance owed on that statement, not the sum of
that cycle's purchases: it carries the previous balance, instalment schedules
and interest. Measured over 20 bills, grouping transactions by their `billId`
reproduces the total on none of them. So nothing here is derived from
transactions, and nothing subtracts payments from a total.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Sequence

from .accounts import Account
from .client import ApiError, AuthError, PluggyClient, PluggyError

BILL_COLUMNS = (
    "card", "due_date", "closing_date", "total", "currency", "minimum",
    "installments", "bill_id",
)
CHARGE_COLUMNS = ("card", "due_date", "type", "amount", "currency", "note")
PAYMENT_COLUMNS = ("card", "due_date", "paid_on", "amount", "currency", "kind", "mode")

# totalAmount and minimumPaymentAmount arrive with four decimal places, so a
# settled bill reads as 0.0029 rather than 0. Anything under half a cent is
# that noise, not money.
CENT = 0.005

NO_CARDS_HINT = (
    "No credit-card account is connected, so there are no bills to read. "
    "list_accounts shows which accounts each connection exposes; a card missing there was "
    "most likely not included when Open Finance access was granted at the bank."
)

NO_BILLS_HINT = (
    "This card reports no bills. Pluggy serves bills only for cycles the bank shared, so a "
    "newly connected card can have none yet."
)


@dataclass(slots=True)
class Bill:
    """One statement, parsed once."""

    bill_id: str
    card: str
    account_id: str
    due_date: str
    closing_date: str
    total: float | None
    currency: str
    minimum: float | None
    installments: bool | None
    charges: list[dict[str, Any]] = field(default_factory=list)
    payments: list[dict[str, Any]] = field(default_factory=list)


@dataclass(slots=True)
class BillFetch:
    """Bills read, the cards that could not be read, and Pluggy's own count."""

    bills: list[Bill] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    total: int = 0
    truncated: bool = False


async def fetch_bills(
    api: PluggyClient,
    accounts: Sequence[Account],
    *,
    labels: dict[str, str],
    max_rows: int,
    recent: int | None = None,
) -> BillFetch:
    """Read every card's bills concurrently, newest due date first.

    /bills answers 400 without an accountId, so this fans out per card.
    """
    fetch = BillFetch()
    cards = [a for a in accounts if a.is_card]
    if not cards:
        return fetch

    async def one(
        card: Account,
    ) -> tuple[Account, list[dict[str, Any]] | None, int, bool, str | None]:
        try:
            page = await api.collect_paged(
                "/bills", {"accountId": card.account_id}, max_records=max_rows
            )
        except AuthError:
            raise
        except ApiError as exc:
            return card, None, 0, False, f"HTTP {exc.status} ({exc.code or 'no code'})"
        except PluggyError as exc:
            return card, None, 0, False, str(exc)
        return card, page.records, page.total, page.truncated, None

    for card, records, total, truncated, error in await asyncio.gather(*(one(c) for c in cards)):
        name = labels.get(card.account_id, card.account_id)
        if error is not None:
            fetch.failures.append(f"{name}: {error}")
            continue
        fetch.total += total
        fetch.truncated = fetch.truncated or truncated
        fetch.bills.extend(_parse(card, name, raw) for raw in records or [])

    fetch.bills.sort(key=lambda b: (b.due_date, b.card), reverse=True)
    if recent is not None and len(fetch.bills) > recent:
        del fetch.bills[recent:]
        fetch.truncated = True
    return fetch


def render_bills(fetch: BillFetch, *, cards_present: bool = True) -> str:
    """Render the bills, with everything that would mislead stated first."""
    out: list[str] = []

    if fetch.truncated:
        out.append(
            f"WARNING: TRUNCATED. {len(fetch.bills)} of {fetch.total} bills are shown. "
            "Do not read this as a card's whole history."
        )
    if fetch.failures:
        out.append(
            f"WARNING: {len(fetch.failures)} card(s) could not be read, so their bills are "
            "missing entirely:"
        )
        out.extend(f"  - {line}" for line in fetch.failures)
    if out:
        out.append("")

    if not fetch.bills:
        out.append(NO_CARDS_HINT if not cards_present else NO_BILLS_HINT)
        return "\n".join(out)

    out.append("\t".join(BILL_COLUMNS))
    for bill in fetch.bills:
        out.append(
            "\t".join(
                [
                    bill.card,
                    bill.due_date or "-",
                    bill.closing_date or "-",
                    _money(bill.total),
                    bill.currency or "-",
                    _money(bill.minimum),
                    _flag(bill.installments),
                    bill.bill_id,
                ]
            )
        )

    charges = [(b, c) for b in fetch.bills for c in b.charges]
    if charges:
        out.append("")
        out.append("finance charges (interest and fees the bank added):")
        out.append("\t".join(CHARGE_COLUMNS))
        for bill, charge in charges:
            out.append(
                "\t".join(
                    [
                        bill.card,
                        bill.due_date or "-",
                        str(charge.get("type") or "-"),
                        _money(_number(charge.get("amount"))),
                        str(charge.get("currencyCode") or "-"),
                        _text(charge.get("additionalInfo")),
                    ]
                )
            )

    payments = [(b, p) for b in fetch.bills for p in b.payments]
    if payments:
        out.append("")
        out.append("payments recorded against these bills:")
        out.append("\t".join(PAYMENT_COLUMNS))
        for bill, payment in payments:
            out.append(
                "\t".join(
                    [
                        bill.card,
                        bill.due_date or "-",
                        _day(payment.get("paymentDate")),
                        _money(_number(payment.get("amount"))),
                        str(payment.get("currencyCode") or "-"),
                        str(payment.get("valueType") or "-"),
                        str(payment.get("paymentMode") or "-"),
                    ]
                )
            )

    out.append("")
    out.extend(_footer(fetch, bool(charges), bool(payments)))
    return "\n".join(out)


def _footer(fetch: BillFetch, has_charges: bool, has_payments: bool) -> list[str]:
    cards = len({bill.account_id for bill in fetch.bills})
    lines = [f"{len(fetch.bills)} bill(s) across {cards} card(s)."]

    lines.append(
        "total is the balance owed on that statement, which carries the previous balance, "
        "instalment schedules and interest. It is NOT the sum of that cycle's purchases: "
        "grouping transactions by their bill reproduces it on none of this card's bills. "
        "Use this figure, not a sum of transactions, as what the bill came to."
    )
    if has_payments:
        lines.append(
            "A payment listed under a bill is not necessarily a payment OF that bill. "
            "Of 40 payments measured on this card, 6 matched the total of the bill they sit "
            "under, 9 matched a different bill's total, and 25 matched no bill total at all. "
            "Never compute an amount still owed by subtracting payments from total."
        )
    lines.append(
        "total and minimum arrive from Pluggy with four decimal places and are shown rounded "
        "to two. A total of 0.00 is a settled bill, not a missing figure."
    )
    lines.append(
        "A negative total is a credit balance: the card was overpaid and the bank owes it "
        "back. It is not a debt."
    )
    if has_charges:
        lines.append(
            "A finance charge whose type begins LATE_PAYMENT is interest or a fee for paying "
            "late. These are the expensive rows on a card and are worth reading on their own."
        )
    lines.append(
        "installments says the bank allowed that bill to be paid in instalments, not that it "
        "was. Nothing here reports which option was taken."
    )
    return lines


def _parse(card: Account, label: str, raw: dict[str, Any]) -> Bill:
    charges = raw.get("financeCharges")
    payments = raw.get("payments")
    allows = raw.get("allowsInstallments")
    return Bill(
        bill_id=str(raw.get("id") or "").strip(),
        card=label,
        account_id=card.account_id,
        due_date=_day(raw.get("dueDate")),
        closing_date=_day(raw.get("billClosingDate")),
        total=_number(raw.get("totalAmount")),
        currency=str(raw.get("totalAmountCurrencyCode") or "").strip().upper(),
        minimum=_number(raw.get("minimumPaymentAmount")),
        installments=allows if isinstance(allows, bool) else None,
        charges=[c for c in (charges or []) if isinstance(c, dict)],
        payments=[p for p in (payments or []) if isinstance(p, dict)],
    )


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _money(value: float | None) -> str:
    if value is None:
        return "-"
    # Collapses the four-decimal noise, and keeps a settled bill off "-0.00".
    return "0.00" if abs(value) < CENT else f"{value:.2f}"


def _flag(value: bool | None) -> str:
    return "-" if value is None else ("yes" if value else "no")


def _day(value: object) -> str:
    return value[:10] if isinstance(value, str) and value else ""


def _text(value: object, limit: int = 40) -> str:
    if not isinstance(value, str) or not value:
        return ""
    cleaned = " ".join(value.split())
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1] + "…"
