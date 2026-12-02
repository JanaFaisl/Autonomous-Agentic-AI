"""Make CrewAI's output-repair path legal on current Claude models.

Status: active. Applied wherever a crew is built -- ``UnifiedCrewPipeline``
for the app and the CREW/CREW_FULL/CREWAI arms, and again from
``evaluation.crew_vs_direct.set_arm`` so the sweep's configuration is
visible in one place. ``apply()`` is idempotent, so applying twice is free.

The finding
-----------
A CrewAI ``Task`` with ``output_json=Model`` does not fail when the agent's
text does not validate: it repairs it. ``Task._export_output`` calls
``convert_to_model`` -> ``handle_partial_json`` -> ``convert_with_instructions``
-> ``InternalInstructor.to_pydantic``, which asks the model again through the
``instructor`` package. For an Anthropic model ``instructor.from_provider``
defaults to ``Mode.ANTHROPIC_TOOLS``, which declares a tool named after the
Pydantic class and **forces** it::

    "tools":       [{"name": "RequirementsOutputModel", ...}]
    "tool_choice": {"type": "tool", "name": "RequirementsOutputModel"}

Forced ``tool_choice`` is removed on every model this project runs -- Sonnet
5.5, Opus 5.5 and the Fable line all answer it with a 400. It is the same
field, and the same removal, that `core/direct_mode.py` migrated the NOCREW
arm away from; this is the crew side of the identical problem, reached by a
dependency rather than by our own code.

So on a current model CrewAI's repair path is dead: a task whose first output
fails validation loses its artifact, which is precisely the case the repair
path exists to rescue. Nothing in the run says why -- the artifact is simply
absent.

Measured, 2 Dec 2026, one CREWAI run against a local stand-in for the API
(project 1, crewai 1.15.47, claude-sonnet-5-5): 54 model calls, of which **27
carried a forced tool_choice**, nine each for RequirementsOutputModel,
DesignOutputModel and CyclePlanOutputModel. The stand-in answers with a
minimal instance of the requested schema, which fails validation, so that
count is an upper bound on how often a real model would trip it -- but it is
not zero, and `project_2` in the stored sweep made 341 model calls against
19-22 for `project_4` and `project_5`, which is what a repair loop looks like.

The patch
---------
``instructor`` exposes ``Mode.ANTHROPIC_JSON``, which asks for the same schema
as JSON and sends no ``tool_choice`` at all. ``instructor.from_provider``
accepts ``mode=``. CrewAI passes none and exposes none, so the repair path
cannot be configured -- only patched. The hook sits at ``from_provider`` and
sets the mode only when the caller left it unset and the provider is
Anthropic; every other provider and any explicit mode passes through
untouched.

What it does not change: no prompt wording, no schema, no model, no
iteration budget, no timeout, and nothing on the direct path. The artifact
demanded is the same artifact, by the same schema. Verified on the same
stubbed CREWAI run with the hook installed: forced ``tool_choice`` 27 -> 0,
model calls 54 -> 54, tokens unchanged, 6/6 artifacts either way.
"""
from __future__ import annotations

from typing import Any

_ANTHROPIC_PREFIXES = ("anthropic/", "anthropic.", "claude-")


def _is_anthropic(model: Any) -> bool:
    """Whether `model` names an Anthropic model, as from_provider spells it."""
    if not isinstance(model, str):
        return False
    lowered = model.lower()
    return any(lowered.startswith(p) for p in _ANTHROPIC_PREFIXES)


def apply() -> bool:
    """Install the hook. Idempotent. False if instructor is not importable.

    False means the repair path cannot be reached either, since it is
    ``instructor`` that implements it -- so a False here is not a silent
    failure, it is the absence of the thing being patched.
    """
    try:
        import instructor
    except Exception:  # noqa: BLE001 -- an optional dependency must not fail a run
        return False

    if getattr(instructor.from_provider, "_JSON_MODE_PATCHED", False):
        return True

    original = instructor.from_provider

    def from_provider(model: Any, *args: Any, **kwargs: Any):
        # Only when the caller expressed no preference: an explicit mode is
        # someone's decision and this hook is not entitled to overrule it.
        if kwargs.get("mode") is None and _is_anthropic(model):
            kwargs["mode"] = instructor.Mode.ANTHROPIC_JSON
        return original(model, *args, **kwargs)

    from_provider._JSON_MODE_PATCHED = True       # type: ignore[attr-defined]
    from_provider._ORIGINAL = original           # type: ignore[attr-defined]
    instructor.from_provider = from_provider      # type: ignore[assignment]

    # crewai imports `instructor` inside the function that calls it, so
    # patching the module attribute is what matters. The module object is
    # rebound as well, in case a future version binds the symbol at import.
    try:
        import crewai.utilities.internal_instructor as internal
        if getattr(internal, "instructor", None) is not None:
            internal.instructor.from_provider = from_provider
    except Exception:  # noqa: BLE001
        pass

    return True
