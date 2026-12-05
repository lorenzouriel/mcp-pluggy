"""Search over transactions, filtered in this process.

Pluggy has no searchable transaction endpoint. `/v2/transactions` rejects every
filter tried against it — search, q, description, category, categoryId, type,
amountFrom, amountTo, amountGte, min, max — each with
`400 INVALID_PARAMETERS "Query parameter 'x' is not accepted by this endpoint"`,
and v1 `/transactions` answers `410 ENDPOINT_DEPRECATED`. So every criterion
here is applied after the rows arrive, which makes the read, not the filter, the
thing that can silently return too little: a scan cut short reports no matches
for rows it never looked at. The row ceiling therefore applies to matches, and
the scan's own completeness is reported separately.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Sequence

from .accounts import Account
from .client import PluggyClient
from .transactions import (
    IN,
    OUT,
    Row,
    Window,
    column_notes,
    fold,
    per_account_bound,
    read_rows,
    render_table,
    currency_lines,
    sparse_present,
)

# Search answers "when did I pay X", which is usually further back than a
# statement's 90 days.
SEARCH_WINDOW_DAYS = 365

FLOWS = (OUT, IN)


class CriteriaError(ValueError):
    """The requested filter cannot be applied as asked."""


@dataclass(frozen=True, slots=True)
class Criteria:
    """What to keep. Every field is optional, but at least one must be given."""

    text: str = ""
    category: str = ""
    min_amount: float | None = None
    max_amount: float | None = None
    flow: str = ""

    @property
    def terms(self) -> tuple[str, ...]:
        return tuple(fold(self.text).split())

    @property
    def stated(self) -> list[str]:
        """The criteria as applied, to echo back with the results."""
        out = []
        if self.text:
            out.append(f"text={' + '.join(self.terms)}")
        if self.category:
            out.append(f"category~{fold(self.category)}")
        if self.min_amount is not None:
            out.append(f"amount>={self.min_amount:.2f}")
        if self.max_amount is not None:
            out.append(f"amount<={self.max_amount:.2f}")
        if self.flow:
            out.append(f"flow={self.flow}")
        return out


def build_criteria(
    text: str | None = None,
    category: str | None = None,
    min_amount: float | None = None,
    max_amount: float | None = None,
    flow: str | None = None,
) -> Criteria:
    """Validate the filter before a single row is read."""
    criteria = Criteria(
        text=(text or "").strip(),
        category=(category or "").strip(),
        min_amount=min_amount,
        max_amount=max_amount,
        flow=(flow or "").strip().lower(),
    )

    if criteria.flow and criteria.flow not in FLOWS:
        raise CriteriaError(
            f"flow must be {OUT!r} (money leaving) or {IN!r} (money arriving), got {flow!r}"
        )

    for label, value in (("min_amount", min_amount), ("max_amount", max_amount)):
        if value is not None and value < 0:
            raise CriteriaError(
                f"{label} must not be negative, got {value}. Amounts here are magnitudes and "
                f"direction lives in flow, so pass flow={OUT!r} rather than a negative amount."
            )
    if min_amount is not None and max_amount is not None and min_amount > max_amount:
        raise CriteriaError(f"min_amount ({min_amount}) is above max_amount ({max_amount})")

    if not criteria.stated:
        raise CriteriaError(
            "give at least one of text, category, min_amount, max_amount or flow; "
            "with no criterion this is list_transactions, which has a better default window"
        )
    return criteria


def matches(row: Row, criteria: Criteria) -> bool:
    """Whether one row satisfies every criterion given.

    Text matches when every term appears somewhere in the description, not as
    one contiguous string: Pluggy's descriptions are structured, so "pix
    eletropaulo" occurs as a substring in 0 of a year's rows and as terms in 3.
    """
    if criteria.terms and not all(term in row.search_key for term in criteria.terms):
        return False
    if criteria.category and fold(criteria.category) not in fold(row.category):
        return False
    if criteria.min_amount is not None and row.amount < criteria.min_amount:
        return False
    if criteria.max_amount is not None and row.amount > criteria.max_amount:
        return False
    if criteria.flow and row.flow != criteria.flow:
        return False
    return True


@dataclass(slots=True)
class SearchResult:
    """Matches shown, plus everything that makes them possibly not all of them."""

    rows: list[Row] = field(default_factory=list)
    window: Window | None = None
    criteria: Criteria | None = None
    scanned: int = 0
    matched: int = 0
    ceiling: int = 0
    capped_accounts: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)

    @property
    def over_ceiling(self) -> bool:
        return self.matched > len(self.rows)

    @property
    def scan_incomplete(self) -> bool:
        return bool(self.capped_accounts) or bool(self.failures)


async def search(
    api: PluggyClient,
    accounts: Sequence[Account],
    window: Window,
    *,
    labels: dict[str, str],
    criteria: Criteria,
    max_rows: int,
) -> SearchResult:
    """Read the window, then filter. The ceiling applies to matches, not the scan."""
    read = await read_rows(
        api, accounts, window, labels=labels, bound=per_account_bound(max_rows)
    )

    hits = [row for row in read.rows if matches(row, criteria)]
    hits.sort(key=lambda row: row.date, reverse=True)

    return SearchResult(
        rows=hits[:max_rows],
        window=window,
        criteria=criteria,
        scanned=len(read.rows),
        matched=len(hits),
        ceiling=max_rows,
        capped_accounts=read.capped,
        failures=read.failures,
    )


def render_search(
    result: SearchResult,
    *,
    accounts: Sequence[Account] = (),
    labels: dict[str, str] | None = None,
    degraded: Sequence[str] = (),
    show_ids: bool = False,
    today: date | None = None,
) -> str:
    """Render the matches, with the reach of the search stated before them."""
    out: list[str] = []

    if result.over_ceiling:
        out.append(
            f"WARNING: TRUNCATED. {len(result.rows)} of {result.matched} matches are shown, "
            f"newest first; the row ceiling is {result.ceiling}. Summing these gives a total "
            "for part of the matches only. Narrow the window or the criteria."
        )
    if result.capped_accounts:
        out.append(
            "WARNING: INCOMPLETE SCAN. These accounts hold more rows than this server reads in "
            "one call, so rows in this window were never examined and matches may be missing "
            "that are not counted anywhere above: "
            + ", ".join(result.capped_accounts)
            + ". Split the window for them before concluding anything is absent."
        )
    if result.failures:
        out.append(
            f"WARNING: {len(result.failures)} account(s) could not be read, so they were not "
            "searched at all:"
        )
        out.extend(f"  - {line}" for line in result.failures)
    if degraded:
        out.append(
            "WARNING: a connection is not delivering data, so this window may be missing "
            "transactions that exist at the bank."
        )
        out.extend(f"  - {line}" for line in degraded)
    out.extend(currency_lines(result.rows))
    if out:
        out.append("")

    out.extend(_reach(result))
    out.append("")

    if not result.rows:
        out.append(_nothing_found(result))
        return "\n".join(out)

    out.extend(render_table(result.rows, show_ids=show_ids))
    out.append("")
    out.extend(_footer(result, accounts, labels or {}, today=today))
    return "\n".join(out)


def _reach(result: SearchResult) -> list[str]:
    """What was searched, which is what makes a count of matches readable."""
    window = result.window
    criteria = result.criteria
    span = f"{window.start} to {window.end} ({window.days} days)" if window else "an unknown window"
    filters = ", ".join(criteria.stated) if criteria else "nothing"

    lines = [f"searched: {filters}"]
    lines.append(
        f"scanned {result.scanned} row(s) over {span}"
        + (
            ", and the scan was cut short (see the warnings above)"
            if result.scan_incomplete
            else ", which is every row in the window"
        )
    )
    lines.append(f"matched {result.matched} row(s), {len(result.rows)} shown")
    return lines


def _nothing_found(result: SearchResult) -> str:
    if result.scan_incomplete:
        return (
            "No matches among the rows that were read. Because the scan above was cut short, "
            "read this as 'none found in what was searched', not as 'none exist'."
        )
    return (
        "No matches. Every row in the window was examined, so nothing here matched these "
        "criteria. A different spelling, a wider window or fewer criteria may: accents and "
        "case are already ignored, but the match is on whole terms appearing in the "
        "description."
    )


def _footer(
    result: SearchResult,
    accounts: Sequence[Account],
    labels: dict[str, str],
    *,
    today: date | None,
) -> list[str]:
    lines: list[str] = []

    if accounts and labels:
        lines.append("accounts in this table:")
        seen = {row.account for row in result.rows}
        for account in accounts:
            label = labels.get(account.account_id, account.account_id)
            if label in seen:
                lines.append(f"  {label}\t{account.kind}/{account.subtype}\t{account.account_id}")
        lines.append("")

    lines.append(
        f"{len(result.rows)} row(s) shown across "
        f"{len({row.account for row in result.rows})} account(s)."
    )
    lines.extend(column_notes(sparse_present(result.rows)))
    lines.append(
        "These rows are the matches, not a period. A sum over them is a total for this "
        "search, and reporting it as a total for the window would be wrong."
    )
    if result.criteria and result.criteria.text:
        lines.append(
            "Text matched against the full description, with case and accents ignored and "
            "every term required. The description column is truncated for width, so a match "
            "can sit in the part not shown."
        )

    window = result.window
    end_of_today = today or date.today()
    if window and window.end >= end_of_today:
        lines.append(
            "The window runs to today, but connections refresh roughly every 24h and nothing "
            "here can trigger a sync, so the last day or two is probably incomplete."
        )
    return lines
