"""Tests for the component catalog the design writes against.

The catalog replaces five fields the stored designs wrote 394 times between
them and that carried almost no information, and it closes the set of
components a design may use so an invented affordance is detectable. Both
halves are tested here: that an expanded component still reaches the renderer
complete, and that a ref with no entry behind it is reported.
"""
import json

import pytest

from core import design_catalog as cat

# The two real inventions from the measured sweep: a heart with no favorites
# table and a sort with no popularity field. Kept verbatim so a regression is
# a regression against evidence.
INVENTED = ("Wishlist Heart", "Popular Sort")


class TestTheEntryLookup:

    def test_an_exact_name_resolves(self):
        assert cat.entry("Primary Button")["type"] == "Button"

    def test_case_and_spacing_do_not_matter(self):
        assert cat.entry("  primary   button ")["type"] == "Button"

    def test_the_two_spellings_of_one_component_both_resolve(self):
        """The designs wrote both; an exact-match lookup would reject one."""
        assert cat.entry("Bottom Navigation") == cat.entry("Bottom Navigation Bar")

    def test_a_one_word_ref_is_not_guessed_at(self):
        """"Text" must not be answered with "Text Input"."""
        assert cat.entry("Text") is None
        assert cat.entry("Text Input")["type"] == "Input"

    def test_a_longer_name_for_a_catalogued_thing_resolves(self):
        assert cat.entry("Filter Chip Row")["type"] == "Chip"

    def test_an_invented_component_has_no_entry(self):
        for ref in INVENTED:
            assert cat.entry(ref) is None, ref

    def test_nothing_resolves_to_a_crash(self):
        for ref in (None, "", "   ", 7, [], {}):
            assert cat.entry(ref) is None


class TestExpansion:

    def design(self, components):
        return {"screens": [{"name": "Home", "purpose": "p",
                             "key_components": components}]}

    def test_the_entry_supplies_what_the_model_left_out(self):
        d = self.design([{"ref": "Primary Button", "name": "Place Order"}])
        cat.expand(d)
        comp = d["screens"][0]["key_components"][0]
        assert comp["type"] == "Button"
        assert comp["position"] == "bottom"
        assert comp["size"] == "large"

    def test_the_renderer_never_sees_a_missing_field(self):
        """ui/prototype_render.py reads these and does not know the catalog."""
        d = self.design([{"ref": "Avatar", "name": "User Avatar"},
                         {"ref": "Text Input", "name": "Email"}])
        cat.expand(d)
        for comp in d["screens"][0]["key_components"]:
            for field in ("type", "position", "size", "has_image", "image_type"):
                assert comp.get(field) is not None, (comp["name"], field)

    def test_imagery_comes_from_the_entry(self):
        d = self.design([{"ref": "Avatar", "name": "Patient Photo"}])
        cat.expand(d)
        comp = d["screens"][0]["key_components"][0]
        assert comp["has_image"] is True
        assert comp["image_type"] == "user"

    def test_one_use_may_override_a_default(self):
        """A Button sat at the bottom in 13 of 87 measured uses, not all."""
        d = self.design([{"ref": "Primary Button", "name": "Scan",
                          "position": "top", "size": "small"}])
        cat.expand(d)
        comp = d["screens"][0]["key_components"][0]
        assert comp["position"] == "top"
        assert comp["size"] == "small"

    def test_the_ref_owns_the_type_even_against_an_override(self):
        """A "Primary Button" of type Input is incoherent, not a preference."""
        d = self.design([{"ref": "Primary Button", "name": "Go",
                          "type": "Input"}])
        cat.expand(d)
        assert d["screens"][0]["key_components"][0]["type"] == "Button"

    def test_one_entry_serves_many_names(self):
        d = self.design([{"ref": "Entity Card", "name": "Doctor Card"},
                         {"ref": "Entity Card", "name": "Note Card"}])
        cat.expand(d)
        names = [c["name"] for c in d["screens"][0]["key_components"]]
        assert names == ["Doctor Card", "Note Card"]
        assert all(c["type"] == "Card"
                   for c in d["screens"][0]["key_components"])

    def test_an_unknown_component_is_left_exactly_as_it_was(self):
        """Rewriting it would hide what unknown_components exists to report."""
        before = {"ref": "Wishlist Heart", "name": "Save", "styling": "heart"}
        d = self.design([dict(before)])
        cat.expand(d)
        assert d["screens"][0]["key_components"][0] == before

    def test_a_design_that_is_not_one_passes_through(self):
        for value in (None, "nope", 3, [], {}):
            assert cat.expand(value) == value
        assert cat.expand({"screens": None}) == {"screens": None}
        assert cat.expand({"screens": ["not a screen"]})


