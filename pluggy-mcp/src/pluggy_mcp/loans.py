"""Loans and financing, as the bank states the debt.

Three things here are wrong in a way that looks right, and all three were
measured over 17 live contracts.

**`totalRemainingAmount` is not the payoff balance.** It is the sum of the
installments still scheduled, so it carries interest that has not accrued yet.
On a 24-installment contract it reproduced 24 x `nextInstallmentAmount` to the
cent (39,595.5844 against 39,595.584), while the bank's own
`contractOutstandingBalance` for the same contract was R$8,625 lower. Across
the whole portfolio the two differ by 27.8%. Worse, it is
null on an overdraft that owed R$718.69, so reading a missing value as no debt
hides the debt entirely. `outstanding` here is `contractOutstandingBalance`,
which was present and right on every contract that owed money.

**No field says whether a contract is closed.** `settlementDate` is null on 5
of 12 contracts that owe nothing, and 2 of those still list an installment as
due. What this tool filters on is `outstanding`, and it says so.

**Every rate is a fraction, and `taxPeriodicity` cannot be trusted.** A CET of
2.146577 is 214.66% a year, not 2.15%. And on 8 contracts a rate labelled
YEARLY sits 14x to 16x below the CET of the same contract; compounded monthly
it lands within 1.8 to 5.5 points of it, which fees and IOF cover. So the
stated periodicity is wrong on those rows, and `cet` is the figure to compare
on, being the regulated annual total cost.

A fourth one is milder but renders wrong if ignored:
`totalNumberOfInstallments` is the contract's term in the unit of
`typeNumberOfInstallments`, not a count of payments. It matched the span from
`contractDate` to `dueDate` on 15 of 17 contracts, and on the 9 whose unit is
MONTH while the periodicity is YEARLY, reading it as a payment count overstates
the schedule twelvefold. It is printed as `term` with its unit attached.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Iterable

from .client import ApiError, AuthError, PluggyClient, PluggyError

COLUMNS = (
    "contract_date", "due_date", "product", "type", "outstanding", "balance_date",
    "contracted", "scheduled_remaining", "cet", "interest", "paid", "term",
    "periodicity", "currency",
)
NEXT_COLUMN = "next_installment"
PAST_DUE_COLUMN = "past_due"
SETTLED_COLUMN = "settled_on"
ID_COLUMNS = ("loan_id", "contract_number")

# Amounts arrive with up to four decimal places, so a settled contract reads as
# 0.0029 rather than 0. Anything under half a cent is that noise, not money.
CENT = 0.005

# A product name is not an identifier: 8 of 17 live contracts share one.
PRODUCT_LIMIT = 30

NO_LOANS_HINT = (
    "No loan or financing contract is reported. Pluggy serves these per connection, so a "
    "bank whose credit products were not included when Open Finance access was granted "
    "returns none even though they exist in its app."
)

NO_OPEN_LOANS_HINT = (
    "No contract has an outstanding balance. Every contract reported owes 0; call again "
    "with include_settled=true to see them."
)


@dataclass(slots=True)
class Loan:
    """One contract, parsed once."""

    loan_id: str
    item_id: str
    contract_number: str
    product: str
    kind: str
    currency: str
    contracted: float | None
    outstanding: float | None
    scheduled_remaining: float | None
    next_installment: float | None
    cet: float | None
    rates: list[str] = field(default_factory=list)
    paid_installments: int | None = None
    term: int | None = None
    term_unit: str = ""
    past_due: int | None = None
    periodicity: str = ""
    contract_date: str = ""
    due_date: str = ""
    settled_on: str = ""
    balance_date: str = ""

    @property
    def owes(self) -> bool:
        """Unknown counts as owing: nothing proves a missing balance is zero."""
        return self.outstanding is None or abs(self.outstanding) >= CENT


@dataclass(slots=True)
class LoanFetch:
    """Contracts read, what could not be read, and Pluggy's own count."""

    loans: list[Loan] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    total: int = 0
    truncated: bool = False
    settled_hidden: int = 0


