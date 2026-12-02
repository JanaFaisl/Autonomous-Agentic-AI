"""CrewAI setup and LLM factory. Import this instead of ui.main_ui for agent use."""
import io
import os
import sys
import warnings

# Disable CrewAI/LangChain telemetry before import
os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "1")
os.environ.setdefault("CREWAI_TESTING", "true")
os.environ.setdefault("DISABLE_TELEMETRY", "1")
os.environ.setdefault("DO_NOT_TRACK", "1")
os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")
os.environ.setdefault("LANGCHAIN_VERBOSE", "false")
os.environ.setdefault("CREWAI_VERBOSE", "false")
os.environ.setdefault("LANGCHAIN_ENDPOINT", "")
os.environ.setdefault("LANGCHAIN_API_KEY", "")
os.environ.setdefault("LANGCHAIN_PROJECT", "")
os.environ.setdefault("CREWAI_PLUS_API_KEY", "")
os.environ.setdefault("CREWAI_PLUS_ENABLED", "false")

warnings.filterwarnings("ignore", category=RuntimeWarning, module="crewai")
warnings.filterwarnings("ignore", message=".*signal.*", category=RuntimeWarning)

try:
    _old_stderr = sys.stderr
    sys.stderr = io.StringIO()
    try:
        from crewai import Agent, LLM, Task, Crew
        from crewai.process import Process

        try:
            from crewai.events.listeners.tracing.utils import set_suppress_tracing_messages
            set_suppress_tracing_messages(True)
        except Exception:
            pass

        CREWAI_AVAILABLE = True
    except Exception:
        CREWAI_AVAILABLE = False
        Agent = LLM = Task = Crew = Process = None
    finally:
        sys.stderr = _old_stderr
except Exception:
    CREWAI_AVAILABLE = False
    Agent = LLM = Task = Crew = Process = None


# Experiment switch (never set in normal operation): force every agent onto its
# direct-API fallback. The six pipeline agents each test CREWAI_AVAILABLE before
# building their crew, so clearing it here removes the framework, the
# role/goal/backstory framing and the schema-enforced output, while leaving
# every prompt and the call order untouched -- the "same code without a crew"
# condition.
if os.environ.get("FORCE_DIRECT_API") == "1":
    CREWAI_AVAILABLE = False


def get_llm(agent: str = ""):
    """Return a CrewAI LLM instance backed by Anthropic, or None if unavailable. `agent` picks MODEL_<AGENT> if set."""
    if not CREWAI_AVAILABLE or LLM is None:
        return None

    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        return None

    from core.constants import (DEFAULT_MODEL, DEFAULT_TEMPERATURE, DEFAULT_MAX_TOKENS,
                                DESIGN_MAX_TOKENS, CREW_LLM_MAX_RETRIES, call_timeout_s,
                                model_for)
    chosen = model_for(agent) if agent else DEFAULT_MODEL

    model_str = chosen if chosen.startswith("anthropic/") else f"anthropic/{chosen}"
    kwargs = dict(
        model=model_str,
        api_key=api_key,
        # This is the only deadline crewai actually honours -- its own
        # max_execution_time raises on time and then blocks waiting for the
        # worker it abandoned. core.constants documents why, and why both
        # paths read the same per-agent value. Passing `agent` therefore
        # matters twice: it sets the timeout AND the token budget, so an
        # agent-less call gives the design agent the lighter budget of the
        # five others.
        timeout=call_timeout_s(agent),
        # Keep the SDK from multiplying that deadline by three.
        max_retries=CREW_LLM_MAX_RETRIES,
        max_tokens=DESIGN_MAX_TOKENS if agent == "design" else DEFAULT_MAX_TOKENS,
    )
    # Claude 5 models reject `temperature` (400 "deprecated for this model"), which made every
    # CrewAI call fail and silently fall back to the direct API.
    if "-5-" not in chosen:
        kwargs["temperature"] = DEFAULT_TEMPERATURE

    # No thinking or effort setting is passed, on purpose, and it cannot be.
    #
    # The current models think by default -- Sonnet 5.5 at effort `high` --
    # which costs output tokens and wall clock. The obvious response is to set
    # the depth explicitly and identically on both arms. Neither half of that
    # is available here:
    #
    #   effort    crewai 1.15.47's Anthropic provider has no notion of
    #             `output_config` at all, so the crew arm cannot express it.
    #   thinking  the provider validates it against
    #             `AnthropicThinkingConfig`, which is `type: "enabled" |
    #             "disabled"` plus `budget_tokens` -- the pre-4.6 shape. Every
    #             value it accepts is a 400 on Sonnet 5.5, where `disabled`
    #             and `budget_tokens` are both rejected and turning thinking
    #             off means `{"type": "between_tools"}`, which the validator
    #             refuses.
    #
    # So the only setting both arms can share is the model's own default, and
    # that is what both send: nothing. Setting it on the direct path alone
    # would buy a cheaper NOCREW and a confounded comparison.
    #
    # Worth recording as a result rather than a note: the framework's model
    # controls are two generations behind the API it calls, so an arm built on
    # it cannot reach knobs the direct path can.
    #
    # Re-checked in the installed source on the 1.15.47 upgrade, because the
    # upgrade was made partly in the hope that it would lift this: it does
    # not. `AnthropicThinkingConfig.type` is still `Literal['enabled',
    # 'disabled']`, `effort` appears nowhere in the provider, and neither
    # does `output_config`. So the symmetry argument above is unchanged, and
    # tests/test_thinking_symmetry.py keeps it enforced.
    try:
        return LLM(**kwargs)
    except Exception:
        return None
