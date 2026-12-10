"""Every narrowing in `core.heuristic_checks` is a measured false positive.

This file is the record of them. Each test in the first section names a real
screen from `evaluation/runs_pass_vs_framework` that the first draft of a
check reported and should not have, and asserts it comes back clean; each test
in the second section mutates that same screen into the defect the check is
for, and asserts it fires. A check that cannot fire reads as coverage, which
`tests/test_repair_loop_parity.py` already paid for once.

The fixtures are copied from the stored designs, not invented. Offline, free.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.heuristic_checks import (  # noqa: E402
    CHECKS, committing_action_without_feedback, component_count_out_of_band,
    destructive_without_confirm, flow_without_closure, heuristic_report,
    inconsistent_icon_for_component, inputs_without_error_feedback,
    list_without_empty_state, no_back_affordance)


def _design(screens, nav=("Home", "Search", "Cart", "Orders", "Profile")):
    return {"navigation": {"type": "bottom", "items": list(nav)},
            "screens": list(screens)}


def _c(ref, name, interaction="Display only", icon="none"):
    return {"ref": ref, "name": name, "interaction": interaction, "icon": icon}


# runs_pass_vs_framework/CREWAI/run_1/project_2, screen "Profile"
SIGN_OUT_SCREEN = {
    "name": "Profile", "purpose": "Show account info and let the user sign out.",
    "key_components": [
        _c("Screen Header", "Profile Header", "Static display"),
        _c("Avatar", "User Avatar", "Display only", "user"),
        _c("List Row", "Display Name Row"),
        _c("List Row", "Email Row"),
        _c("List Row", "Task Summary Row", "Opens Task List"),
        _c("Destructive Button", "Sign Out Button", "Ends session; opens Sign In"),
        _c("Bottom Navigation Bar", "Main Navigation", "Switches to Task List", "user"),
    ],
}

# project_1, screen "Sign In" -- reached from Profile's sign-out
SIGN_IN_SCREEN = {
    "name": "Sign In",
    "purpose": "Log in securely; role routes customers, drivers and admins.",
    "key_components": [
        _c("Screen Header", "Welcome Header"),
        _c("Text Input", "Email Input", "Edit email; inline error if invalid", "user"),
        _c("Password Input", "Password Input", "Edit password; masked"),
        _c("Primary Button", "Sign In Button", "Opens Home Catalog"),
        _c("Secondary Button", "Create Account Link", "Opens Create Account screen"),
        _c("Toast", "Login Error Toast", "Auto-dismisses after 4 seconds"),
    ],
}

# project_1, screen "Home Catalog" -- the nav calls this destination "Home"
HOME_CATALOG_SCREEN = {
    "name": "Home Catalog",
    "purpose": "Browse flowers and bouquets by category with images and prices.",
    "key_components": [
        _c("Screen Header", "Home Header", "Bell opens Notifications", "bell"),
        _c("Search Field", "Search Field", "Tap opens Search & Filters", "search"),
        _c("Filter Chip", "Category Chips", "Filters list to the chosen category"),
        _c("Entity List", "Bouquet List", "Scrolls; loads more"),
        _c("Entity Card", "Bouquet Card", "Opens Product Details", "heart"),
        _c("Bottom Navigation Bar", "Bottom Nav", "Switches main screen", "home"),
    ],
}

# project_1, screen "Order Confirmation" -- its line items cannot be empty
ORDER_CONFIRMATION_SCREEN = {
    "name": "Order Confirmation",
    "purpose": "Confirm the order was placed and offer tracking.",
    "key_components": [
        _c("Banner", "Success Banner"),
        _c("Entity Card", "Delivery Summary", "Opens Order Tracking"),
        _c("List Row", "Order Total Row"),
        _c("Primary Button", "Track Order Button", "Opens Order Tracking"),
        _c("Secondary Button", "Continue Shopping", "Opens Home Catalog", "home"),
    ],
}

# project_1, screen "Search & Filters" -- a search box is not a form
SEARCH_SCREEN = {
    "name": "Search & Filters", "purpose": "Search flowers and filter by price.",
    "key_components": [
        _c("Search Field", "Search Input",
           "Submit lists matching flowers with image, name, price", "search"),
        _c("Icon Button", "Filter Button", "Opens filter Bottom Sheet", "filter"),
        _c("Entity List", "Results List", "Scrolls results"),
        _c("Bottom Sheet", "Filter Sheet", "Apply updates results", "filter"),
        _c("Empty State", "No Results State", "Clear filters resets results", "search"),
    ],
}

# project_1, screen "Cart" -- removal from a cart is undone by putting it back
CART_SCREEN = {
    "name": "Cart", "purpose": "Review the cart and start checkout.",
    "key_components": [
        _c("Back Header", "Cart Header", "Back opens Home Catalog"),
        _c("Entity List", "Cart List", "Scrolls items"),
        _c("Quantity Stepper", "Quantity Stepper", "Changes quantity"),
        _c("Icon Button", "Remove Item", "Removes the item from the cart", "trash"),
        _c("List Row", "Totals Row"),
        _c("Primary Button", "Checkout Button", "Opens Checkout"),
    ],
}

# project_4 NOCREW_CYCLES, screen "Manage Members" -- states its own limit
PINNED_NOTICE_SCREEN = {
    "name": "Manage Members", "purpose": "Manage a group's members.",
    "key_components": [
        _c("Back Header", "Members Header", "Back opens Groups"),
        _c("Entity List", "Member List", "Scrolls members"),
        _c("Text Input", "Pinned Notice Editor", "Limits text to 200 characters"),
        _c("Primary Button", "Save Notice", "Submit saves the notice"),
        _c("Empty State", "No Members State", "Invite opens Invite"),
        _c("List Row", "Member Count Row"),
    ],
}


# ---------------------------------------------------------------------------
# 1. the false positives, each one a screen the first draft reported
# ---------------------------------------------------------------------------

def test_signing_out_is_not_a_destructive_action_needing_confirmation():
    """4 of the first draft's 6 flags were a Sign Out button."""
    assert destructive_without_confirm(_design([SIGN_OUT_SCREEN])) == []


