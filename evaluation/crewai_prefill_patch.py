"""Make CrewAI's tool-using loop legal on current Claude models.

Status: inert on crewai >= 1.15.22
----------------------------------
The pipeline now pins crewai >= 1.15.47, where upstream has fixed this, so
``apply()`` checks the installed version and does nothing. It must: 1.15.22
changed ``handle_max_iterations_exceeded``'s signature (``formatted_answer``
and ``i18n`` are gone, ``verbose`` is new), so applying the 1.6.1 backport
there would break the call rather than fix it.

The module stays because the finding below is a result the paper reports, and
because it is what makes the pre-upgrade runs reproducible. Verified on
1.15.22, claude-sonnet-4-6, patch *not* applied: a one-agent crew with one tool
completed normally.

The finding
-----------
CrewAI 1.6.1 cannot run a tool-using agent against current Claude models at
all. Its ReAct loop appends the agent's own scratchpad -- thought, action and
the tool's observation -- as an **assistant** message and then calls the model
again immediately (``crewai/agents/crew_agent_executor.py:273``, and the same
shape at ``:334`` and ``lite_agent.py:556``). A request whose last message is
an assistant turn is an assistant *prefill*, and current Claude models refuse
it outright::

    400 invalid_request_error
    This model does not support assistant message prefill.
    The conversation must end with a user message.

The same bug sits in the recovery path: when an agent spends its whole
``max_iter`` budget without a Final Answer,
``agent_utils.handle_max_iterations_exceeded`` asks for its best answer in an
assistant turn as well.

This is why condition CREW never tripped over it: there, each of the six
agents is a crew of one with ``allow_delegation=False`` and no tools, so it
answers on the first pass and the loop never appends a scratchpad turn. It is
also why CREW_FULL could not produce a single artifact: a hierarchical manager
delegates, delegation is a tool call, and the first tool call ends the
conversation with an assistant turn. Two pilots died this way -- 363 s /
59 874 tokens / 8 calls, and 221 s / 38 482 tokens / 10 calls -- both having
produced nothing.

``AnthropicCompletion._format_messages_for_anthropic`` guards the *first*
message (it inserts a "Hello" user turn when the list starts with an assistant
or system message) but never the last, so nothing catches it before the wire.

The patch
---------
One hook, at the funnel every caller passes through: if the formatted message
list ends with an assistant turn, that turn's text is carried in the user turn
instead -- merged into the preceding user message when there is one, otherwise
emitted as its own user turn. The text goes out **verbatim**; only its role
changes. No prompt wording is added, no iteration budget, model, temperature or
framework version changes.

Re-roling rather than appending a "Please continue." turn is deliberate: the
ReAct scratchpad conventionally lives in the human turn anyway, and adding
words of our own would alter the prompt under test. CrewAI itself applies the
appending variant for Mistral and Ollama (``crewai/llm.py:1493-1505``); it
simply never added the Anthropic case for its native provider.

Why patch and not upgrade
-------------------------
Upstream fixed the recovery path in crewAIInc/crewAI PR #7450, "fix(agents):
request the forced final answer as a user turn", merged 2026-09-14 and shipped
in crewai 1.15.22. CREW and NOCREW have already run ten paired runs each on
1.6.1. Moving CREW_FULL nine minor versions forward would make the arms
incomparable -- the very confound this comparison exists to remove. So the
version stays fixed for every arm and the incompatibility is repaired in place.

The paper owes the reader both of these: that CREW_FULL ran with this patch,
and that CrewAI 1.6.1's tool loop is unusable on these models without it.
"""
from __future__ import annotations

from typing import Any


_FIXED_IN = (1, 15, 22)


def _needs_patch() -> bool:
    """True only on a crewai old enough to carry the bug.

    An unparseable version is treated as new enough: refusing to patch leaves a
    legible 400 at worst, while patching a changed signature breaks every run.
    """
    try:
        import crewai

        parts = tuple(int(p) for p in str(crewai.__version__).split(".")[:3])
    except Exception:  # noqa: BLE001
        return False
    return parts < _FIXED_IN


