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


# ---------------------------------------------------------------------------
# End to end through the real run() path
# ---------------------------------------------------------------------------
# The paid verification could not do this. Braces reach an artifact on project
# 3 in 3 of its 45 stored runs and in none of any other project's, so a paid
# re-run exercises the fix about 7% of the time -- `runs_p3_postfix` cost
# $3.28 and carried no brace at all. This drives the real `run()` with a seed
# that does carry one, and applies CrewAI's own `interpolate_only` to every
# task description the pipeline built, which is exactly what kills a kickoff.

BRACE_SEED = {
    "requirements": {"project_name": "Clinic",
                     "features": [{"id": "F1", "name": "Reminders"}]},
    "database_schema": {"tables": [
        {"name": "reminder_settings",
         "columns": [{"name": "message_template",
                      "note": "e.g. Hi {{patient_name}}, "
                              "{{doctor_name}} at {{appointment_time}}"}]}]},
}

#: `quality_report` is the task to drive: its context is requirements +
#: database_schema + design, so a seeded schema reaches its description as
#: appended text. It also sat in the kickoff that actually died
#: (`cycle_plan+quality_report`, 0.2s, 0/2 artifacts). `cycle_plan` does not
#: take the schema, so seeding it there proves nothing -- which is what the
#: first version of this test did.
BRACE_TASK = "quality_report"


def _pipeline_with_brace_seed(keys):
    cp = pytest.importorskip("agents.crew_pipeline")
    if not getattr(cp, "CREWAI_AVAILABLE", False):
        pytest.skip("crewai not installed")
    pipe = cp.UnifiedCrewPipeline(api_key="test-key", keys=keys,
                                  seed=dict(BRACE_SEED), memory=False)
    if not pipe.crew or not pipe.tasks:
        pytest.skip("crew could not be built offline")
    return cp, pipe


def test_run_survives_a_brace_bearing_seed():
    """The failure reproduced through run(), then shown fixed by it."""
    interpolate_only = pytest.importorskip(
        "crewai.utilities.string_utils").interpolate_only
    # cycle_plan's context includes requirements/database_schema/design, so the
    # seed is appended to its description as text -- the route that crashed.
    cp, pipe = _pipeline_with_brace_seed([BRACE_TASK])
    descriptions = [t.description for t in pipe.tasks.values()]
    assert any("{{patient_name}}" in d for d in descriptions), (
        "the seed never reached a description; this test would prove nothing")

    seen = {}

    class _Stub:
        task_callback = None

        def kickoff(self, inputs):
            seen.update(inputs)
            # What CrewAI does to every task before running it.
            for text in descriptions:
                interpolate_only(text, inputs)
            return type("R", (), {"raw": "{}", "tasks_output": []})()

    pipe.crew = _Stub()
    result = pipe.run("a clinic appointment app")

    assert "patient_name" in seen and seen["patient_name"] == "{patient_name}"
    assert seen["user_input"] == "a clinic appointment app"
    assert "Missing required template variable" not in str(result.get("error", ""))


def test_without_the_fix_the_same_path_raises():
    """Guards the test above: the seed really is a fatal input bare."""
    interpolate_only = pytest.importorskip(
        "crewai.utilities.string_utils").interpolate_only
    _cp, pipe = _pipeline_with_brace_seed([BRACE_TASK])
    brace_bearing = [t.description for t in pipe.tasks.values()
                     if "{{patient_name}}" in t.description]
    assert brace_bearing
    for text in brace_bearing:
        with pytest.raises(KeyError):
            interpolate_only(text, {"user_input": "a clinic appointment app"})
