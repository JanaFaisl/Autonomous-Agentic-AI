"""Tests for the structured-output schema probe.

The probe answers one question — will the API accept this pipeline's schemas
for structured output — and it has to answer it the same way the refusal
message counted, which is through the whole schema tree rather than at the top
level. The Design model has ten properties at the top and forty once its
components are walked into; counting the top level would have reported it safe.
"""
from evaluation.schema_probe import OPTIONAL_LIMIT, UNION_LIMIT, models, shape


class TestCounting:

    def test_nested_properties_are_counted(self):
        """Top-level counting is what would have missed the real problem."""
        schema = {
            "type": "object",
            "required": ["a"],
            "properties": {
                "a": {"type": "string"},
                "b": {"type": "string"},                      # optional
                "c": {"type": "object",
                      "required": [],
                      "properties": {"d": {"type": "string"},  # optional
                                     "e": {"type": "string"}}},  # optional
            },
        }
        assert shape(schema) == {"optional": 4, "unions": 0}

    def test_a_union_is_counted_wherever_it_sits(self):
        schema = {"type": "object", "required": ["a"], "properties": {
            "a": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            "b": {"type": "array", "items": {
                "type": "object", "required": [],
                "properties": {"c": {"oneOf": [{"type": "string"},
                                               {"type": "integer"}]}}}},
        }}
        got = shape(schema)
        assert got["unions"] == 2
        assert got["optional"] == 2        # b, and c inside the array's items

    def test_an_empty_or_odd_schema_does_not_raise(self):
        assert shape({}) == {"optional": 0, "unions": 0}
        assert shape({"properties": "not a dict"}) == {"optional": 0, "unions": 0}
        assert shape({"properties": {}, "required": None}) == \
            {"optional": 0, "unions": 0}


class TestTheRealSchemas:

    def test_all_six_artifact_models_are_found(self):
        labels = [label for label, _ in models()]
        assert labels == ["requirements", "database_schema", "design",
                          "cycle_plan", "quality_report", "support_package"]

    def test_the_design_schema_is_the_one_over_the_limit(self):
        """Recorded because it decides whether the NOCREW arm can run.

        If a later change brings Design back under both limits, this test
        fails and should be updated — that is the point: the number is not
        allowed to drift unnoticed in either direction.
        """
        from core.direct_mode import schema_of
        over = []
        for label, model in models():
            counts = shape(schema_of(model))
            if counts["optional"] >= OPTIONAL_LIMIT or counts["unions"] >= UNION_LIMIT:
                over.append(label)
        assert over == ["design"], f"schemas over the named limits: {over}"

    def test_the_limits_are_the_ones_the_api_named(self):
        assert (OPTIONAL_LIMIT, UNION_LIMIT) == (36, 29)
