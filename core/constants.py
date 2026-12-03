import os

# Model configuration
DEFAULT_MODEL = os.getenv("DEFAULT_MODEL", "claude-sonnet-5-5")


def model_for(agent: str) -> str:
    """Model for one agent: MODEL_<AGENT> (e.g. MODEL_DESIGN) if set, else DEFAULT_MODEL."""
    return os.getenv(f"MODEL_{agent.upper()}") or DEFAULT_MODEL
DEFAULT_TEMPERATURE = 0.2
# CrewAI's native Anthropic provider defaults max_tokens to 4096 if unset, which truncates
# verbose agents (e.g. Design: 4-6 screens x 8-12 components) mid-JSON and fails Pydantic validation.
# Truncation point scales linearly with this value (confirmed: 4096->line 304, 8192->line 582),
# so it must comfortably exceed the largest schema (Design). The configured model supports far
# more than this (check via GET /v1/models/{model} -> max_tokens), so headroom here is cheap.
DEFAULT_MAX_TOKENS = 16000
# Design output is by far the longest; a 16000-token cap cut the JSON mid-list ("EOF while parsing a list").
#
# NOT the value the evaluation harnesses run at. `evaluation/interleaved_runner`
# sets this attribute to `EVAL_DESIGN_MAX_TOKENS` (default 16000) when it is
# imported, and `evaluation/crew_vs_direct` imports that module for its run
# functions -- so every stored sweep ran design at 16000 on both paths, which is
# what the paper documents and what `metrics.json` records per run. 32000 is the
# app's value, and the override is deliberate: raising it for a new sweep makes
# those runs incomparable with the stored ones, so it belongs to a fresh
# directory (see runs_sonnet55_d32, taken with EVAL_DESIGN_MAX_TOKENS=32000).
#
# Read the effective value from a run's `metrics.json`, or from the header
# `crew_vs_direct` prints before it spends anything. Do not read it from here.
DESIGN_MAX_TOKENS = 32000
MAX_RETRIES = 2
MAX_EXECUTION_TIME = 180
# Design routinely runs ~400s at 8192 output tokens (see README); DEFAULT_MAX_TOKENS above is
# now ~2x that, so give it a matching execution budget instead of the shared, lighter-agent one.
DESIGN_MAX_EXECUTION_TIME = 650
MAX_ITERATIONS = 1

# Ceilings for the orchestrated FULL arm only. The lean arms keep the two
# above, so nothing about CREW or the direct path changes.
#
# They exist because the chain was inverted. An agent's ceiling has to be
# larger than one call's timeout, or the ceiling fires before a single call
# can finish; the full arm ran with MAX_EXECUTION_TIME=180 against
# CALL_TIMEOUT_S=240, so the specialists could not complete one call inside
# their own limit. The instrumented run shows exactly that: the Requirements
# Analyst and the Database Agent each raised "execution timed out" (at 197.9 s
# and 558.0 s) and the manager had to recover from both. Design did not
# recover -- it spent 1060.8 s against a 650 s ceiling and failed the task,
# which is what ended the run.
#
# The order that has to hold, per agent:
#     call timeout  <  agent ceiling  <  manager ceiling  <  wall clock
#       240              600              2000              3600
#       650 (design)     1400
#
# Design is given room for two full generations rather than one, because under
# the manager it also reads upstream artifacts, checks contrast and validates
# -- work the direct path's 650 s never had to cover.
FULL_MAX_EXECUTION_TIME = 600
FULL_DESIGN_MAX_EXECUTION_TIME = 1400

