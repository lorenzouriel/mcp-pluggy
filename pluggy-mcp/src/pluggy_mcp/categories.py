"""Pluggy's category tree, which is the vocabulary a category filter must use.

Two findings decide what this prints, both measured over the 130 live categories
and 2,174 transactions.

**A parent never matches its children.** A transaction carries exactly one
category string, and filtering on a parent's name returns only the rows filed at
the parent itself. Measured: filtering on `Food and drinks` returns 2 rows where
its subtree holds 77, `Transportation` returns 7 against 247, and `Taxes`
returns **nothing at all** while 73 transactions sit under it. So a category
total needs every descendant name, and the table has to make the descendants
findable.

**Transactions carry the English description, never the Portuguese one.** Not
one of the 130 English names has an accent and 71 of the Portuguese ones do, so
a filter typed in Portuguese matches nothing. The Portuguese column is here to
read, not to filter with.

`parentId` is also wrong on 3 rows: `02030001` "Real estate financing" points at
`02000000` "Loans and financing" when its own id places it under `02030000`
"Financing". The id encodes the hierarchy in 2-digit groups and agrees with
`parentDescription` on all 104 rows that have one, against `parentId`'s 101, so
the parent is resolved from the id and `parentId` is the fallback.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .client import PluggyClient

COLUMNS = ("category_id", "level", "category", "parent", "portuguese")

# Pluggy serves 130 of these and they are a fixed vocabulary, so the whole tree
# is returned in one call and there is nothing to page through.
GROUPS = 4
GROUP_WIDTH = 2
STANDARD_ID_LENGTH = GROUPS * GROUP_WIDTH

NO_CATEGORIES_HINT = (
    "Pluggy returned no categories. The category column of list_transactions still carries "
    "whatever string Pluggy filed each transaction under, so a filter can be built from the "
    "values seen there instead."
)


@dataclass(slots=True)
class Category:
    """One category, with its parent resolved rather than taken on trust."""

    category_id: str
    name: str
    portuguese: str
    parent_id: str = ""
    parent: str = ""
    level: int = 0
    children: list[str] = field(default_factory=list)


@dataclass(slots=True)
class CategoryTree:
    """The whole vocabulary, in an order where a child always follows its parent."""

    categories: list[Category] = field(default_factory=list)
    total: int = 0
    corrected: list[str] = field(default_factory=list)


async def fetch_categories(api: PluggyClient, *, max_rows: int) -> CategoryTree:
    """Read the category tree. It needs no itemId and belongs to no connection."""
    page = await api.collect_paged("/categories", {}, max_records=max_rows)
    return build_tree(page.records, total=page.total)


def build_tree(records: list[dict[str, Any]], *, total: int = 0) -> CategoryTree:
    """Resolve each parent from the id, and order the rows parent-first."""
    tree = CategoryTree(total=total or len(records))
    parsed = {}
    for raw in records:
        category = _parse(raw)
        if category.category_id:
            parsed[category.category_id] = category

    for category in parsed.values():
        derived = _parent_from_id(category.category_id)
        if derived is not None and derived in parsed:
            if category.parent_id and category.parent_id != derived:
                tree.corrected.append(category.category_id)
            category.parent_id = derived
        elif category.parent_id not in parsed:
            category.parent_id = ""

    for category in parsed.values():
        parent = parsed.get(category.parent_id)
        category.parent = parent.name if parent else ""
        category.level = _depth(category, parsed)
        if parent:
            parent.children.append(category.category_id)

    tree.categories = _in_tree_order(parsed)
    return tree


def render_categories(tree: CategoryTree) -> str:
    """Render the tree, with the trap that wastes it stated first."""
    out: list[str] = []
    if not tree.categories:
        return NO_CATEGORIES_HINT

    out.append("\t".join(COLUMNS))
    for category in tree.categories:
        out.append(
            "\t".join(
                [
                    category.category_id,
                    str(category.level),
                    category.name,
                    category.parent or "-",
                    category.portuguese or "-",
                ]
            )
        )

    out.append("")
    out.extend(_footer(tree))
    return "\n".join(out)


def _footer(tree: CategoryTree) -> list[str]:
    roots = sum(1 for c in tree.categories if c.level == 0)
    parents = sum(1 for c in tree.categories if c.children)
    lines = [
        f"{len(tree.categories)} categories: {roots} at the top level, "
        f"{parents} of them with children, nested {max(c.level for c in tree.categories) + 1} "
        "deep."
    ]
    lines.append(
        "A PARENT DOES NOT MATCH ITS CHILDREN. A transaction carries one category string, so "
        "filtering on a parent returns only the rows filed at the parent itself, not its "
        "subtree. A parent with no rows of its own returns nothing at all while its children "
        "hold hundreds. To total a category, pass every descendant name listed under it here, "
        "and add the results."
    )
    lines.append(
        "Pass the category column exactly as printed. Transactions carry the English name; "
        "the portuguese column is a translation for reading and matches nothing."
    )
    lines.append(
        "category_id is an opaque string, not a number: the ids carry leading zeros and a few "
        "are 9 characters where the rest are 8. Parsing one as an integer destroys it."
    )
    if tree.corrected:
        lines.append(
            f"{len(tree.corrected)} row(s) arrived with a parentId that skips a level, naming "
            "the grandparent: " + ", ".join(tree.corrected) + ". The parent shown here is "
            "resolved from the id instead, which agrees with Pluggy's own parentDescription."
        )
    lines.append(
        "This is Pluggy's whole vocabulary, not what any account contains: many of these "
        "never appear in a given statement, and a transaction can carry no category at all, "
        "which no filter will match. 'Other' is the catch-all and is not a parent of anything."
    )
    return lines


def _in_tree_order(parsed: dict[str, Category]) -> list[Category]:
    """Depth-first from each root, so a child is never printed above its parent."""
    ordered: list[Category] = []

    def walk(category: Category) -> None:
        ordered.append(category)
        for child_id in sorted(category.children):
            walk(parsed[child_id])

    for root in sorted(
        (c for c in parsed.values() if not c.parent_id), key=lambda c: c.category_id
    ):
        walk(root)

    # A cycle would leave rows unvisited; they are appended rather than dropped.
    seen = {c.category_id for c in ordered}
    ordered.extend(
        c for c in sorted(parsed.values(), key=lambda c: c.category_id)
        if c.category_id not in seen
    )
    return ordered


def _parent_from_id(category_id: str) -> str | None:
    """19050001 -> 19050000, 19050000 -> 19000000, 19000000 -> None.

    Only for the 8-character ids. Four live ids are 9 characters and do not
    decompose, so those keep the parentId Pluggy sent.
    """
    if len(category_id) != STANDARD_ID_LENGTH or not category_id.isdigit():
        return None
    groups = [
        category_id[i : i + GROUP_WIDTH]
        for i in range(0, STANDARD_ID_LENGTH, GROUP_WIDTH)
    ]
    for cut in range(GROUPS - 1, 0, -1):
        if groups[cut] != "00":
            return "".join(groups[:cut]) + "00" * (GROUPS - cut)
    return None


def _depth(category: Category, parsed: dict[str, Category], limit: int = 8) -> int:
    depth = 0
    current = category
    while current.parent_id and depth < limit:
        parent = parsed.get(current.parent_id)
        if parent is None or parent is current:
            break
        current = parent
        depth += 1
    return depth


def _parse(raw: dict[str, Any]) -> Category:
    return Category(
        category_id=str(raw.get("id") or "").strip(),
        name=_text(raw.get("description")),
        portuguese=_text(raw.get("descriptionTranslated")),
        parent_id=str(raw.get("parentId") or "").strip(),
    )


def _text(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) and value else ""
