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

## Step 0: read the header the driver prints, every time

**Cost of skipping this on 14 Dec 2026: $4.50 and a sweep that measured the
wrong thing.** Six runs were launched to measure completion at a 32000-token
design budget and ran at 16000, because the pre-flight read
`core/constants.DESIGN_MAX_TOKENS` (32000) instead of the effective value. The
comment above that constant says in as many words that it is *not* what the
harnesses run at, and the driver printed the real value before spending a cent.

`evaluation/interleaved_runner` rebinds the design budget from
`EVAL_DESIGN_MAX_TOKENS` at import, default **16000**, and `crew_vs_direct`
imports it. So:

| question | where the answer is | where it is **not** |
|---|---|---|
| what budget will this run use? | the driver's header, or a finished run's `metrics.json` | `core/constants.py` |
| what model? | the same header | `.env`, your memory of the last sweep |

The header looks like this, and is printed before the first call:

```
model      claude-sonnet-5-5  (T=API default (model rejects temperature), max_tokens 16000 and 32000 for design, on BOTH paths)
```

Read all four things in it: the model, the default cap, **the design cap**, and
that it says `on BOTH paths`. If the design cap is not what you intended, kill
the run -- the first project costs about $2.30 and takes six to fourteen
minutes, so there is time.

To check without launching anything:

```bash
EVAL_DESIGN_MAX_TOKENS=32000 venv/bin/python3 -c "import evaluation.interleaved_runner, core.constants as k; print(k.DESIGN_MAX_TOKENS)"
```

The import is what matters: reading the constant without it gives the app's
value, which is the mistake this step exists to prevent.

**A sweep at 32000 must export the variable in the same command**, because a
directory refuses mixed budgets and the guard only notices afterwards:

```bash
EVAL_DESIGN_MAX_TOKENS=32000 venv/bin/python3 -m evaluation.crew_vs_direct --arms CREWAI --repeats 1 --projects 1 2 3 4 5 6 --out evaluation/runs_<name>
```

## Order of spend, cheapest first

1. **`venv/bin/python3 -m evaluation.schema_probe --online`** — a handful of
   tiny calls. It asks the API whether each of the six schemas is accepted.
   Offline it already says `design` is over both limits the earlier refusals
   named -- and the limit has since tightened: the probe read 36 optional in
   December and reads **24** now, against the design schema's 40. The arm now acts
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

## After the sweep, before the quality measures: read `stop_reasons`

`completed: true` is not the same as "nothing was cut". `usage.json` carries
`stop_reasons` and `max_output_tokens`, and those are what say whether a run
finished or merely survived:

```bash
venv/bin/python3 - <<'EOF'
import json, pathlib
for u in sorted(pathlib.Path("evaluation/runs_<name>").rglob("usage.json")):
    j = json.loads(u.read_text())
    cut = j.get("stop_reasons", {}).get("max_tokens", 0)
    print(f"{u.parent.name:12s} max_tokens stops={cut:3d}  peak={j.get('max_output_tokens')}")
EOF
```

Any `max_tokens` stop means an artifact was truncated; that is how four of the
five CREWAI failures happened, and the character offset in the JSON error was
the only thing anyone read for eleven days. A peak output equal to the cap is a
run that was cut whether or not its JSON happened to parse. Measured at 32000
on 14 Dec 2026: zero stops in 986 calls, peaks from 8,618 to 18,919 -- so four
of six runs cleared 16,000 and would have been cut by the old cap.

Cost measured the same day, CREWAI at 32000: **$2.30 per run** over six runs
($0.92 to $3.38), 56 minutes for six runs serially.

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