def apply() -> bool:
    """Install the hook where it is needed. Idempotent.

    Returns True if the hook is in place, False if the installed crewai already
    carries upstream's fix and nothing was changed.

    Correction, 29 Nov 2026 -- the mechanism cited in this module's docstring
    is misattributed, while the fix location happens to be right. Probed on a
    built pipeline, `agent.agent_executor` is
    `crewai.experimental.agent_executor.AgentExecutor`, not the
    `crewai/agents/crew_agent_executor.py` whose line numbers the docstring
    quotes. The experimental executor appends assistant messages of its own
    (its lines 1776, 3050, and `_append_message` defaulting to role
    "assistant" at 3093), so a trailing assistant turn can arise there too.
    Hooking the provider funnel rather than one caller is what keeps this
    patch valid despite the wrong diagnosis: every path into Anthropic goes
    through `_format_messages_for_anthropic`. The two observed 400s remain
    evidence that some caller produced a prefill on 1.6.1; which caller is no
    longer established. Re-derive before citing the mechanism in the paper.
    """
    if not _needs_patch():
        return False

    from crewai.llms.providers.anthropic import completion as anthropic_completion

    cls = anthropic_completion.AnthropicCompletion
    if getattr(cls, "_PREFILL_PATCHED", False):
        return True

    original = cls._format_messages_for_anthropic

    def _format_messages_for_anthropic(self, messages: Any):
        formatted, system_message = original(self, messages)

        # A trailing assistant turn is a prefill; these models reject it.
        while formatted and formatted[-1].get("role") == "assistant":
            carried = formatted.pop()
            text = carried.get("content")
            if not isinstance(text, str):
                # Structured content (tool_use blocks) is not scratchpad text;
                # putting it in a user turn would be a lie about who said it.
                formatted.append(carried)
                break
            if formatted and formatted[-1].get("role") == "user" \
                    and isinstance(formatted[-1].get("content"), str):
                formatted[-1] = {
                    "role": "user",
                    "content": f"{formatted[-1]['content']}\n\n{text}",
                }
            else:
                formatted.append({"role": "user", "content": text})

        return formatted, system_message

    cls._format_messages_for_anthropic = _format_messages_for_anthropic
    cls._PREFILL_PATCHED = True

    _patch_max_iterations()
    return True


def _patch_max_iterations() -> None:
    """Also apply upstream PR #7450 itself, so the recovery path is honest.

    Redundant once the funnel hook is in place, but it keeps the fix visible at
    the place upstream fixed it, and it is the exact change upstream made.
    """
    from crewai.utilities import agent_utils as au

    if getattr(au, "_PREFILL_PATCHED", False):
        return

    from crewai.agents.parser import AgentFinish

    def handle_max_iterations_exceeded(formatted_answer, printer, i18n,
                                       messages, llm, callbacks):
        printer.print(
            content="Maximum iterations reached. Requesting final answer.",
            color="yellow",
        )
        if formatted_answer and hasattr(formatted_answer, "text"):
            prompt = formatted_answer.text + f"\n{i18n.errors('force_final_answer')}"
        else:
            prompt = i18n.errors("force_final_answer")

        # The only change from upstream 1.6.1: role="user", not "assistant".
        messages.append(au.format_message_for_llm(prompt, role="user"))

        answer = llm.call(messages, callbacks=callbacks)
        if answer is None or answer == "":
            printer.print(content="Received None or empty response from LLM call.",
                          color="red")
            raise ValueError("Invalid response from LLM call - None or empty.")

        formatted = au.format_answer(answer=answer)
        if isinstance(formatted, AgentFinish):
            return formatted
        return AgentFinish(thought=formatted.thought,
                           output=formatted.text,
                           text=formatted.text)

    # Both call sites imported the name at import time, so rebinding it in
    # agent_utils alone would not reach them.
    au.handle_max_iterations_exceeded = handle_max_iterations_exceeded
    au._PREFILL_PATCHED = True

    import crewai.lite_agent as lite_agent
    from crewai.agents import crew_agent_executor
    for module in (crew_agent_executor, lite_agent):
        if hasattr(module, "handle_max_iterations_exceeded"):
            module.handle_max_iterations_exceeded = handle_max_iterations_exceeded
