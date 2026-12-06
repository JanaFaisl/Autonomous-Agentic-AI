"""The braces in an artifact must not kill a kickoff.

`runs_p3_diagnostic` lost a paid CREWAI run to this: project 3 asks for a
reminder message template, the design it produced held `{{patient_name}}`, and
CrewAI's `interpolate_only` raised before any API call. These tests pin both
halves of the fix -- our mirrored pattern against the installed library, and
the identity mapping that leaves the agent's text byte-for-byte unchanged.
"""
import re

import pytest

from agents.crew_pipeline import _BRACE_VAR, brace_identity_inputs

# Strings chosen to probe the pattern's edges, not just the observed case.
PROBES = [
    "plain text, no braces",
    "a {patient_name} placeholder",
    "a {{patient_name}} doubled placeholder",
    '{"template": "Hi {{patient_name}}, see {{doctor_name}}"}',
    "hyphenated {some-name} and underscored {some_name}",
    "digits inside {name2} but not leading {2name}",
    "{user_input} is the real one",
    "unclosed { and stray } and {}",
    '{"json": {"nested": {"deep": 1}}}',
]


def test_pattern_matches_the_installed_library():
    """A crewai bump that widens its pattern must fail here, not in a paid run."""
    lib = pytest.importorskip("crewai.utilities.string_utils")
    theirs = getattr(lib, "_VARIABLE_PATTERN", None)
    assert theirs is not None, (
        "crewai no longer exposes _VARIABLE_PATTERN; re-derive _BRACE_VAR "
        "from whatever interpolate_only now uses before trusting this path")
    for probe in PROBES:
        assert _BRACE_VAR.findall(probe) == theirs.findall(probe), probe


def test_identity_mapping_leaves_the_text_untouched():
    """Every name the text carries round-trips; only user_input substitutes."""
    interpolate_only = pytest.importorskip(
        "crewai.utilities.string_utils").interpolate_only
    text = ('design: {"reminder": "Hi {{patient_name}}, {{doctor_name}} at '
            '{{appointment_time}}"} for {user_input}')
    inputs = brace_identity_inputs([text], {"user_input": "a clinic app"})
    out = interpolate_only(text, inputs)
    assert out == text.replace("{user_input}", "a clinic app")
    assert "{{patient_name}}" in out


def test_the_observed_failure_no_longer_raises():
    """The exact shape that killed runs_p3_diagnostic/CREWAI/project_3."""
    interpolate_only = pytest.importorskip(
        "crewai.utilities.string_utils").interpolate_only
    text = "### design (treat as given)\n{\"t\": \"{{patient_name}}\"}"
    with pytest.raises(KeyError):
        interpolate_only(text, {"user_input": "x"})
    interpolate_only(text, brace_identity_inputs([text], {"user_input": "x"}))


def test_real_inputs_are_never_shadowed():
    """A brace name already in inputs keeps its real value."""
    inputs = brace_identity_inputs(["{user_input} and {other}"],
                                   {"user_input": "REAL"})
    assert inputs["user_input"] == "REAL"
    assert inputs["other"] == "{other}"


def test_none_and_empty_texts_are_tolerated():
    assert brace_identity_inputs([None, "", "{a}"], {}) == {"a": "{a}"}


def test_expected_output_is_scanned_too():
    """CrewAI interpolates expected_output as well as description."""
    inputs = brace_identity_inputs(["desc {d}", "expected {e}"], {})
    assert inputs == {"d": "{d}", "e": "{e}"}