class TestInventionIsReported:

    def test_an_invented_affordance_is_named(self):
        d = {"screens": [{"name": "Catalogue", "key_components": [
            {"ref": "Entity Card", "name": "Flower Card"},
            {"ref": "Wishlist Heart", "name": "Save to wishlist"},
        ]}]}
        found = cat.unknown_components(d)
        assert len(found) == 1
        assert found[0]["component"] == "Save to wishlist"
        assert found[0]["screen"] == "Catalogue"

    def test_a_design_built_from_the_catalog_reports_nothing(self):
        d = {"screens": [{"name": "Home", "key_components": [
            {"ref": r, "name": f"a {r}"} for r in cat.refs()]}]}
        assert cat.unknown_components(d) == []

    def test_coverage_counts_both_sides(self):
        d = {"screens": [{"name": "s", "key_components": [
            {"ref": "Toast", "name": "t"},
            {"ref": "Popular Sort", "name": "sort"},
        ]}]}
        assert cat.coverage(d) == (1, 2)

    def test_it_becomes_an_instruction_to_the_design(self):
        from agents.design_agent import DesignGenerationAgent
        d = {"screens": [{"name": "Catalogue", "key_components": [
            {"ref": "Popular Sort", "name": "Sort by popularity"}]}]}
        notes = DesignGenerationAgent._repair_notes({"features": []}, d)
        assert len(notes) == 1
        assert "Popular Sort" in notes[0]
        assert "COMPONENT CATALOG" in notes[0]


class TestTheCatalogMatchesWhatDesignsActuallyDid:

    # Every `type` value across the 394 components of the five stored designs.
    OBSERVED_TYPES = {"Button", "Input", "Card", "Header", "List", "Footer",
                      "Modal", "Image", "Tabs", "Banner", "Badge", "Alert",
                      "Checkbox", "Text", "Chip", "Toggle"}

    def test_nothing_the_designs_did_is_now_unsayable(self):
        assert self.OBSERVED_TYPES <= {s["type"] for s in cat.CATALOG.values()}

    def test_every_entry_names_its_type(self):
        for name, spec in cat.CATALOG.items():
            assert spec.get("type"), name

    def test_the_catalog_reaches_the_prompt(self):
        from agents.design_agent import DesignGenerationAgent
        prompt = DesignGenerationAgent._build_task_prompt("REQS HERE")
        assert "COMPONENT CATALOG" in prompt
        for ref in ("Primary Button", "Entity Card", "Bottom Navigation Bar"):
            assert ref in prompt, ref
        # and it still tells the design not to write the fixed fields
        assert '"has_image"' in prompt


class TestTheStoredDesignsCanBeScored:
    """The catalog has to be usable against real output, not only fixtures."""

    def test_an_expanded_component_is_json_serialisable(self):
        d = {"screens": [{"name": "s", "key_components": [
            {"ref": "Media Card", "name": "Note Card"}]}]}
        cat.expand(d)
        assert json.loads(json.dumps(d))["screens"][0][
            "key_components"][0]["image_type"] == "content"


class TestThePromptStaysCacheable:
    """The project's part goes last, and a tidy-up must not move it back.

    Everything ahead of the requirements is identical for every call of every
    project, so a provider can serve it from its prompt cache. When the
    requirements sat in the middle only about 450 tokens of 1,756 came first
    -- under the 1,024-token floor a cached prefix has to clear, so this
    prompt could not be cached at all. The four stored CREWAI runs show what
    that cost: 486,755 tokens written to the cache against 43,792 read back.
    """

    def prompt(self):
        from agents.design_agent import DesignGenerationAgent
        return DesignGenerationAgent._build_task_prompt("<<<REQS>>>")

    def test_the_requirements_come_last(self):
        p = self.prompt()
        assert p.index("<<<REQS>>>") / len(p) > 0.9

    def test_the_stable_prefix_clears_the_cache_floor(self):
        p = self.prompt()
        prefix_chars = p.index("<<<REQS>>>")
        assert prefix_chars // 4 > 1024, f"~{prefix_chars // 4} tokens"

    def test_the_fixed_instructions_are_all_ahead_of_it(self):
        p = self.prompt()
        cut = p.index("<<<REQS>>>")
        for section in ("DESIGN MINDSET", "VISUAL & UX PRINCIPLES",
                        "INTERACTION & NAVIGATION", "ICONOGRAPHY RULES",
                        "OUTPUT FORMAT", "COMPONENT CATALOG", "QUALITY BAR"):
            assert p.index(section) < cut, section

    def test_only_one_icon_list_remains(self):
        """Two lists disagreed: twelve icons against seven."""
        p = self.prompt()
        assert p.count("home, search, user") == 1
        assert "home/search/user" not in p

    def test_the_component_prose_the_catalog_replaced_is_gone(self):
        assert "COMPONENT EXPECTATIONS" not in self.prompt()