def test_removal_from_a_cart_is_answered_by_reversal_not_confirmation():
    """Shneiderman 6 prefers easy reversal; a cart item goes back in."""
    assert destructive_without_confirm(_design([CART_SCREEN])) == []


def test_an_entry_screen_is_not_reported_for_having_no_way_back():
    """`Sign In` is reached from Profile's sign-out, yet it is not a trap:
    its own button opens Home Catalog."""
    design = _design([SIGN_IN_SCREEN, SIGN_OUT_SCREEN, HOME_CATALOG_SCREEN])
    assert "Sign In" not in no_back_affordance(design)


def test_a_navigation_destination_is_matched_despite_a_different_name():
    """The nav says `Home`, the screen is `Home Catalog`."""
    design = _design([HOME_CATALOG_SCREEN, SIGN_IN_SCREEN])
    assert "Home Catalog" not in no_back_affordance(design)


def test_a_list_that_cannot_be_empty_needs_no_empty_state():
    assert list_without_empty_state(_design([ORDER_CONFIRMATION_SCREEN])) == []


def test_static_rows_are_not_a_collection():
    """A Profile screen's rows are account fields, not a list that can empty.
    Keying on the catalog TYPE `List` reported every Profile and Settings
    screen in the sweep."""
    assert list_without_empty_state(_design([SIGN_OUT_SCREEN])) == []


def test_a_search_box_is_not_a_form_to_validate():
    assert inputs_without_error_feedback(_design([SEARCH_SCREEN])) == []


def test_a_bounded_control_has_no_invalid_value_to_diagnose():
    """The Cart's only input was a Quantity Stepper."""
    assert inputs_without_error_feedback(_design([CART_SCREEN])) == []


