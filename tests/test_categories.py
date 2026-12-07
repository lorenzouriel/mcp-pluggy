"""Categories: the parent that matches no child, and the parentId that skips a level."""

from __future__ import annotations

from pluggy_mcp.tools.categories import (
    COLUMNS,
    NO_CATEGORIES_HINT,
    build_tree,
    fetch_categories,
    render_categories,
)
from pluggy_mcp.core.client import PagedResult

# The live shapes that matter: a clean parent and child, the three rows whose
# parentId skips a level, a 9-character id, and the catch-all root.
LIVE = [
    {"id": "11000000", "description": "Food and drinks",
     "descriptionTranslated": "Alimentos e bebidas"},
    {"id": "11010000", "description": "Eating out",
     "descriptionTranslated": "Restaurantes, bares e lanchonetes",
     "parentId": "11000000", "parentDescription": "Food and drinks"},
    {"id": "11020000", "description": "Food delivery",
     "descriptionTranslated": "Delivery de alimentos",
     "parentId": "11000000", "parentDescription": "Food and drinks"},
    {"id": "02000000", "description": "Loans and financing",
     "descriptionTranslated": "Empréstimos e financiamento"},
    {"id": "02030000", "description": "Financing", "descriptionTranslated": "Financiamento",
     "parentId": "02000000", "parentDescription": "Loans and financing"},
    {"id": "02030001", "description": "Real estate financing",
     "descriptionTranslated": "Financiamento imobiliário",
     "parentId": "02000000", "parentDescription": "Financing"},
    {"id": "20000000", "description": "Insurance", "descriptionTranslated": "Seguros"},
    {"id": "200300000", "description": "Health insurance", "descriptionTranslated": "Seguro saúde",
     "parentId": "20000000", "parentDescription": "Insurance"},
    {"id": "99999999", "description": "Other", "descriptionTranslated": "Outros"},
]


def _by_id(tree) -> dict:
    return {c.category_id: c for c in tree.categories}


class TestFetch:
    async def test_it_asks_for_the_tree_with_no_item_and_no_filter(self) -> None:
        """Categories belong to no connection, so there is nothing to fan out over."""
        calls = []

        class Api:
            async def collect_paged(self, path, params, *, max_records=None):
                calls.append({"path": path, "params": dict(params), "max": max_records})
                return PagedResult(records=LIVE, total=130)

        tree = await fetch_categories(Api(), max_rows=800)

        assert calls == [{"path": "/categories", "params": {}, "max": 800}]
        assert len(tree.categories) == len(LIVE)
        assert tree.total == 130


class TestTheHierarchy:
    def test_a_parent_resolved_from_the_id_beats_a_parentid_that_skips_a_level(self) -> None:
        """02030001 points at its grandparent; its own id places it under Financing."""
        tree = build_tree(LIVE)

        child = _by_id(tree)["02030001"]
        assert child.parent == "Financing"
        assert child.parent_id == "02030000"
        assert child.level == 2

    def test_the_rows_that_were_corrected_are_named_rather_than_fixed_quietly(self) -> None:
        tree = build_tree(LIVE)

        assert tree.corrected == ["02030001"]
        assert "02030001" in render_categories(tree)

    def test_a_nine_character_id_keeps_the_parent_pluggy_sent(self) -> None:
        """It does not decompose into 2-digit groups, so there is nothing to derive."""
        tree = build_tree(LIVE)

        insurance = _by_id(tree)["200300000"]
        assert insurance.parent == "Insurance"
        assert insurance.level == 1

    def test_a_root_has_no_parent_and_sits_at_level_zero(self) -> None:
        tree = build_tree(LIVE)

        catch_all = _by_id(tree)["99999999"]
        assert catch_all.level == 0
        assert catch_all.parent == "" and catch_all.children == []

    def test_a_child_always_follows_its_parent_in_the_output(self) -> None:
        """A table where a child precedes its parent cannot be read as a tree."""
        tree = build_tree(LIVE)
        position = {c.category_id: i for i, c in enumerate(tree.categories)}

        for category in tree.categories:
            if category.parent_id:
                assert position[category.parent_id] < position[category.category_id]

    def test_children_are_recorded_on_the_parent(self) -> None:
        tree = build_tree(LIVE)

        assert sorted(_by_id(tree)["11000000"].children) == ["11010000", "11020000"]

    def test_a_parent_id_naming_nothing_is_dropped_rather_than_dangling(self) -> None:
        tree = build_tree([
            {"id": "11000000", "description": "Food and drinks", "descriptionTranslated": "x"},
            {"id": "77010000", "description": "Orphan", "descriptionTranslated": "y",
             "parentId": "77000000", "parentDescription": "Gone"},
        ])

        orphan = _by_id(tree)["77010000"]
        assert orphan.parent == "" and orphan.level == 0
        assert len(tree.categories) == 2

    def test_a_cycle_loses_no_row(self) -> None:
        tree = build_tree([
            {"id": "11000000", "description": "A", "descriptionTranslated": "a",
             "parentId": "11010000"},
            {"id": "11010000", "description": "B", "descriptionTranslated": "b",
             "parentId": "11000000"},
        ])

        assert len(tree.categories) == 2

    def test_a_row_with_no_id_is_dropped(self) -> None:
        tree = build_tree([{"description": "Nameless", "descriptionTranslated": "x"}])

        assert tree.categories == []


