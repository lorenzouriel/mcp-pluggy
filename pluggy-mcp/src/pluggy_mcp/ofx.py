"""OFX statement files, parsed without Pluggy.

The renderer here is `render_ofx`, not `render_statement`: transactions.py
already exports that name, and server.py imports both, so the collision would
shadow one of them silently.

This is the one tool here that touches no API. It also means the server reads a
file off disk, which is a capability nothing else in it has, so §19 sets out
what it may read: a `.ofx` or `.qfx` file, inside one configured directory,
under a size cap, and nothing is ever echoed except parsed transaction fields.

OFX 1.x is SGML, not XML: leaf tags are usually left unclosed, so a real file
is not well-formed and an XML parser rejects it outright. 2.x is real XML. The
parser below handles both by treating a close tag as optional and ignoring the
difference.

Three things in Brazilian exports break a naive reader, and all three are
handled here. The file's own header declares `ENCODING:USASCII` with
`CHARSET:1252`, which together mean cp1252 and not ASCII, so accented memos
arrive as mojibake or raise. `TRNAMT` is written with a comma decimal
separator by some exporters, against the spec. And `DTPOSTED` carries anything
from `YYYYMMDD` to `YYYYMMDDHHMMSS.XXX[-3:BRT]`.

**Not verified against a real bank export.** Every other module in this package
was measured against live data before it shipped; this one could not be, because
no `.ofx` file exists in this project. The fixtures it is tested against were
written from the OFX 1.0.2 spec and the quirks above, not captured from a bank.
The sign convention is the part most likely to be wrong, which is why `flow` and
`type` are both printed and disagreements between them are called out rather
than resolved.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .transactions import IN, OUT

COLUMNS = ("date", "account", "flow", "amount", "currency", "type", "description")
CHECK_COLUMN = "check_no"
ID_COLUMN = "fitid"

SUFFIXES = (".ofx", ".qfx")

BOM = b"\xef\xbb\xbf"

# A statement is text. 32 MiB is far past any real one and keeps a mistaken
# path from being read into memory.
MAX_BYTES = 32 * 1024 * 1024

DESCRIPTION_LIMIT = 60

# Tried in order. cp1252 is last because it decodes every byte sequence, so it
# would silently mojibake a UTF-8 file if tried first. A BOM is stripped before
# this, rather than using utf-8-sig, which also succeeds on BOM-less files and
# would then have the footer report an encoding the file does not use.
ENCODINGS = ("utf-8", "cp1252")

# TRNTYPE values that mean money left the account, per OFX 1.0.2 section 11.4.3.
# Checked against the sign rather than trusted: see _flow.
DEBIT_TYPES = frozenset({
    "DEBIT", "CHECK", "PAYMENT", "CASH", "DIRECTDEBIT", "REPEATPMT", "FEE",
    "SRVCHG", "ATM", "POS", "XFER", "OTHER",
})
CREDIT_TYPES = frozenset({"CREDIT", "DEP", "DIRECTDEP", "INT", "DIV"})

_TAG = re.compile(r"<(/?)([A-Za-z0-9._]+)>([^<]*)", re.DOTALL)
_HEADER = re.compile(r"^\s*([A-Z]+)\s*:\s*(.*?)\s*$")

# An account aggregate names the account; the statement around it says whether
# it is a card. CCSTMTRS/CCACCTFROM is the credit-card spelling of STMTRS.
_ACCOUNT_TAGS = ("BANKACCTFROM", "CCACCTFROM")
_CARD_TAGS = ("CCSTMTRS", "CCACCTFROM")


class OfxError(Exception):
    """The file cannot be read as an OFX statement."""


@dataclass(slots=True)
class OfxTransaction:
    """One STMTTRN, projected to the same shape list_transactions uses."""

    date: str
    account: str
    flow: str
    amount: float | None
    currency: str
    kind: str
    description: str
    check_no: str = ""
    fitid: str = ""
    # True when TRNTYPE and the sign of TRNAMT disagree about the direction.
    contested: bool = False


@dataclass(slots=True)
class OfxStatement:
    """Everything one file reported."""

    path: str
    transactions: list[OfxTransaction] = field(default_factory=list)
    accounts: list[str] = field(default_factory=list)
    currencies: list[str] = field(default_factory=list)
    encoding: str = ""
    version: str = ""
    start: str = ""
    end: str = ""
    skipped: int = 0
    truncated: bool = False
    # Every STMTTRN carrying an amount, whether the ceiling kept it or not.
    total: int = 0


def statement_files(directory: Path) -> list[Path]:
    """The readable statements in `directory`, newest first. Never recursive."""
    if not directory.is_dir():
        return []
    found = [
        entry
        for entry in directory.iterdir()
        if entry.is_file() and entry.suffix.lower() in SUFFIXES
    ]
    return sorted(found, key=lambda p: (-p.stat().st_mtime, p.name))


def resolve_within(directory: Path, name: str) -> Path:
    """Resolve `name` inside `directory`, refusing anything that leaves it.

    Both sides are resolved before comparison, so `../`, an absolute path and a
    symlink pointing outside are all refused rather than followed.
    """
    if not name or not name.strip():
        raise OfxError("give the name of a statement file, as listed with no path argument")

    root = directory.resolve()
    candidate = (root / name).resolve()

    if candidate == root or root not in candidate.parents:
        raise OfxError(
            f"{name!r} is outside the statements directory. Only files inside it can be "
            "read, and a path that climbs out of it is refused."
        )
    if candidate.suffix.lower() not in SUFFIXES:
        raise OfxError(
            f"{name!r} is not an OFX statement. This tool reads "
            f"{' or '.join(SUFFIXES)} files and nothing else."
        )
    if not candidate.is_file():
        raise OfxError(f"{name!r} is not a file in the statements directory.")
    size = candidate.stat().st_size
    if size > MAX_BYTES:
        raise OfxError(
            f"{name!r} is {size / 1024 / 1024:.0f} MiB, past the "
            f"{MAX_BYTES // 1024 // 1024} MiB cap for a statement file."
        )
    return candidate


def read_statement(path: Path, *, max_rows: int) -> OfxStatement:
    """Parse one file. Raises OfxError when it is not an OFX statement."""
    raw = path.read_bytes()
    if not raw.strip():
        raise OfxError(f"{path.name!r} is empty.")

    text, encoding = _decode(raw, path.name)
    header, body = _split_header(text)
    if "<OFX" not in body.upper():
        raise OfxError(
            f"{path.name!r} has no <OFX> element, so it is not an OFX statement whatever "
            "its name says."
        )

    statement = OfxStatement(
        path=path.name,
        encoding=encoding,
        version=header.get("VERSION", ""),
    )
    _walk(body, statement, max_rows=max_rows)
    statement.transactions.sort(key=lambda t: (t.date, t.account), reverse=True)
    return statement


def _decode(raw: bytes, name: str) -> tuple[str, str]:
    """Decode by trying each encoding, reporting which one worked.

    A file declaring ENCODING:USASCII with CHARSET:1252 is cp1252, so the
    declaration is not trusted; what decodes is.
    """
    body = raw.removeprefix(BOM)
    for encoding in ENCODINGS:
        try:
            return body.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise OfxError(f"{name!r} is not text in any of {', '.join(ENCODINGS)}.")


def _split_header(text: str) -> tuple[dict[str, str], str]:
    """The KEY:VALUE preamble, and everything from the first tag on.

    2.x files open with XML processing instructions instead and carry no
    KEY:VALUE lines; those simply yield an empty header.
    """
    start = text.find("<OFX")
    if start < 0:
        start = text.find("<")
    preamble = text[:start] if start > 0 else ""
    header: dict[str, str] = {}
    for line in preamble.splitlines():
        if line.lstrip().startswith("<?"):
            continue
        match = _HEADER.match(line)
        if match:
            header[match.group(1)] = match.group(2)
    return header, text[start:] if start >= 0 else text


def _walk(body: str, statement: OfxStatement, *, max_rows: int) -> None:
    """One pass over the tags, collecting transactions as they close.

    A leaf tag's value is the text after it; an aggregate's value is empty. That
    is the whole of OFX 1.x's grammar that matters here, and it is why an
    unclosed leaf costs nothing: the next tag ends it.
    """
    account = ""
    currency = ""
    in_card = False
    in_account = False
    current: dict[str, str] | None = None

    for match in _TAG.finditer(body):
        closing, tag, value = match.group(1), match.group(2).upper(), match.group(3).strip()

        if closing:
            if tag == "STMTTRN" and current is not None:
                transaction = _transaction(current, account, currency, in_card)
                if transaction is None:
                    statement.skipped += 1
                else:
                    statement.total += 1
                    if len(statement.transactions) < max_rows:
                        statement.transactions.append(transaction)
                    else:
                        statement.truncated = True
                current = None
            elif tag in _ACCOUNT_TAGS:
                in_account = False
            elif tag in _CARD_TAGS:
                in_card = False
            continue

        if tag == "STMTTRN":
            current = {}
            continue
        if tag in _ACCOUNT_TAGS:
            in_account = True
            in_card = in_card or tag in _CARD_TAGS
            continue
        if tag in _CARD_TAGS:
            in_card = True
            continue

        if current is not None:
            current[tag] = value
            continue

        if tag == "CURDEF" and value:
            currency = value.upper()
            if currency not in statement.currencies:
                statement.currencies.append(currency)
        elif tag == "ACCTID" and in_account and value:
            account = _account_label(value, in_card)
            if account not in statement.accounts:
                statement.accounts.append(account)
        elif tag == "DTSTART" and value and not statement.start:
            statement.start = _day(value)
        elif tag == "DTEND" and value:
            statement.end = _day(value)


def _transaction(
    fields: dict[str, str], account: str, currency: str, in_card: bool
) -> OfxTransaction | None:
    """Project one STMTTRN, or None when it carries no amount to report."""
    amount = _amount(fields.get("TRNAMT"))
    if amount is None:
        return None

    kind = (fields.get("TRNTYPE") or "").strip().upper()
    flow, contested = _flow(amount, kind)
    # NAME is the counterparty, MEMO the free text. Both appear; neither always.
    description = " ".join(
        part for part in (fields.get("NAME"), fields.get("MEMO")) if part
    )

    return OfxTransaction(
        date=_day(fields.get("DTPOSTED") or fields.get("DTUSER") or ""),
        account=account or ("card" if in_card else "account"),
        flow=flow,
        amount=abs(amount),
        currency=(fields.get("CURRENCY") or currency or "").strip().upper(),
        kind=kind or "-",
        description=_text(description),
        check_no=(fields.get("CHECKNUM") or "").strip(),
        fitid=(fields.get("FITID") or "").strip(),
        contested=contested,
    )


def _flow(amount: float, kind: str) -> tuple[str, bool]:
    """Direction from the sign, with TRNTYPE as the disagreement check.

    The sign decides, because it is the field OFX defines unambiguously: a
    negative TRNAMT is money leaving the account. TRNTYPE is a label, and an
    exporter that writes DEBIT with a positive amount is using a convention this
    build has not measured, so the row is flagged instead of being quietly
    reinterpreted.
    """
    flow = OUT if amount < 0 else IN
    if kind in DEBIT_TYPES and flow != OUT:
        return flow, True
    if kind in CREDIT_TYPES and flow != IN:
        return flow, True
    return flow, False


def _account_label(acctid: str, in_card: bool) -> str:
    """The last 4 digits, because an ACCTID is an account number."""
    digits = re.sub(r"\D", "", acctid)
    tail = digits[-4:] if len(digits) > 4 else digits or acctid
    return f"{'card' if in_card else 'acct'} ...{tail}"


def _amount(value: str | None) -> float | None:
    """Parse TRNAMT, accepting the comma decimal some exporters write."""
    if not value:
        return None
    cleaned = value.strip().replace(" ", "")
    if not cleaned:
        return None
    # "1.234,56": the comma is the decimal separator and dots group thousands.
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    else:
        cleaned = cleaned.replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _day(value: str) -> str:
    """YYYYMMDD out of anything from YYYYMMDD to YYYYMMDDHHMMSS.XXX[-3:BRT].

    The timezone is dropped rather than applied: a statement's own dates are
    what reconcile against the bank's, and shifting them by an offset moves
    transactions across day boundaries that the bank did not move.
    """
    digits = re.match(r"\s*(\d{8})", value or "")
    if not digits:
        return ""
    stamp = digits.group(1)
    return f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}"


def _text(value: str, limit: int = DESCRIPTION_LIMIT) -> str:
    cleaned = " ".join(value.split())
    if not cleaned:
        return "-"
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1] + "…"


def render_files(directory: Path, files: list[Path]) -> str:
    """What is available to read, when no file was named."""
    if not files:
        return (
            f"No OFX statement in {directory}. Export one from your bank as OFX or QFX, put "
            f"it there, and call this again with its name. Only {' and '.join(SUFFIXES)} "
            "files inside that directory can be read, and nothing else on this machine can."
        )

    lines = [f"{len(files)} statement(s) in {directory}. Pass one by name.", ""]
    lines.append("file\tsize_kb\tmodified")
    for entry in files:
        stat = entry.stat()
        lines.append(
            "\t".join(
                (
                    entry.name,
                    f"{stat.st_size / 1024:.0f}",
                    _stamp(stat.st_mtime),
                )
            )
        )
    return "\n".join(lines)


def render_ofx(statement: OfxStatement, *, show_ids: bool = False) -> str:
    """Render the statement, with what would mislead stated first."""
    out: list[str] = []

    if statement.truncated:
        out.append(
            f"WARNING: TRUNCATED. {len(statement.transactions)} of {statement.total} "
            "transactions are shown, the most recent first. Do not sum this as the file's "
            "whole statement."
        )
    contested = [t for t in statement.transactions if t.contested]
    if contested:
        out.append(
            f"WARNING: {len(contested)} transaction(s) have a TRNTYPE that disagrees with the "
            "sign of their amount, so this exporter's sign convention is not the one OFX "
            "defines. The flow column follows the sign. Check these against the bank before "
            "summing anything: the direction of every row in the file may be inverted."
        )
    if len(statement.currencies) > 1:
        out.append(
            f"WARNING: MIXED CURRENCIES. This file declares {len(statement.currencies)}: "
            f"{', '.join(statement.currencies)}. Adding the amount column across them is "
            "meaningless; group by currency. No exchange rate is available here."
        )
    if out:
        out.append("")

    if not statement.transactions:
        empty = (
            f"{statement.path} parsed, and reported no transactions. It may be a statement "
            "for a period with no activity, or carry only balances."
        )
        if statement.skipped:
            empty += f" {statement.skipped} record(s) were skipped for having no amount."
        out.append(empty)
        return "\n".join(out)

    show_checks = any(t.check_no for t in statement.transactions)
    header = list(COLUMNS)
    if show_checks:
        header.append(CHECK_COLUMN)
    if show_ids:
        header.append(ID_COLUMN)
    out.append("\t".join(header))

    for transaction in statement.transactions:
        cells = [
            transaction.date or "-",
            transaction.account,
            transaction.flow,
            _money(transaction.amount),
            transaction.currency or "-",
            transaction.kind,
            transaction.description,
        ]
        if show_checks:
            cells.append(transaction.check_no or "-")
        if show_ids:
            cells.append(transaction.fitid or "-")
        out.append("\t".join(cells))

    out.append("")
    out.extend(_footer(statement, show_checks))
    return "\n".join(out)


def _footer(statement: OfxStatement, show_checks: bool) -> list[str]:
    lines = [
        f"{len(statement.transactions)} transaction(s) from {statement.path}, "
        f"across {len(statement.accounts) or 1} account(s)."
    ]
    if statement.start or statement.end:
        lines.append(
            f"The file declares its period as {statement.start or '?'} to "
            f"{statement.end or '?'}. Rows outside that are the exporter's doing, not a "
            "filter applied here: this tool reads the whole file."
        )
    lines.append(
        "amount is a magnitude and flow is out or in, as in list_transactions, so spending "
        "is the sum of amount where flow = out whatever the account. The sign OFX wrote is "
        "not passed through."
    )
    lines.append(
        "flow is derived from the sign of TRNAMT, which is the field OFX defines: negative "
        "is money leaving. type is the file's own TRNTYPE label, kept so the two can be "
        "compared. Where they disagree the row is counted in a warning above."
    )
    if statement.skipped:
        lines.append(
            f"{statement.skipped} record(s) in the file carried no readable amount and are "
            "not in this table, so it is not the file's full record count."
        )
    lines.append(
        "Dates are the file's own, with any timezone offset dropped rather than applied: "
        "shifting them would move transactions across day boundaries the bank did not move."
    )
    if show_checks:
        lines.append("check_no is CHECKNUM, present only on rows that carry one.")
    lines.append(
        "This file is a snapshot of whenever it was exported. Nothing here refreshes it, and "
        "it will not agree with list_transactions unless both cover the same period. Where "
        "they overlap, the same transaction appears in both and must not be counted twice."
    )
    lines.append(
        f"Decoded as {statement.encoding}"
        + (f", OFX version {statement.version}" if statement.version else "")
        + ". A header declaring USASCII with CHARSET 1252 means cp1252, so the declaration "
        "is ignored in favour of what decodes."
    )
    return lines


def _money(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"


def _stamp(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%d")
