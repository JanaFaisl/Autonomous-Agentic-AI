"""The NOCREW arm's schema enforcement, after forced tool use was removed.

The arm used to declare a tool it never executed and force it with
`tool_choice: {"type": "tool"}`, reading the arguments back as the artifact.
That field returns a 400 on every model this project now runs — Opus 5.5,
Sonnet 5.5 and the Fable line — and the twenty stored NOCREW runs survived
only because they ran on sonnet-4-5, where it was still accepted. These tests
hold the replacement and the two reply shapes it has to read.
"""
import json

import pytest

import core.direct_mode as dm
from core.models import RequirementsOutputModel
from core.utils import message_text


@pytest.fixture(autouse=True)
def _arms_restored():
    """Leave the module switches exactly as they were found."""
    role, schema = dm.ROLE_FRAMING, dm.SCHEMA_TOOL
    yield
    dm.ROLE_FRAMING, dm.SCHEMA_TOOL = role, schema


class TestTheRequest:

    def test_the_rejected_field_is_gone(self):
        dm.SCHEMA_TOOL = True
        extras = dm.payload_extras(None, RequirementsOutputModel, "emit_requirements")
        assert "tool_choice" not in extras
        assert "tools" not in extras

    def test_the_schema_is_still_enforced(self):
        dm.SCHEMA_TOOL = True
        extras = dm.payload_extras(None, RequirementsOutputModel, "emit_requirements")
        fmt = extras["output_config"]["format"]
        assert fmt["type"] == "json_schema"
        assert fmt["schema"]["type"] == "object"
        assert "project_name" in fmt["schema"]["properties"]
        # the same strictness the forced tool carried
        assert fmt["schema"]["additionalProperties"] is False

    def test_the_other_arms_send_nothing(self):
        """`payload_extras` must stay empty when the switches are off.

        Every arm shares these call sites, so a field added unconditionally
        would change the condition it is being compared against.
        """
        dm.ROLE_FRAMING = dm.SCHEMA_TOOL = False
        assert dm.payload_extras(None, RequirementsOutputModel, "emit_x") == {}

    def test_role_framing_is_independent_of_the_schema(self):
        dm.ROLE_FRAMING, dm.SCHEMA_TOOL = True, False
        extras = dm.payload_extras({"role": "Analyst", "goal": "g",
                                    "backstory": "b"}, RequirementsOutputModel)
        assert "system" in extras
        assert "output_config" not in extras


class TestTheReply:

    def test_a_structured_reply_is_read_from_the_text_block(self):
        dm.SCHEMA_TOOL = True
        data = {"content": [{"type": "text",
                             "text": json.dumps({"project_name": "Shop"})}]}
        assert dm.extract(data) == {"project_name": "Shop"}

    def test_a_thinking_block_in_front_does_not_hide_it(self):
        """Thinking is on by default on every model this now runs on."""
        dm.SCHEMA_TOOL = True
        data = {"content": [
            {"type": "thinking", "thinking": "let me plan the screens"},
            {"type": "text", "text": json.dumps({"project_name": "Shop"})},
        ]}
        assert dm.extract(data) == {"project_name": "Shop"}

    def test_a_stored_forced_tool_reply_still_parses(self):
        """Twenty stored runs hold this shape; it must not stop being read."""
        dm.SCHEMA_TOOL = True
        data = {"content": [{"type": "tool_use", "name": "emit_requirements",
                             "input": {"project_name": "Old"}}]}
        assert dm.extract(data) == {"project_name": "Old"}
        dm.SCHEMA_TOOL = False
        assert dm.extract(data) == {"project_name": "Old"}

    def test_with_the_switch_off_prose_is_left_to_the_caller(self):
        """Otherwise this would start answering for every other arm too."""
        dm.SCHEMA_TOOL = False
        data = {"content": [{"type": "text", "text": '{"project_name": "Shop"}'}]}
        assert dm.extract(data) is None

    def test_a_refusal_or_an_empty_reply_is_none(self):
        dm.SCHEMA_TOOL = True
        assert dm.extract({"content": []}) is None
        assert dm.extract({}) is None
        assert dm.extract({"content": [{"type": "text", "text": "I can't."}]}) is None


class TestMessageText:

    def test_only_text_blocks_and_in_order(self):
        assert message_text({"content": [
            {"type": "thinking", "thinking": "hidden"},
            {"type": "text", "text": "first"},
            {"type": "tool_use", "input": {}},
            {"type": "text", "text": "second"},
        ]}) == "first\nsecond"

    def test_nothing_to_read_is_an_empty_string(self):
        assert message_text({"content": [{"type": "thinking", "thinking": "x"}]}) == ""
        assert message_text({}) == ""
        assert message_text({"content": "not a list"}) == ""


# ---------------------------------------------------------------------------
# No arm may send a field the current models reject
#
# Two were found by hand: NOCREW's forced `tool_choice`, and a hardcoded
# `temperature` in the baseline that bypassed the rule the rest of the code
# already followed. Both had survived only because the arm had never run on a
# current model. This reads the source so a third cannot be added quietly.
# ---------------------------------------------------------------------------

class TestNoRejectedFieldsInAnyRequest:

    def _sources(self):
        import pathlib
        root = pathlib.Path(__file__).resolve().parents[1]
        for folder in ("agents", "core", "utils", "evaluation"):
            for path in sorted((root / folder).rglob("*.py")):
                if "_parked" in path.parts or "__pycache__" in path.parts:
                    continue
                yield path, path.read_text()

    def _payload_keys(self, src):
        """Keys written as request-body literals, ignoring comments."""
        import re
        code = "\n".join(line for line in src.splitlines()
                         if not line.strip().startswith("#"))
        return set(re.findall(r'"([a-z_]+)"\s*:', code))

    def test_forced_tool_choice_is_sent_nowhere(self):
        """Removed on Opus 5.5, Sonnet 5.5 and the Fable line: a 400."""
        offenders = [str(p) for p, src in self._sources()
                     if "tool_choice" in self._payload_keys(src)]
        assert offenders == []

    def test_temperature_is_never_hardcoded_into_a_request(self):
        """The 5-series rejects it, so it may only come from the shared rule.

        `direct_call_kwargs()` and `get_llm()` both omit it for a model whose
        id contains "-5-"; a literal in a request body skips that check.
        """
        offenders = []
        for path, src in self._sources():
            if "temperature" not in self._payload_keys(src):
                continue
            if path.name == "constants.py":
                continue          # the rule itself lives here
            offenders.append(str(path))
        assert offenders == []

    def test_assistant_prefill_is_sent_nowhere(self):
        """A trailing assistant turn is a 400 on every model in use."""
        offenders = [str(p) for p, src in self._sources()
                     if '"role": "assistant"' in src and "crewai_prefill" not in p.name]
        assert offenders == []