def test_a_sort_or_filter_dropdown_is_not_a_form():
    screen = {"name": "Notes Home", "purpose": "Browse notes.",
              "key_components": [
                  _c("Dropdown", "Topic Dropdown", "Narrows results to a topic."),
                  _c("Entity List", "Note List", "Scrolls"),
                  _c("Primary Button", "Upload Note", "Submit uploads the note"),
                  _c("Empty State", "No Notes State", "Upload opens Upload Note"),
              ]}
    assert inputs_without_error_feedback(_design([screen])) == []


def test_an_input_that_states_its_own_limit_is_practising_prevention():
    assert inputs_without_error_feedback(_design([PINNED_NOTICE_SCREEN])) == []


def test_a_generic_ref_may_carry_a_different_icon_per_use():
    """`Icon Button` with icon `filter` on one screen and `heart` on another
    is what a generic catalog entry is for. Keying on the ref alone reported
    65 violations on the paired sweep."""
    a = {"name": "Product Details", "key_components": [
        _c("Icon Button", "Favourite Button", "Saves favourite", "heart")]}
    b = {"name": "Search & Filters", "key_components": [
        _c("Icon Button", "Filter Button", "Opens filters", "filter")]}
    assert inconsistent_icon_for_component(_design([a, b])) == []


def test_navigation_chrome_shows_the_active_destination():
    """All ten flags that survived the (ref, name) narrowing were one bottom
    navigation bar, which shows a different icon per screen by design."""
    a = {"name": "Home Catalog", "key_components": [
        _c("Bottom Navigation Bar", "Bottom Nav", "Switches screen", "home")]}
    b = {"name": "Profile", "key_components": [
        _c("Bottom Navigation Bar", "Bottom Nav", "Switches screen", "user")]}
    assert inconsistent_icon_for_component(_design([a, b])) == []


def test_a_commit_that_navigates_has_acknowledged_itself():
    """"Opens Order Confirmation" is feedback."""
    screen = {"name": "Checkout", "key_components": [
        _c("Primary Button", "Place Order", "Submit opens Order Confirmation")]}
    assert committing_action_without_feedback(_design([screen])) == []


# ---------------------------------------------------------------------------
# 2. non-vacuity: the same screens, mutated into the defect
# ---------------------------------------------------------------------------

def test_deleting_a_record_with_no_confirmation_is_reported():
    screen = dict(CART_SCREEN, name="Edit Product",
                  purpose="Edit a product record.",
                  key_components=[
                      _c("Back Header", "Editor Header", "Back opens Admin Catalog"),
                      _c("Text Input", "Name Input", "Accepts text"),
                      _c("Destructive Button", "Deactivate Button",
                         "Deactivates the product record")])
    hits = destructive_without_confirm(_design([screen]))
    assert len(hits) == 1 and "Deactivate Button" in hits[0]


def test_a_confirm_dialog_on_the_screen_clears_it():
    screen = {"name": "Edit Product", "purpose": "Edit a product record.",
              "key_components": [
                  _c("Destructive Button", "Delete Button", "Deletes the record"),
                  _c("Confirm Dialog", "Delete Confirm", "Confirm deletes")]}
    assert destructive_without_confirm(_design([screen])) == []


def test_a_dead_end_screen_is_reported():
    """Reached from another screen, no back control, and nothing it opens."""
    trap = {"name": "Upload Note", "key_components": [
        _c("Section Label", "Upload Label"),
        _c("Entity Card", "Preview Card", "Shows the file")]}
    opener = {"name": "Notes Home", "key_components": [
        _c("Primary Button", "Upload", "Opens Upload Note")]}
    assert no_back_affordance(_design([trap, opener], nav=("Notes Home",))) == \
        ["Upload Note"]