class TestRender:
    def test_the_header_names_every_column(self) -> None:
        out = render_categories(build_tree(LIVE))

        assert out.splitlines()[0].split("\t") == list(COLUMNS)

    def test_the_english_name_and_the_portuguese_one_are_both_printed(self) -> None:
        row = next(
            line for line in render_categories(build_tree(LIVE)).splitlines()
            if line.startswith("11010000")
        )

        assert "Eating out" in row
        assert "Restaurantes, bares e lanchonetes" in row

    def test_a_root_prints_a_dash_for_its_parent_not_an_empty_cell(self) -> None:
        row = next(
            line for line in render_categories(build_tree(LIVE)).splitlines()
            if line.startswith("99999999")
        )

        assert row.split("\t") == ["99999999", "0", "Other", "-", "Outros"]

    def test_the_parent_trap_leads_the_footer_in_capitals(self) -> None:
        """It is the one thing that makes this tool worth calling."""
        footer = render_categories(build_tree(LIVE)).split("\n\n")[-1]

        assert "A PARENT DOES NOT MATCH ITS CHILDREN." in footer

    def test_the_footer_warns_against_filtering_in_portuguese(self) -> None:
        footer = render_categories(build_tree(LIVE)).split("\n\n")[-1]

        assert "Transactions carry the English name" in footer

    def test_the_footer_warns_that_the_id_is_not_a_number(self) -> None:
        """01000000 parsed as an integer becomes 1000000, which names nothing."""
        footer = render_categories(build_tree(LIVE)).split("\n\n")[-1]

        assert "opaque string, not a number" in footer

    def test_the_footer_counts_the_tree_it_actually_printed(self) -> None:
        footer = render_categories(build_tree(LIVE)).split("\n\n")[-1]

        assert f"{len(LIVE)} categories: 4 at the top level" in footer
        assert "nested 3 deep" in footer

    def test_no_correction_line_when_every_parentid_agrees(self) -> None:
        clean = [row for row in LIVE if row["id"] != "02030001"]

        footer = render_categories(build_tree(clean)).split("\n\n")[-1]

        assert "skips a level" not in footer

    def test_an_empty_tree_says_what_to_do_instead(self) -> None:
        assert render_categories(build_tree([])) == NO_CATEGORIES_HINT


class TestTheTrapTheFooterTeaches:
    """The footer tells the model how to total a category. It has to be right."""

    def test_a_parents_name_is_not_a_substring_of_its_children(self) -> None:
        """Which is why a string filter on the parent cannot reach them.

        Measured live: filtering on 'Food and drinks' returns 2 rows where the
        subtree holds 77, because neither child's name contains the parent's.
        """
        tree = build_tree(LIVE)
        parent = _by_id(tree)["11000000"]

        children = [_by_id(tree)[cid] for cid in parent.children]
        assert children, "the fixture must carry a parent with children"
        for child in children:
            assert parent.name.lower() not in child.name.lower()

    def test_every_descendant_is_reachable_from_its_parent(self) -> None:
        """So a model can build the list of names a total needs."""
        tree = build_tree(LIVE)
        by_id = _by_id(tree)

        def subtree(category_id: str) -> set[str]:
            found = {category_id}
            for child in by_id[category_id].children:
                found |= subtree(child)
            return found

        assert subtree("02000000") == {"02000000", "02030000", "02030001"}
