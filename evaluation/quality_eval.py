"""The five-metric scorer: performance, cost, and three views of quality.

Why these five
--------------
Completion and build success are at their ceiling in every condition the paper
reports, so they cannot separate anything. These five can:

1. PERFORMANCE   completion rate and wall-clock latency, per stage and total.
2. COST          tokens actually billed, from the transport probe
                 (``usage.json``) or, for the older runs, whatever the harness
                 happened to save.
3. QUALITY-A     deterministic structure and consistency checks. Free, exact,
                 reproducible, and gradual rather than pass/fail.
4. QUALITY-B     recall against a hand-written reference specification
                 (``gold/gold_reference.json``), which is the only measure here
                 that knows what the project *should* contain.
5. QUALITY-C     a blind LLM judge. Not run here; see ``--judge-input``, which
                 writes the anonymised, shuffled pairs it needs.

Usage
-----
    python3 evaluation/quality_eval.py --runs evaluation/runs_crew_vs_direct
    python3 evaluation/quality_eval.py --runs evaluation/runs --json out.json
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.traceability import build_trace_matrix  # noqa: E402

GOLD_PATH = ROOT / "evaluation" / "gold" / "gold_reference.json"

#: Markers of an explicit trigger/outcome structure in an acceptance
#: criterion. This detects structure, which is a precondition for a criterion
#: being checkable -- not testability itself: "Users can register with email and
#: password" is testable in principle and scores zero here, while a
#: Given/When/Then line always scores one. Read it as a style-sensitive proxy.
_TESTABLE_HINTS = (
    "when", "then", "given", "if ", "must", "should", "within", "after",
    "before", "displays", "shows", "returns", "redirects", "receives",
    "cannot", "only", "at least", "at most", "equal",
)
#: Words that make a non-functional requirement unmeasurable.
_VAGUE = ("fast", "easy", "simple", "intuitive", "user-friendly", "modern",
          "scalable", "robust", "secure", "reliable", "efficient", "good")


# ---------------------------------------------------------------------------
# loading
# ---------------------------------------------------------------------------

def _read(path: Path) -> Optional[Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def iter_runs(runs_dir: Path) -> Iterable[Dict[str, Any]]:
    """Yield one record per saved run, whatever directory depth it sits at.

    Handles both layouts in the repository: ``<cond>/project_N`` (the paper's
    original runs) and ``<cond>/run_R/project_N`` (every sweep since).
    """
    for metrics_path in sorted(runs_dir.rglob("metrics.json")):
        run = metrics_path.parent
        metrics = _read(metrics_path)
        if not isinstance(metrics, dict):
            continue
        rel = run.relative_to(runs_dir).parts
        condition = rel[0]
        repeat = next((p for p in rel if p.startswith("run_")), "run_1")
        requirements = _read(run / "requirements.json")
        schema = _read(run / "database_schema.json")
        if isinstance(requirements, dict) and not isinstance(
                requirements.get("database_schema"), dict) and isinstance(schema, dict):
            # The trace layer reads the schema out of the requirements object;
            # conditions that save it only as its own file would otherwise score
            # zero tables. Merging here is what makes the layer comparable
            # across conditions.
            requirements = dict(requirements)
            requirements["database_schema"] = schema
        yield {
            "condition": condition,
            "repeat": repeat,
            "project_id": metrics.get("project_id"),
            "dir": run,
            "metrics": metrics,
            "usage": _read(run / "usage.json"),
            "requirements": requirements,
            "schema": schema,
            "design": _read(run / "design.json"),
            "plan": _read(run / "cycle_plan.json"),
        }


# ---------------------------------------------------------------------------
# 1. performance
# ---------------------------------------------------------------------------

def performance(run: Dict[str, Any]) -> Dict[str, Any]:
    metrics = run["metrics"]
    return {
        "completed": bool(metrics.get("completed")),
        "total_latency_s": metrics.get("total_latency_s") or 0.0,
        "stages": dict(metrics.get("latency_s") or {}),
    }


# ---------------------------------------------------------------------------
# 2. cost
# ---------------------------------------------------------------------------

def cost(run: Dict[str, Any]) -> Dict[str, Any]:
    """Tokens for this run, with the source named so partial data is visible."""
    usage = run["usage"]
    if isinstance(usage, dict) and usage.get("total_tokens"):
        return {"source": "probe", "calls": usage.get("calls", 0),
                "input_tokens": usage.get("input_tokens", 0),
                "output_tokens": usage.get("output_tokens", 0),
                "total_tokens": usage.get("total_tokens", 0)}

    # Legacy runs: the harness stored whatever the path exposed, in `fallbacks`.
    legacy = run["metrics"].get("fallbacks") or {}
    inp = legacy.get("input_tokens", legacy.get("prompt_tokens", 0)) or 0
    out = legacy.get("output_tokens", legacy.get("completion_tokens", 0)) or 0
    total = legacy.get("total_tokens", 0) or (inp + out)
    if total:
        return {"source": "legacy", "calls": legacy.get("successful_requests", 0),
                "input_tokens": inp, "output_tokens": out, "total_tokens": total}
    return {"source": "none", "calls": 0, "input_tokens": 0,
            "output_tokens": 0, "total_tokens": 0}


# ---------------------------------------------------------------------------
# 3. deterministic quality
# ---------------------------------------------------------------------------

def _features(requirements: Any) -> List[Dict[str, Any]]:
    if not isinstance(requirements, dict):
        return []
    return [f for f in (requirements.get("features") or []) if isinstance(f, dict)]


def _ratio(hits: int, total: int) -> Optional[float]:
    return round(hits / total, 4) if total else None


def deterministic_quality(run: Dict[str, Any]) -> Dict[str, Any]:
    """Structure and cross-artifact consistency. No model, no API, no humans."""
    requirements, schema = run["requirements"], run["schema"]
    design, plan = run["design"], run["plan"]
    features = _features(requirements)
    scores: Dict[str, Optional[float]] = {}

    # (a) field completeness of every feature
    required_fields = ("id", "name", "description", "priority",
                       "user_stories", "acceptance_criteria")
    if features:
        present = sum(
            sum(1 for k in required_fields if f.get(k)) for f in features)
        scores["feature_fields"] = _ratio(present, len(features) * len(required_fields))

    # (b) traceability: every requirement reaches a screen, a table, a task
    matrix = build_trace_matrix(requirements, design, plan) if features else None
    if matrix and matrix["features"]:
        rows = matrix["features"]
        scores["req_has_screen"] = _ratio(sum(bool(r["screens"]) for r in rows), len(rows))
        scores["req_has_table"] = _ratio(sum(bool(r["tables"]) for r in rows), len(rows))
        scores["req_has_task"] = _ratio(sum(bool(r["tasks"]) for r in rows), len(rows))
        artifacts = (len((design or {}).get("screens") or [])
                     + len(((requirements or {}).get("database_schema") or {}).get("tables") or [])
                     + len((plan or {}).get("tasks") or []))
        orphans = sum(len(v) for v in matrix["orphans"].values())
        if artifacts:
            scores["not_orphaned"] = _ratio(artifacts - orphans, artifacts)

    # (c) foreign-key integrity: to_table, fk and ref must all resolve
    tables = [t for t in ((schema or {}).get("tables") or []) if isinstance(t, dict)]
    names = {str(t.get("name", "")).lower() for t in tables}
    cols = {str(t.get("name", "")).lower():
            {str(c.get("name", "")).lower() for c in (t.get("columns") or [])
             if isinstance(c, dict)}
            for t in tables}
    checks = ok = structured = declared = 0
    for table in tables:
        for rel in (table.get("relationships") or []):
            declared += 1
            if not isinstance(rel, dict):
                # The single-prompt schema declares relationships as prose
                # strings, which no checker can resolve. That is a quality
                # difference in its own right, so it is reported rather than
                # silently skipped.
                continue
            structured += 1
            target = str(rel.get("to_table", "")).lower()
            fk, ref = str(rel.get("fk", "")).lower(), str(rel.get("ref", "")).lower()
            for condition in (
                target in names,
                not fk or fk in cols.get(str(table.get("name", "")).lower(), set()),
                not ref or ref in cols.get(target, set()),
            ):
                checks += 1
                ok += int(bool(condition))
    scores["fk_checkable"] = _ratio(structured, declared)
    scores["fk_integrity"] = _ratio(ok, checks)

    # (d) are acceptance criteria checkable?
    criteria = [str(c) for f in features for c in (f.get("acceptance_criteria") or [])]
    if criteria:
        structured_criteria = sum(
            1 for c in criteria
            if any(h in c.lower() for h in _TESTABLE_HINTS) or re.search(r"\d", c))
        scores["criteria_structured"] = _ratio(structured_criteria, len(criteria))

    # (e) are non-functional requirements quantified?
    nfrs = [str(n) for n in ((requirements or {}).get("non_functional_requirements") or [])]
    if nfrs:
        quantified = sum(1 for n in nfrs if re.search(r"\d", n))
        vague = sum(1 for n in nfrs
                    if not re.search(r"\d", n) and any(v in n.lower() for v in _VAGUE))
        scores["nfr_quantified"] = _ratio(quantified, len(nfrs))
        scores["nfr_vague"] = _ratio(vague, len(nfrs))

    graded = [v for k, v in scores.items() if v is not None and k != "nfr_vague"]
    scores["composite"] = round(statistics.mean(graded), 4) if graded else None
    return scores


# ---------------------------------------------------------------------------
# 4. recall against the hand-written reference
# ---------------------------------------------------------------------------

def _haystacks(run: Dict[str, Any]) -> Dict[str, str]:
    """The text the gold keywords are matched against, per kind.

    The schema is taken from the run's own schema artifact first and from
    `requirements.database_schema` only as a fallback. Reading it from
    requirements alone -- which is what this did -- scored zero entity recall
    for every arm that writes the schema as its own file, and that is most of
    them: NOCREW and CREWAI store it separately, CREW embeds it. So every
    NOCREW and CREWAI run scored exactly 0.500 and every CREW run exactly
    1.000, and the whole of that gap was where the tables were kept, not what
    was in them.
    """
    requirements = run["requirements"] or {}
    features = _features(requirements)
    feature_text = " ".join(
        " ".join([str(f.get("name", "")), str(f.get("description", ""))] +
                 [str(s) for s in (f.get("user_stories") or [])])
        for f in features).lower()
    schema = run.get("schema") or requirements.get("database_schema") or {}
    tables = (schema.get("tables") or []) if isinstance(schema, dict) else []
    table_text = " ".join(
        f"{t.get('name', '')} {t.get('purpose', '')}" for t in tables
        if isinstance(t, dict)).lower()
    return {"features": feature_text, "entities": table_text}


def gold_recall(run: Dict[str, Any], gold: Dict[str, Any]) -> Dict[str, Any]:
    spec = (gold.get("projects") or {}).get(str(run["project_id"]))
    if not spec:
        return {}
    text = _haystacks(run)
    out: Dict[str, Any] = {}
    for kind in ("features", "entities"):
        groups = spec.get(kind) or {}
        hay = text[kind]
        found: Dict[str, List[str]] = {}
        for tier in ("required", "expected"):
            found[tier] = [item["id"] for item in (groups.get(tier) or [])
                           if any(k.lower() in hay for k in item["any_of"])]
        req_total = len(groups.get("required") or [])
        broad_total = req_total + len(groups.get("expected") or [])
        out[f"{kind}_recall_required"] = _ratio(len(found["required"]), req_total)
        out[f"{kind}_recall_broad"] = _ratio(
            len(found["required"]) + len(found["expected"]), broad_total)
        out[f"{kind}_missing_required"] = [
            item["id"] for item in (groups.get("required") or [])
            if item["id"] not in found["required"]]
    both = [v for k, v in out.items() if k.endswith("_recall_required") and v is not None]
    out["recall_required"] = round(statistics.mean(both), 4) if both else None
    return out


# ---------------------------------------------------------------------------
# aggregation and reporting
# ---------------------------------------------------------------------------

def _mean_sd(values: List[float]) -> str:
    values = [v for v in values if v is not None]
    if not values:
        return "    --   "
    if len(values) == 1:
        return f"{values[0]:>8.3f}"
    return f"{statistics.mean(values):>8.3f}±{statistics.stdev(values):.3f}"


def score_all(runs_dir: Path, gold: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = []
    for run in iter_runs(runs_dir):
        rows.append({
            "condition": run["condition"],
            "repeat": run["repeat"],
            "project_id": run["project_id"],
            "performance": performance(run),
            "cost": cost(run),
            "quality_deterministic": deterministic_quality(run),
            "quality_gold": gold_recall(run, gold),
        })
    return rows


def report(rows: List[Dict[str, Any]]) -> None:
    conditions = sorted({r["condition"] for r in rows})
    print(f"{'cond':<8} {'n':>3} {'PCR':>5} {'latency s':>12} {'tokens':>12} "
          f"{'calls':>6} {'consistency':>13} {'gold recall':>13}")
    print("-" * 80)
    for cond in conditions:
        group = [r for r in rows if r["condition"] == cond]
        n = len(group)
        pcr = sum(r["performance"]["completed"] for r in group) / n
        lat = [r["performance"]["total_latency_s"] for r in group]
        tok = [r["cost"]["total_tokens"] for r in group if r["cost"]["source"] != "none"]
        calls = [r["cost"]["calls"] for r in group if r["cost"]["source"] != "none"]
        comp = [r["quality_deterministic"].get("composite") for r in group]
        goldv = [r["quality_gold"].get("recall_required") for r in group]
        print(f"{cond:<8} {n:>3} {pcr:>5.2f} {_mean_sd(lat):>12} "
              f"{(statistics.mean(tok) if tok else 0):>12,.0f} "
              f"{(statistics.mean(calls) if calls else 0):>6.1f} "
              f"{_mean_sd(comp):>13} {_mean_sd(goldv):>13}")

    print("\nDeterministic sub-scores (mean over runs):")
    keys = ["feature_fields", "req_has_screen", "req_has_table", "req_has_task",
            "not_orphaned", "fk_checkable", "fk_integrity", "criteria_structured",
            "nfr_quantified"]
    print(f"{'cond':<8}" + "".join(f"{k[:13]:>15}" for k in keys))
    for cond in conditions:
        group = [r for r in rows if r["condition"] == cond]
        line = f"{cond:<8}"
        for key in keys:
            values = [r["quality_deterministic"].get(key) for r in group]
            values = [v for v in values if v is not None]
            line += f"{(statistics.mean(values) if values else float('nan')):>15.3f}"
        print(line)

    missing = {}
    for row in rows:
        for key, value in row["quality_gold"].items():
            if key.endswith("_missing_required") and value:
                missing.setdefault(row["condition"], []).extend(value)
    if missing:
        print("\nRequired reference items never produced:")
        for cond, items in sorted(missing.items()):
            counts: Dict[str, int] = {}
            for item in items:
                counts[item] = counts.get(item, 0) + 1
            pretty = ", ".join(f"{k}×{v}" for k, v in sorted(counts.items()))
            print(f"  {cond:<8} {pretty}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=Path, default=ROOT / "evaluation" / "runs_crew_vs_direct")
    parser.add_argument("--gold", type=Path, default=GOLD_PATH)
    parser.add_argument("--json", type=Path, help="Write the per-run scores here.")
    args = parser.parse_args()

    if not args.runs.exists():
        print(f"error: {args.runs} does not exist", flush=True)
        return 1
    gold = _read(args.gold) or {}
    if not gold:
        print(f"warning: no reference specification at {args.gold}; "
              "recall will be blank", flush=True)

    rows = score_all(args.runs, gold)
    if not rows:
        print(f"error: no runs under {args.runs}", flush=True)
        return 1
    print(f"scored {len(rows)} runs from {args.runs}\n")
    report(rows)
    if args.json:
        args.json.write_text(json.dumps(rows, indent=2, default=str), encoding="utf-8")
        print(f"\nper-run scores -> {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