def test_a_collection_with_no_empty_state_is_reported():
    screen = {"name": "Admin Orders", "purpose": "All orders for admins.",
              "key_components": [
                  _c("Back Header", "Orders Header", "Back opens Dashboard"),
                  _c("Entity List", "Order List", "Scrolls orders")]}
    assert list_without_empty_state(_design([screen])) == ["Admin Orders"]


def test_a_form_that_commits_with_no_error_path_is_reported():
    screen = {"name": "Edit Profile", "purpose": "Edit the user's profile.",
              "key_components": [
                  _c("Text Input", "Display Name Input", "Accepts text."),
                  _c("Primary Button", "Save", "Submit saves the profile")]}
    assert inputs_without_error_feedback(_design([screen])) == ["Edit Profile"]


def test_the_same_named_component_with_two_icons_is_reported():
    a = {"name": "Home", "key_components": [
        _c("Icon Button", "Favourite Button", "Saves favourite", "heart")]}
    b = {"name": "Product Details", "key_components": [
        _c("Icon Button", "Favourite Button", "Saves favourite", "bookmark")]}
    hits = inconsistent_icon_for_component(_design([a, b]))
    assert len(hits) == 1 and "heart" in hits[0] and "bookmark" in hits[0]


def test_the_component_band_is_the_prompts_own_number():
    five = {"name": "Notifications",
            "key_components": [_c("List Row", f"Row {i}") for i in range(5)]}
    twelve = {"name": "Dashboard",
              "key_components": [_c("List Row", f"Row {i}") for i in range(12)]}
    hits = component_count_out_of_band(_design([five, twelve]))
    assert hits == ["Notifications: 5 components, outside 6-12"]


def test_a_silent_commit_is_reported():
    screen = {"name": "Report Content", "key_components": [
        _c("Text Input", "Details Input", "Accepts text."),
        _c("Primary Button", "Submit Report", "Submits the report")]}
    assert committing_action_without_feedback(_design([screen])) == \
        ["Report Content: commits with no acknowledgement and no destination"]


def test_a_multi_step_flow_with_no_closure_is_reported():
    screen = {"name": "Checkout", "key_components": [
        _c("Progress Steps", "Checkout Steps", "Shows step 2 of 3"),
        _c("Primary Button", "Next", "Advances a step")]}
    assert flow_without_closure(_design([screen])) == \
        ["Checkout: multi-step flow with no closure"]
    with_closure = {"name": "Order Confirmation",
                    "purpose": "Confirm the order was placed.",
                    "key_components": [_c("Banner", "Success Banner")]}
    assert flow_without_closure(_design([screen, with_closure])) == []


# ---------------------------------------------------------------------------
# 3. these are measurements, so nothing may read them
# ---------------------------------------------------------------------------

def test_no_agent_gate_prompt_or_summary_imports_these_checks():
    """The moment a check reaches a prompt it stops being a measurement.

    `defect_notes` and the run summary are read by both arms, which is why
    these live outside `core.design_checks` rather than inside it.
    """
    watched = ["agents", "core/prompts.py", "core/design_checks.py",
               "evaluation/pipeline_runner.py", "evaluation/quality_eval.py"]
    offenders = []
    for target in watched:
        path = ROOT / target
        files = sorted(path.rglob("*.py")) if path.is_dir() else [path]
        for f in files:
            if not f.exists():
                continue
            if "heuristic_checks" in f.read_text(encoding="utf-8"):
                offenders.append(str(f.relative_to(ROOT)))
    assert offenders == [], f"heuristic_checks reached the treatment: {offenders}"


def test_every_check_is_registered_and_reports_a_list():
    report = heuristic_report(_design([HOME_CATALOG_SCREEN]))
    assert set(report) == set(CHECKS)
    assert all(isinstance(v, list) for v in report.values())
    for name, (heuristic, fn) in CHECKS.items():
        assert heuristic.startswith(("Nielsen", "Shneiderman")), name
        for junk in (None, {}, [], "x", {"screens": None}, {"screens": [None]}):
            assert fn(junk) == [], f"{name} on {junk!r}"
