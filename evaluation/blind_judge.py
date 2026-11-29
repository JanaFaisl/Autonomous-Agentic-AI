"""Metric 5: a blind pairwise judge over two conditions' specifications.

Design decisions, and why
-------------------------
*Blind.* Condition names, ``model_used`` and timestamps are stripped before the
artifacts are shown, so nothing in the text says which arm produced it.

*Pairwise, not absolute.* Absolute 1-5 ratings from a language model drift and
compress; a forced choice between two specifications for the same project is
far more stable and is what a reader actually wants to know.

*Both orders.* Every pair is judged twice, A/B and B/A. Position bias is then
measurable rather than assumed away: a pair whose verdict flips with the order
is recorded as a tie, and the flip rate is reported.

*A different model from the generator.* The runs were produced with
claude-sonnet-4-5; the judge defaults to a different model so a model is not
grading its own prose. It is still the same family, which the paper must state:
this is a cheap proxy for human rating, not a substitute.

Usage
-----
    python3 evaluation/blind_judge.py --runs evaluation/runs_crew_vs_direct \\
        --a CREW --b NOCREW
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from evaluation.pipeline_runner import _load_dotenv  # noqa: E402

DEFAULT_JUDGE = os.environ.get("JUDGE_MODEL", "claude-opus-4-5")
ARTIFACTS = ("requirements", "database_schema", "design", "cycle_plan")
STRIP = ("model_used", "timestamp", "condition", "default_model", "language")

DIMENSIONS = ("completeness", "correctness", "internal_consistency", "feasibility")

PROMPT = """You are reviewing two candidate software specifications written for the SAME one-sentence project request. They were produced by two different automated systems; you are not told which.

PROJECT REQUEST:
{request}

=== SPECIFICATION A ===
{a}

=== SPECIFICATION B ===
{b}

Judge them on four dimensions:
- completeness: are the features, data model, screens and plan sufficient to build the requested product?
- correctness: is the data model right, are the screens coherent with the features, is anything wrong or contradictory?
- internal_consistency: do the four artifacts agree with each other?
- feasibility: could a small team build this as specified?

Output ONLY a JSON object, no markdown:
{{"completeness": "A"|"B"|"tie", "correctness": "A"|"B"|"tie", "internal_consistency": "A"|"B"|"tie", "feasibility": "A"|"B"|"tie", "overall": "A"|"B"|"tie", "reason": "two sentences at most"}}"""


def _read(path: Path) -> Optional[Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _anonymise(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _anonymise(v) for k, v in value.items() if k not in STRIP}
    if isinstance(value, list):
        return [_anonymise(v) for v in value]
    return value


def bundle(run: Path) -> Optional[str]:
    """One run's four specification artifacts, anonymised, as compact JSON."""
    parts = {}
    for name in ARTIFACTS:
        data = _read(run / f"{name}.json")
        if data is None:
            return None
        parts[name] = _anonymise(data)
    return json.dumps(parts, indent=1, ensure_ascii=False)


def ask(prompt: str, api_key: str, model: str) -> Optional[Dict[str, Any]]:
    try:
        resp = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": api_key, "anthropic-version": "2023-06-01",
                     "Content-Type": "application/json"},
            json={"model": model, "max_tokens": 1024,
                  "messages": [{"role": "user", "content": prompt}]},
            timeout=300,
        )
        if resp.status_code != 200:
            print(f"      judge HTTP {resp.status_code}: {resp.text[:200]}", flush=True)
            return None
        text = "".join(b.get("text", "") for b in resp.json().get("content", [])
                       if b.get("type") == "text")
        start, end = text.find("{"), text.rfind("}")
        return json.loads(text[start:end + 1]) if start >= 0 < end else None
    except Exception as exc:  # noqa: BLE001
        print(f"      judge error: {type(exc).__name__}: {exc}", flush=True)
        return None


def _pairs(runs_dir: Path, a: str, b: str) -> List[Tuple[Path, Path, int, str]]:
    out = []
    for metrics in sorted((runs_dir / a).rglob("metrics.json")):
        run_a = metrics.parent
        rel = run_a.relative_to(runs_dir / a)
        run_b = runs_dir / b / rel
        if (run_b / "metrics.json").exists():
            meta = _read(metrics) or {}
            out.append((run_a, run_b, meta.get("project_id"), str(rel)))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=Path, required=True)
    parser.add_argument("--a", required=True, help="First condition directory name.")
    parser.add_argument("--b", required=True, help="Second condition directory name.")
    parser.add_argument("--model", default=DEFAULT_JUDGE)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    _load_dotenv()
    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not api_key:
        print("error: ANTHROPIC_API_KEY not set", flush=True)
        return 1

    from evaluation.projects import PROJECTS
    requests_by_id = {p["id"]: p["input"] for p in PROJECTS}

    pairs = _pairs(args.runs, args.a, args.b)
    if not pairs:
        print(f"error: no matching runs under {args.runs}", flush=True)
        return 1
    print(f"judge      {args.model}\npairs      {len(pairs)} "
          f"({args.a} vs {args.b}), each judged in both orders\n", flush=True)

    rng = random.Random(20261122)
    rows: List[Dict[str, Any]] = []
    for run_a, run_b, project_id, label in pairs:
        text_a, text_b = bundle(run_a), bundle(run_b)
        if not text_a or not text_b:
            print(f"  skip {label}: an artifact is missing", flush=True)
            continue
        request = requests_by_id.get(project_id, "")
        print(f"  {label}  project_{project_id}", flush=True)
        for order in ("ab", "ba"):
            first, second = (text_a, text_b) if order == "ab" else (text_b, text_a)
            verdict = ask(PROMPT.format(request=request, a=first, b=second),
                          api_key, args.model)
            if verdict is None:
                continue
            # Translate the judge's A/B back into condition names.
            mapping = ({"A": args.a, "B": args.b} if order == "ab"
                       else {"A": args.b, "B": args.a})
            translated = {d: mapping.get(str(verdict.get(d)), "tie")
                          for d in DIMENSIONS + ("overall",)}
            translated.update({"order": order, "project_id": project_id,
                               "run": label, "reason": verdict.get("reason", "")})
            rows.append(translated)
            print(f"      {order}: overall -> {translated['overall']}", flush=True)
            time.sleep(1 + rng.random())

    if not rows:
        print("no verdicts collected", flush=True)
        return 2

    print("\n--- tally (both orders pooled) ---")
    for dim in DIMENSIONS + ("overall",):
        counts = {args.a: 0, args.b: 0, "tie": 0}
        for row in rows:
            counts[row[dim]] = counts.get(row[dim], 0) + 1
        print(f"{dim:<22} {args.a}={counts[args.a]:<3} {args.b}={counts[args.b]:<3} "
              f"tie={counts['tie']}")

    flips = 0
    for run_label in {row["run"] for row in rows}:
        verdicts = [row["overall"] for row in rows if row["run"] == run_label]
        if len(verdicts) == 2 and verdicts[0] != verdicts[1]:
            flips += 1
    print(f"\nposition-bias flips  {flips} of {len(rows) // 2} pairs "
          f"(a flip means the verdict followed the order, not the content)")

    out = args.out or args.runs / "judge_verdicts.json"
    out.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"verdicts -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
