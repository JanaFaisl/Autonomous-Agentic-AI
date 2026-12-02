# Runbook: spending credit on the CREWAI vs NOCREW sweep

Written 2 Dec 2026, before the first paid run on `claude-sonnet-5-5`. Every
figure here was measured offline, with no paid call.

## Where the results live, and how they survive

Run outputs go under `evaluation/runs_<name>/<ARM>/run_<n>/project_<id>/` and
are **tracked by git** — the 258 files of the previous sweep are committed, so
a new sweep is durable the moment it is committed. Nothing of value is written
to a temporary directory.

Each run directory holds:

| file | what it is |
|---|---|
`requirements.json` … `support_package.json` | the six artifacts |
`metrics.json` | latency per agent, completion, errors, and the provenance block: `default_model`, `temperature_sent`, `crewai_version`, `schema_enforced` |
`usage.json` | the HTTP probe's token counts, `calls`, and `count_tokens_calls` |
`trace.jsonl`, `trace_counts.json` | what happened inside the run (set `CREW_TRACE=1`) |

**Commit as soon as a sweep finishes**, before any further code change:

```bash
git add evaluation/runs_sonnet55 && git commit -m "Sweep on sonnet-5-5"
```

A push is off-machine durability and needs a decision of its own; the
repository has unpushed history already.

## Order of spend, cheapest first

1. **`venv/bin/python3 -m evaluation.schema_probe --online`** — a handful of
   tiny calls. It asks the API whether each of the six schemas is accepted.
   Offline it already says `design` is over both limits the earlier refusals
   named (40 optional against 36, 33 unions against 29), and the arm now acts
   on that before the request. This confirms the other five against the live
   model and costs almost nothing.

2. **One NOCREW run, one project** — about $0.35 by the stored figures.

   ```bash
   venv/bin/python3 -m evaluation.crew_vs_direct --arms NOCREW --repeats 1 --projects 1 --out evaluation/runs_sonnet55
   ```

   Read `metrics.json`: `completed: true`, six artifacts, and
   `schema_enforced` showing five `true` and `emit_design: false`.

3. **One CREWAI run, one project** — about $2.15, the first paid exercise of
   crewai 1.15.47 and of the instructor patch.

   ```bash
   venv/bin/python3 -m evaluation.crew_vs_direct --arms CREWAI --repeats 1 --projects 1 --out evaluation/runs_sonnet55
   ```

   Check `usage.json` for `count_tokens_calls > 0` (the 1.15.47 preflight) and
   `metrics.json` for `crews.kickoffs` and the gate's verdict.

4. **The sweep.** `--repeats 2` over five projects, both arms:

   ```bash
   venv/bin/python3 -m evaluation.crew_vs_direct --repeats 2 --out evaluation/runs_sonnet55
   ```

   Cost from the stored runs at sonnet-5-5 prices: CREWAI $2.14/run and
   NOCREW $0.33/run, so ten of each is about **$25**. That is a floor, not a
   ceiling: the figures were measured with thinking off, and these models
   think by default.

A run already marked `completed` is skipped, so an interrupted sweep resumes
without paying twice. The directory refuses runs from another model or another
crewai version unless `--allow-mixed-models` is passed; use a fresh `--out`
instead.

## Why the output directory must be new

The four stored CREWAI runs are `claude-sonnet-4-5` on crewai 1.15.22, from
before the gold-reference fix, before the instructor patch and before the
agents were made single-pass. They are not one dataset with anything measured
now, and the guard enforces that.

## What was fixed before spending, and what it would have cost

| | |
|---|---|
`EVAL_MODEL` pinned a retired model | every call would have failed |
forced `tool_choice` in CrewAI's repair path | a 400 whenever an output failed validation — the repair loop losing the artifact it exists to save |
the design schema over the API's limits | a 400 on the most expensive artifact, 45% of a run, on every run |
the token probe blind to the async transport | token figures silently short |
two agents repairing their own output in the direct arms only | the measured defect gap was partly our own asymmetry |

## What is still unknown, and cannot be known without spending

Everything above was checked against a local stand-in for the API. Five
things only a paid call can settle, which is why step 1 exists:

1. Whether the live API accepts `output_config` for the five schemas that fit.
   The stand-in accepts anything.
2. Whether the model's real output parses. The stand-in always returns valid
   JSON; a model can return prose, or JSON cut off at `max_tokens`.
3. What the ceilings look like under default thinking. The worst stored task
   is `database_schema` at 390s against a 600s agent ceiling -- 1.54x of
   headroom, and these models think by default, which pushes the same way.
4. Whether the instructor repair path works on a paid call. The patch was
   verified offline only.
5. Rate limits and overloaded errors, which no offline check can produce.

## After the sweep

```bash
venv/bin/python3 -m evaluation.quality_eval --runs evaluation/runs_sonnet55
venv/bin/python3 -m evaluation.report --runs-dir evaluation/runs_sonnet55
# --condition is the path down to the project_* directories, so it carries
# the repeat: CREWAI/run_1, not CREWAI. Tested -- `--condition CREWAI` exits
# with "contains no project_* directories".
venv/bin/python3 -m evaluation.sbr_harness --condition CREWAI/run_1 --runs-dir evaluation/runs_sonnet55
venv/bin/python3 -m evaluation.sbr_harness --condition CREWAI/run_2 --runs-dir evaluation/runs_sonnet55
venv/bin/python3 -m evaluation.sbr_harness --condition NOCREW/run_1 --runs-dir evaluation/runs_sonnet55
venv/bin/python3 -m evaluation.sbr_harness --condition NOCREW/run_2 --runs-dir evaluation/runs_sonnet55
```

The blind judge (`evaluation/blind_judge.py`) is the quality measure with the
most weight and it costs model calls of its own; budget for it separately.
