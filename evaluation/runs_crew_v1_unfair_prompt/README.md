# Round 1 — kept as evidence, not as a result

These 20 runs are NOT a fair crew / no-crew comparison and their numbers must
not be cited as one. Two things differed between the arms that are not the
crew:

1. **HTTP read timeout.** The direct call sites waited 90 s; `get_llm()` gives
   the crew 600 s. With both paths equalised at 16000 `max_tokens`, two NOCREW
   runs (repeat 2 / project 1 and project 5) lost the Database agent to
   `Read timed out`, which is why NOCREW's completion rate reads 0.80.
2. **The Design agent's prompt.** The crew received the full 5218-character
   design brief; the direct fallback sent its own compact prompt ordering
   "screens: exactly 4 items" and naming no JSON fields. Hence NOCREW produced
   exactly 4 screens in all 10 runs against the crew's 5-9, and named the field
   `screen_name` instead of `name`, which zeroed `req_has_screen` on 3 runs.

Both are fixed in `core/constants.py` (`DIRECT_TIMEOUT_S`) and
`agents/design_agent.py` (`_direct_design_fallback` now calls
`_build_task_prompt`). Round 2 lives in `runs_crew_vs_direct`.

What this round does establish, and round 2 cannot: the shipped fallback path
was a degraded path, not an equivalent one.