async def fetch_loans(
    api: PluggyClient,
    item_ids: Iterable[str],
    *,
    max_rows: int,
    include_settled: bool = False,
) -> LoanFetch:
    """Read every connection's contracts concurrently, largest debt first.

    /loans answers 400 without an itemId, so this fans out per item.
    """
    fetch = LoanFetch()
    items = list(item_ids)

    async def one(
        item_id: str,
    ) -> tuple[str, list[dict[str, Any]] | None, int, bool, str | None]:
        try:
            page = await api.collect_paged(
                "/loans", {"itemId": item_id}, max_records=max_rows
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
        fetch.loans.extend(_parse(item_id, raw) for raw in records or [])

    if not include_settled:
        fetch.settled_hidden = sum(1 for loan in fetch.loans if not loan.owes)
        fetch.loans = [loan for loan in fetch.loans if loan.owes]

    fetch.loans.sort(key=lambda loan: (loan.outstanding or 0.0, loan.contract_date), reverse=True)
    return fetch


def render_loans(fetch: LoanFetch, *, show_ids: bool = False) -> str:
    """Render the contracts, with what would mislead stated first."""
    out: list[str] = []

    if fetch.truncated:
        out.append(
            f"WARNING: TRUNCATED. {len(fetch.loans)} of {fetch.total} contracts are shown. "
            "Do not read any total here as the whole debt."
        )
    if fetch.failures:
        out.append(
            f"WARNING: {len(fetch.failures)} connection(s) could not be read, so their "
            "contracts are missing entirely and any debt total is short:"
        )
        out.extend(f"  - {line}" for line in fetch.failures)
    out.extend(_currency_lines(fetch.loans))
    if out:
        out.append("")

    if not fetch.loans:
        out.append(NO_OPEN_LOANS_HINT if fetch.settled_hidden else NO_LOANS_HINT)
        return "\n".join(out)

    show_next = any(loan.next_installment is not None for loan in fetch.loans)
    show_past_due = any((loan.past_due or 0) > 0 for loan in fetch.loans)
    show_settled = any(loan.settled_on for loan in fetch.loans)

    header = list(COLUMNS)
    if show_next:
        header.append(NEXT_COLUMN)
    if show_past_due:
        header.append(PAST_DUE_COLUMN)
    if show_settled:
        header.append(SETTLED_COLUMN)
    if show_ids:
        header.extend(ID_COLUMNS)
    out.append("\t".join(header))

    for loan in fetch.loans:
        cells = [
            loan.contract_date or "-",
            loan.due_date or "-",
            loan.product or "-",
            loan.kind or "-",
            _money(loan.outstanding),
            loan.balance_date or "-",
            _money(loan.contracted),
            _money(loan.scheduled_remaining),
            _percent(loan.cet),
            "; ".join(loan.rates) or "-",
            "-" if loan.paid_installments is None else str(loan.paid_installments),
            _term(loan),
            loan.periodicity or "-",
            loan.currency or "-",
        ]
        if show_next:
            cells.append(_money(loan.next_installment))
        if show_past_due:
            cells.append("-" if loan.past_due is None else str(loan.past_due))
        if show_settled:
            cells.append(loan.settled_on or "-")
        if show_ids:
            cells.extend([loan.loan_id, loan.contract_number or "-"])
        out.append("\t".join(cells))

    out.append("")
    out.extend(_footer(fetch, show_past_due=show_past_due, show_next=show_next))
    return "\n".join(out)


def _footer(fetch: LoanFetch, *, show_past_due: bool, show_next: bool) -> list[str]:
    loans = fetch.loans
    items = len({loan.item_id for loan in loans})
    lines = [f"{len(loans)} contract(s) across {items} connection(s)."]

    if fetch.settled_hidden:
        lines.append(
            f"{fetch.settled_hidden} contract(s) with an outstanding balance of 0 are not "
            "shown; call again with include_settled=true to see them. An outstanding of 0 is "
            "what the bank reports as owed, which is not the same as a settlement date: some "
            "contracts report 0 while still listing an installment as due."
        )

    lines.append(
        "outstanding is what is owed today, and it is the figure to use for debt. "
        "scheduled_remaining sums the installments still scheduled, so it carries interest "
        "that has not accrued yet and always exceeds outstanding; it is what will be paid if "
        "the contract runs to maturity, not what settling it today would cost. Never sum "
        "scheduled_remaining as a debt."
    )
    lines.append(
        "A missing scheduled_remaining does not mean nothing is owed: an overdraft can report "
        "no schedule and still carry a balance. Read outstanding, not this column."
    )
    lines.append(
        "contracted is the amount of the contract, not a debt. On a revolving limit such as "
        "CHEQUE_ESPECIAL it is the limit, not money borrowed, so summing this column across "
        "contracts adds a limit nobody owes to debts that are real."
    )
    lines.append(
        "cet and interest are annual percentages already converted from the fractions Pluggy "
        "returns. cet is the Custo Efetivo Total: the regulated annual total cost, including "
        "interest, fees and IOF, and it is the only figure comparable between contracts."
    )
    lines.append(
        "Where interest and cet disagree by more than a few points on the same row, the "
        "periodicity labelling the rate is wrong, not the cet: a rate marked YEARLY that sits "
        "far below its own cet reconciles with it only when read as monthly. Do not convert "
        "an interest figure using its stated periodicity, and compare contracts on cet."
    )
    lines.append(
        "A cet of 0.00% is a bank that did not report one, not a free loan. Read the interest "
        "column on that row instead."
    )

    lines.append(
        "balance_date is when the bank last valued the outstanding balance, not today. "
        "Connections refresh roughly every 24h and nothing here can trigger a sync."
    )
    stale = [loan for loan in loans if loan.owes and not loan.balance_date]
    if stale:
        lines.append(
            f"{len(stale)} contract(s) that owe money report no date at all for the balance, "
            "so how old that figure is cannot be told: "
            + ", ".join(loan.product for loan in stale)
            + "."
        )

    if show_past_due:
        lines.append(
            "past_due counts installments already overdue. These accrue late interest and a "
            "penalty, and are the rows worth reading first."
        )
    else:
        lines.append("No contract reports a past-due installment.")

    if show_next:
        lines.append(
            "next_installment is reported on only some contracts, so its absence says nothing "
            "about whether an installment is coming."
        )

    lines.append(
        "term is the length of the contract in the unit printed beside it, NOT a number of "
        "payments. Where that unit differs from periodicity the two readings diverge: a term "
        "of '69 MONTH' with periodicity YEARLY is a 69-month contract paid once a year, which "
        "is about 6 payments and not 69. It is the span from contract_date to due_date, so "
        "it equals a payment count only where the periodicity matches the unit."
    )
    lines.append(
        "paid counts the payments the bank reports as made. It is not term minus what is "
        "still due: banks report these independently and the three need not reconcile."
    )
    lines.append(
        "product does not identify a contract: one name repeats across many rows because each "
        "drawdown becomes its own contract. contract_date distinguishes them, and loan_id "
        "identifies them exactly; pass ids=true for that and the bank's contract number."
    )
    return lines


def _currency_lines(loans: list[Loan]) -> list[str]:
    counts: dict[str, int] = {}
    for loan in loans:
        counts[loan.currency or "-"] = counts.get(loan.currency or "-", 0) + 1
    if len(counts) < 2:
        return []
    listed = ", ".join(f"{code} ({n} contract(s))" for code, n in sorted(counts.items()))
    return [
        f"WARNING: MIXED CURRENCIES. These contracts are in {len(counts)} currencies: "
        f"{listed}. Adding the amount columns across them is meaningless; group by currency "
        "and report each separately. No exchange rate is available here."
    ]


def _parse(item_id: str, raw: dict[str, Any]) -> Loan:
    installments = raw.get("installments") if isinstance(raw.get("installments"), dict) else {}
    payments = raw.get("payments") if isinstance(raw.get("payments"), dict) else {}
    return Loan(
        loan_id=str(raw.get("id") or "").strip(),
        item_id=item_id,
        contract_number=str(raw.get("contractNumber") or "").strip(),
        product=_text(raw.get("productName")),
        kind=str(raw.get("type") or "").strip(),
        currency=str(raw.get("currencyCode") or "").strip().upper(),
        contracted=_number(raw.get("contractAmount")),
        outstanding=_number(payments.get("contractOutstandingBalance")),
        scheduled_remaining=_number(raw.get("totalRemainingAmount")),
        next_installment=_number(raw.get("nextInstallmentAmount")),
        cet=_number(raw.get("CET")),
        rates=_rates(raw.get("interestRates")),
        paid_installments=_count(installments.get("paidInstallments")),
        term=_count(installments.get("totalNumberOfInstallments")),
        term_unit=str(installments.get("typeNumberOfInstallments") or "").strip(),
        past_due=_count(installments.get("pastDueInstallments")),
        periodicity=str(raw.get("installmentPeriodicity") or "").strip(),
        contract_date=_day(raw.get("contractDate")),
        due_date=_day(raw.get("dueDate")),
        settled_on=_day(raw.get("settlementDate")),
        balance_date=_day(payments.get("contractOutstandingBalanceUpdatedAt")),
    )


def _rates(value: object) -> list[str]:
    """"151.82%/YEARLY nominal", never the bare 1.51817 Pluggy returns."""
    if not isinstance(value, list):
        return []
    rendered: list[str] = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        rate = _number(entry.get("preFixedRate"))
        if rate is None:
            continue
        period = str(entry.get("taxPeriodicity") or "").strip()
        kind = str(entry.get("taxType") or "").strip().lower()
        label = _percent(rate)
        if period:
            label += f"/{period}"
        rendered.append(f"{label} {kind}".strip())
    return rendered


def _term(loan: Loan) -> str:
    """"69 MONTH": the unit is never dropped, because it is not always months."""
    if not loan.term:
        return loan.term_unit or "-"
    return f"{loan.term} {loan.term_unit}".strip()


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _count(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _money(value: float | None) -> str:
    if value is None:
        return "-"
    # Collapses the four-decimal noise, and keeps a settled contract off "-0.00".
    return "0.00" if abs(value) < CENT else f"{value:.2f}"


def _percent(value: float | None) -> str:
    return "-" if value is None else f"{value * 100:.2f}%"


def _day(value: object) -> str:
    return value[:10] if isinstance(value, str) and value else ""


def _text(value: object, limit: int = PRODUCT_LIMIT) -> str:
    if not isinstance(value, str) or not value:
        return ""
    cleaned = " ".join(value.split())
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1] + "…"