# Read timeout for ONE Messages API call, in seconds, on either path.
#
# History: the direct call sites once hard-coded 90 s, which was survivable
# only while they also ran at a quarter of the token budget; once both paths
# were equalised at 16000 max_tokens, a long generation hit the 90 s ceiling
# and the agent "failed" for a reason that had nothing to do with the crew.
# Both paths have waited the same ever since, and still do -- that
# equalisation is what the comparison needs and it is preserved below.
#
# What changed: the shared value was a flat 600 s, longer than
# MAX_EXECUTION_TIME (180 s). That is the wrong way round, because crewai's
# agent ceiling did not abort an in-flight call. In crewai 1.15.22,
# ``agent/core.py:946`` raises TimeoutError at the ceiling and then blocks in
# ``ThreadPoolExecutor.__exit__`` -> ``shutdown(wait=True)``, waiting for the
# very worker it just abandoned: ``future.cancel()`` is a no-op once a thread
# is RUNNING, and Python cannot kill a running thread. Upstream PRs #9324 and
# #9329 replace the context manager with ``shutdown(wait=False,
# cancel_futures=True)``. One CREW_FULL pilot spent 113 minutes blocked on a
# single stalled read and produced nothing.
#
# FIXED UPSTREAM as of crewai 1.15.47, verified in the installed source:
# ``agent/core.py`` now ends that block with
#
#     finally:
#         executor.shutdown(wait=False, cancel_futures=True)
#
# under a comment saying a context manager would block until a timed-out
# worker returns. So the agent ceiling binds now, and this HTTP timeout is no
# longer the only deadline that does.
#
# The values below are deliberately left as they are. They were measured and
# the arms are equalised on them, and the ordering that compensated for the
# old bug is harmless now rather than wrong: a ceiling that binds earlier than
# the HTTP timeout simply ends a run sooner. Changing them is a treatment
# change and wants its own measurement, not a tidy-up ride on a version bump.
#
# One other thing the 1.15.47 upgrade changes, recorded here because it lands
# on wall clock and the ceilings above are wall-clock ceilings. `Agent`'s
# `respect_context_window` defaults to True in both versions, so before every
# model call the framework runs a preflight context-window check. In 1.15.22
# the Anthropic provider answered it locally, four characters to a token. In
# 1.15.47 the provider overrides `get_input_tokens_count` and asks the API --
# a real round trip to ``/v1/messages/count_tokens`` ahead of each call, and
# on CREW_FULL a second one per tool result (`use_better_compaction`, also
# new and also on by default). Anthropic does not bill count_tokens, so the
# money and the token totals are untouched; the latency is not, and it falls
# on the crew arms only, since NOCREW never enters this code. That is the
# framework's own overhead rather than a confound -- it is what the treatment
# is -- but it has to be reported rather than left inside a latency gap, so
# evaluation/usage_probe.py counts those round trips separately as
# `count_tokens_calls`, outside `calls` and outside every token field.
CALL_TIMEOUT_S = 240
# Design routinely runs ~400 s at a 32000-token budget, so the shared cut-off
# would abort legitimate work rather than a stall. Applied on both paths.
DESIGN_CALL_TIMEOUT_S = 650


def call_timeout_s(agent: str = "") -> int:
    """Read timeout for one call by ``agent``; identical on both paths."""
    return DESIGN_CALL_TIMEOUT_S if agent == "design" else CALL_TIMEOUT_S


# The name the direct call sites already import. Same value, same meaning.
DIRECT_TIMEOUT_S = CALL_TIMEOUT_S

# The B0 baseline's own read timeout, and deliberately the largest of the
# three. B0 is ONE call asked to produce all six artifacts, so it is not
# comparable to a per-agent call: the slowest stored B0 run took 243.4 s
# against a non-design per-agent maximum of 109.0 s. Giving it CALL_TIMEOUT_S
# would cut off a generation that is long because the condition is defined
# that way, not because anything stalled.
#
# It is named here because `run_baseline` hard-coded 600 while
# crew_vs_direct's header claimed the read timeout "now come[s] from
# core.constants on both paths" -- true of the agents, not of the baseline.
# Same number as before, so no stored run is affected; the claim is now true.
BASELINE_TIMEOUT_S = 600

# Attempts the Anthropic SDK makes per call inside the orchestrated path.
# CrewAI leaves the SDK default of 2 retries, i.e. 3 attempts, which
# multiplied the only binding deadline by three -- 600 s x 3 = 30 minutes of
# silence per stalled call, which is how the pilot above reached 113 minutes
# across seven agents. Zero also stops the crew arm from quietly getting three
# HTTP attempts where each direct call site gets one, so it removes an
# advantage as well as a hang. Genuine errors are still retried one level up,
# by crewai's own ``max_retry_limit`` (default 2).
CREW_LLM_MAX_RETRIES = 0

# Hard wall-clock cap on a single crew kickoff, in seconds. Belt to the
# braces above: every per-call deadline is finite now, but the ceilings
# compose across seven agents, and a library whose own guard provably does not
# bind has not earned the benefit of the doubt. The completed CREW_FULL
# reference run took 1115 s, so this leaves better than 2x headroom.
# Raised from 2400 on measurement, not preference. The run that finally stayed
# inside it ended at 1638 s with design failing early; giving design its real
# budget pushes the chain past 2400, and a backstop that fires during ordinary
# work hides the cost figure this arm exists to produce.
# Overridable from the environment, because a measuring run and a sweep want
# different things from it. With design at 1400 s and the other five at 600 s,
# six tasks can legitimately exceed 3600 -- and a backstop that fires during
# ordinary work reports a cap instead of a cost. Set CREW_WALL_CLOCK_S higher
# for a run whose purpose is to learn the uncapped figure, then leave the
# default for sweeps.
CREW_RUN_WALL_CLOCK_S = int(os.getenv("CREW_WALL_CLOCK_S") or 3600)

