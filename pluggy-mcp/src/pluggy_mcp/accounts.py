"""Accounts and balances across every connection."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from .client import ApiError, AuthError, PluggyClient, PluggyError

CREDIT = "CREDIT"

COLUMNS = ("account_id", "item", "name", "type", "subtype", "currency", "balance")
CARD_COLUMNS = ("limit", "available", "close_date", "due_date")

NO_ACCOUNTS_HINT = (
    "This connection reports no accounts. The bank authorisation covers which products are "
    "shared, so an account missing here was most likely not included when Open Finance "
    "access was granted. Re-authorise the bank at meu.pluggy.ai to add it."
)

_LABEL_WIDTH = 24


@dataclass(slots=True)
class Account:
    """One account, parsed once so every caller reads the same fields."""

    account_id: str
    item_id: str
    name: str
    kind: str
    subtype: str
    currency: str
    balance: float | None
    credit: dict[str, Any] = field(default_factory=dict)

    @property
    def is_card(self) -> bool:
        return self.kind == CREDIT


@dataclass(slots=True)
class AccountFetch:
    """Accounts that were read, plus the items that could not be."""

    accounts: list[Account] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)


async def fetch_accounts(api: PluggyClient, item_ids: Iterable[str]) -> AccountFetch:
    """Read every item's accounts concurrently. One failed item never sinks the rest.

    /accounts answers 400 without an itemId, so this fans out rather than listing.
    """

    async def one(item_id: str) -> tuple[str, list[dict[str, Any]] | None, str | None]:
        try:
            page = await api.collect_paged("/accounts", {"itemId": item_id})
        except AuthError:
            raise
        except ApiError as exc:
            return item_id, None, _api_error_text(exc)
        except PluggyError as exc:
            return item_id, None, str(exc)
        return item_id, page.records, None

    fetch = AccountFetch()
    for item_id, records, error in await asyncio.gather(*(one(i) for i in item_ids)):
        if error is not None:
            fetch.failures.append(f"{item_id}: {error}")
            continue
        fetch.accounts.extend(_parse(item_id, record) for record in records or [])
    return fetch


def label_accounts(accounts: Sequence[Account]) -> dict[str, str]:
    """A short, unique label per account id, so transaction rows carry no UUIDs.

    A UUID costs 36 characters on every row. Names are shorter and readable, and
    the id prefix is appended only where two accounts would otherwise collide.
    """
    labels: dict[str, str] = {}
    counts: dict[str, int] = {}
    for account in accounts:
        counts[_base_label(account)] = counts.get(_base_label(account), 0) + 1

    for account in accounts:
        base = _base_label(account)
        labels[account.account_id] = (
            f"{base}~{account.account_id[:4]}" if counts[base] > 1 else base
        )
    return labels


def _base_label(account: Account) -> str:
    """The name, shortened. With no name the id is used whole: half a UUID
    identifies nothing and cannot be passed back to any tool."""
    name = (account.name or "").strip()[:_LABEL_WIDTH].strip()
    return name or account.account_id


def render_accounts(fetch: AccountFetch, *, origin: str | None = None) -> str:
    """Render the account table, with anything missing stated before the data."""
    out: list[str] = []

    if fetch.failures:
        out.append(
            f"WARNING: {len(fetch.failures)} connection(s) could not be read. Accounts and "
            "balances below are incomplete, and any total covering them will be short."
        )
        out.extend(f"  - {line}" for line in fetch.failures)
        out.append("")

    if not fetch.accounts:
        out.append(NO_ACCOUNTS_HINT)
        return "\n".join(out)

    any_card = any(account.is_card for account in fetch.accounts)
    header = COLUMNS + (CARD_COLUMNS if any_card else ())
    out.append("\t".join(header))

    for account in fetch.accounts:
        row = [
            account.account_id,
            account.item_id,
            account.name or "-",
            account.kind or "-",
            account.subtype or "-",
            account.currency or "-",
            _money(account.balance),
        ]
        if any_card:
            credit = account.credit if account.is_card else {}
            row.extend(
                [
                    _money(credit.get("creditLimit")) if credit else "",
                    _money(credit.get("availableCreditLimit")) if credit else "",
                    _date(credit.get("balanceCloseDate")) if credit else "",
                    _date(credit.get("balanceDueDate")) if credit else "",
                ]
            )
        out.append("\t".join(row))

    notes = _balance_notes(fetch.accounts)
    if notes:
        out.append("")
        out.extend(notes)

    out.append("")
    suffix = f", {origin}" if origin else ""
    out.append(
        f"{len(fetch.accounts)} account(s) across "
        f"{_item_count(fetch.accounts)} connection(s){suffix}."
    )
    out.append(
        "A card's balance is what is owed, not money available. Its limit and dates come "
        "from the bank and can lag behind the current cycle."
    )
    return "\n".join(out)


def _balance_notes(accounts: Sequence[Account]) -> list[str]:
    """Flag balances that are absent or exactly zero, which look alike but are not."""
    notes: list[str] = []

    missing = [a for a in accounts if a.balance is None]
    if missing:
        notes.append(
            "No balance reported for: "
            + ", ".join(a.name or a.account_id for a in missing)
            + ". Treat these as unknown, not as zero."
        )

    zeroed = [a for a in accounts if a.balance == 0]
    if zeroed:
        notes.append(
            "Balance reads exactly 0.00 for: "
            + ", ".join(a.name or a.account_id for a in zeroed)
            + ". A MeuPluggy proxy sometimes passes transactions through without a balance, "
            "which arrives as 0.00 rather than as missing, so check these against the bank "
            "before calling the account empty."
        )
    return notes


def _item_count(accounts: Sequence[Account]) -> int:
    return len({account.item_id for account in accounts})


def _parse(item_id: str, payload: dict[str, Any]) -> Account:
    credit = payload.get("creditData")
    return Account(
        account_id=str(payload.get("id") or "").strip(),
        item_id=item_id,
        name=str(payload.get("name") or "").strip(),
        kind=str(payload.get("type") or "").strip().upper(),
        subtype=str(payload.get("subtype") or "").strip().upper(),
        currency=str(payload.get("currencyCode") or "").strip().upper(),
        balance=_number(payload.get("balance")),
        credit=credit if isinstance(credit, dict) else {},
    )


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _money(value: object) -> str:
    number = _number(value)
    return "-" if number is None else f"{number:.2f}"


def _date(value: object) -> str:
    if not isinstance(value, str) or not value:
        return "-"
    return value[:10]


def _api_error_text(exc: ApiError) -> str:
    if exc.status == 404:
        return "no such item for this application; check the id in config.yml"
    if exc.status == 403:
        return f"forbidden ({exc.code or 'no code'}); the item may belong to another application"
    return f"HTTP {exc.status} ({exc.code or 'no code'})"
