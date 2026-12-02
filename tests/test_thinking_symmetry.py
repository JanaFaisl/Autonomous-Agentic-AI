"""Neither arm may carry a thinking or effort setting the other cannot.

The current models think by default, which costs output tokens and wall
clock, and the natural response is to set the depth explicitly. It cannot be
done symmetrically with crewai 1.15.47, so it is not done at all: both arms
send nothing and both get the model's default. A setting added to the direct
path alone would make NOCREW cheaper than CREWAI for a reason that has
nothing to do with the framework, which is the one thing this comparison
exists to measure.
"""
import pytest


class TestTheFrameworkCannotExpressIt:
    """Why the symmetry is forced, checked against the installed crewai."""

    def test_the_provider_has_no_notion_of_effort(self):
        import inspect
        from crewai.llms.providers.anthropic import completion
        src = inspect.getsource(completion)
        assert "output_config" not in src
        assert "effort" not in src

    def test_its_thinking_config_predates_the_current_models(self):
        """`enabled`/`disabled` + budget_tokens is the pre-4.6 shape.

        On Sonnet 5.5 `disabled` and `budget_tokens` are both rejected, and
        turning thinking off means `{"type": "between_tools"}` -- which this
        validator does not allow. So every value it accepts is a 400.
        """
        from crewai.llms.providers.anthropic import completion
        config = getattr(completion, "AnthropicThinkingConfig", None)
        assert config is not None
        allowed = config.model_fields["type"].annotation
        assert "between_tools" not in str(allowed), \
            "crewai can now express it; revisit the decision in core/llm.py"

    def test_crewai_rejects_the_shape_the_model_wants(self):
        from crewai import LLM
        with pytest.raises(Exception):
            LLM(model="anthropic/claude-sonnet-5-5", api_key="stub",
                thinking={"type": "between_tools"})


class TestNeitherArmSendsOne:

    def _source(self, relative):
        import pathlib
        return (pathlib.Path(__file__).resolve().parents[1]
                / relative).read_text()

    def _code(self, relative):
        return "\n".join(line for line in self._source(relative).splitlines()
                         if not line.strip().startswith("#"))

    def test_the_crew_arm_sends_nothing(self):
        code = self._code("core/llm.py")
        assert "thinking" not in code
        assert "effort" not in code

    def test_the_direct_arm_sends_nothing(self):
        for relative in ("core/direct_mode.py", "core/constants.py"):
            code = self._code(relative)
            assert '"thinking"' not in code, relative
            assert '"effort"' not in code, relative

    def test_no_agent_sends_one(self):
        import pathlib
        root = pathlib.Path(__file__).resolve().parents[1]
        for path in sorted((root / "agents").glob("*.py")):
            code = "\n".join(l for l in path.read_text().splitlines()
                             if not l.strip().startswith("#"))
            assert '"thinking":' not in code, path.name
            assert '"effort":' not in code, path.name