# ---------------------------------------------------------------------------
# Hierarchical manager
# ---------------------------------------------------------------------------
# These exist because of what `crewai/crew.py:1727` does:
#
#     def _get_agent_to_use(self, task):
#         if self.process == Process.hierarchical:
#             return self.manager_agent      # task.agent is ignored
#         return task.agent
#
# Under Process.hierarchical the manager executes EVERY task; the six
# specialists only run when it delegates to them. So MAX_EXECUTION_TIME and
# max_iter above govern agents that never execute a task in that arm, and the
# agent that does execute was the one CrewAI creates for us from `manager_llm`
# -- measured at max_iter=25 and max_execution_time=None, i.e. no ceiling at
# all. That, not the timeout defect alone, is why a CREW_FULL pilot ran 113
# minutes and why the next one spent 826k tokens on two of six artifacts.
# Supplying our own `manager_agent` is the only way to put a limit where the
# work actually happens.
MANAGER_MAX_ITER = 12
# The manager delegates, waits for a specialist (ceiling 180 s, or 650 s for
# design) and then composes the answer, so its own ceiling has to exceed the
# longest specialist it waits on, with room for one retry.
# Above design's ceiling, because the manager waits on the specialist it
# delegated to: a manager that times out first turns a slow specialist into a
# failed task. 900 was below design's new 1400.
MANAGER_MAX_EXECUTION_TIME = 2000
# Deliberately NOT set: `max_rpm` throttles by sleeping, and the sleep lands
# inside the latency this study reports. A rate cap would buy cost safety by
# corrupting the latency comparison between arms. The call budget above and
# CREW_RUN_WALL_CLOCK_S bound the runaway without touching the clock.
MANAGER_MAX_RPM = None

# ---------------------------------------------------------------------------
# Crew memory
# ---------------------------------------------------------------------------
# Memory is available now, and the two reasons it was off are both addressed
# rather than waved away.
#
# 1. The vendor. `Crew(memory=True)` needs an embedder and CrewAI's default is
#    `{"provider": "openai"}`, which would put a second vendor inside a study
#    that holds the model fixed -- and would have worked silently, because
#    OPENAI_API_KEY is in the environment. `onnx` is ChromaDB's ONNX MiniLM,
#    which runs locally through onnxruntime (already installed), needs no API
#    key and makes no network call. Verified: build_embedder({"provider":
#    "onnx"}) returns ONNXMiniLM_L6_V2.
#
# 2. Isolation. Memory is written to `$CREWAI_STORAGE_DIR/memory` when that
#    variable is set, and to a shared platform data directory when it is not
#    (crewai/memory/storage/lancedb_storage.py:69-75). Left alone, every run
#    on the machine would read and write one store, so run 2 would see run 1's
#    memories and ten repeats would stop being ten independent samples. The
#    pipeline therefore points CREWAI_STORAGE_DIR at a fresh directory per
#    run and restores it afterwards, so a run can only ever see its own.
MEMORY_EMBEDDER = {"provider": "onnx"}
# Off unless a caller asks. Turning it on changes what an arm is, so it is
# never implicit.
MEMORY_DEFAULT = False


def direct_call_kwargs(agent: str = "") -> dict:
    """Generation parameters for a direct Messages API call.

    The orchestrated path takes these from ``get_llm()``. The direct fallback
    used to hard-code smaller budgets (4096 or 8192 against 16000) and sent no
    temperature at all, so an agent that degraded silently changed its own
    generation settings as well as losing its role. Serving both paths from
    here keeps them identical, which is also what makes a crew / no-crew
    comparison measure the crew rather than the token budget.
    """
    model = model_for(agent) if agent else DEFAULT_MODEL
    kwargs = {"max_tokens": DESIGN_MAX_TOKENS if agent == "design" else DEFAULT_MAX_TOKENS}
    # Claude 5 models reject `temperature`; mirror get_llm()'s rule.
    if "-5-" not in model:
        kwargs["temperature"] = DEFAULT_TEMPERATURE
    return kwargs

# Retry configuration
EXPONENTIAL_BACKOFF_BASE = 1.5

# Error messages
ERROR_NO_API_KEY = "Anthropic API key not found"
ERROR_PARSE_JSON = "Could not parse JSON"

# Solutions
SOLUTION_ADD_API_KEY = "Add ANTHROPIC_API_KEY to your .env file"
SOLUTION_RETRY = "Please try again or check the agent configuration."

# UI messages
MSG_RETRYING = "Retrying…"
MSG_CONNECTION_ISSUE = "⚠️ Connection issue detected. Retrying in {wait_time}s…"

# CrewAI thought patterns to strip from output
THOUGHT_PATTERNS = [
    r'^I\s+now\s+can\s+give',
    r'^I\s+can\s+give',
    r'^Now\s+I\s+can',
    r'^I\s+will\s+now',
    r'great\s+answer',
    r'let\s+me\s+think',
    r'^I\s+think',
    r'^Let\s+me',
    r'^I\s+now',
    r'can\s+give\s+a\s+great',
]

THOUGHT_INDICATORS = [
    'i now can give',
    'i can give',
    'great answer',
    'now i can',
    'let me think',
]
