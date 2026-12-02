"""A schema the API will refuse must never be sent.

The design schema is over both limits the refusals named -- 40 optional
properties against 36, and 33 union-typed ones against 29 -- and design is
45% of a run's cost. Sent anyway it is a 400, and a 400 costs no tokens but
costs the artifact: the agent sees an HTTP error, returns one, and the run is
short the most expensive artifact it paid for everything else in. On five
projects times two repeats that is the whole sweep.

So the check happens before the request, and the run records which artifacts
were enforced. These tests pin both halves.
"""
from __future__ import annotations

import pytest

from core import direct_mode as dm
from evaluation.schema_probe import models


@pytest.fixture(autouse=True)
def clean():
    before = dict(dm.SCHEMA_ENFORCED)
    role, tool = dm.ROLE_FRAMING, dm.SCHEMA_TOOL
    dm.SCHEMA_ENFORCED.clear()
    yield
    dm.SCHEMA_ENFORCED.clear()
    dm.SCHEMA_ENFORCED.update(before)
    dm.ROLE_FRAMING, dm.SCHEMA_TOOL = role, tool


class TestTheLimitsAreOneSource:

    def test_the_probe_reads_them_from_the_arm(self):
        """A probe with its own copy could agree with the report and
        disagree with the wire."""
        from evaluation import schema_probe

        assert schema_probe.OPTIONAL_LIMIT is dm.OPTIONAL_LIMIT
        assert schema_probe.UNION_LIMIT is dm.UNION_LIMIT
        assert schema_probe.shape is dm.shape


class TestWhichSchemasFit:

    @pytest.mark.parametrize("label,expected", [
        ("requirements", True),
        ("database_schema", True),
        ("design", False),
        ("cycle_plan", True),
        ("quality_report", True),
        ("support_package", True),
    ])
    def test_measured_as_the_arm_sends_them(self, label, expected):
        """Counted on `schema_of` output -- what goes on the wire, not the
        raw model, since `_strict` rewrites it first."""
        found = dict(models())
        schema = dm.schema_of(found[label])
        assert schema, f"{label} produced no schema at all"
        assert dm.fits(schema) is expected


class TestThePreflightActsOnIt:

    def test_an_oversized_schema_is_not_sent_and_is_recorded(self):
        found = dict(models())
        dm.SCHEMA_TOOL = True

        extras = dm.payload_extras(None, found["design"], "emit_design")

        assert "output_config" not in extras, (
            "the design schema went out over the limit; that is a 400 and a "
            "lost artifact on every run")
        assert dm.SCHEMA_ENFORCED["emit_design"] is False

    def test_a_schema_that_fits_is_sent_and_recorded(self):
        found = dict(models())
        dm.SCHEMA_TOOL = True

        extras = dm.payload_extras(None, found["requirements"], "emit_requirements")

        fmt = extras["output_config"]["format"]
        assert fmt["type"] == "json_schema"
        assert fmt["schema"]
        assert dm.SCHEMA_ENFORCED["emit_requirements"] is True

    def test_nothing_is_claimed_when_the_arm_is_off(self):
        dm.SCHEMA_TOOL = False
        found = dict(models())

        assert dm.payload_extras(None, found["requirements"], "x") == {}
        assert dm.SCHEMA_ENFORCED == {}


class TestARunSaysWhichWereEnforced:

    def test_metrics_carries_the_record(self):
        import inspect

        from evaluation.pipeline_runner import PipelineResult

        assert "schema_enforced" in inspect.getsource(PipelineResult.save)
