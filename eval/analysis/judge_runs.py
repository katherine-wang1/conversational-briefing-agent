"""T2 grounding judge over evaluation runs (docs/eval-plan.md T2, F-4).

Every brief story of every day record in a run is judged whole by the story-level `faithfulness_story`
judge (the narrative brief's sentences can't be judged alone), against that story's own source pack.
The judge model is the `judge.faithfulness_story` role in config/models.yaml (an OpenAI model on
OpenRouter; never the agent's family), or `--model` to override it (e.g. the one
`eval/analysis/select_judge.py` picked).

    python -m eval.analysis.judge_runs --runs final-full final-b5 final-nocc

Writes `<runs-dir>/<run>/judged/faithfulness_story.json`: the pooled `FaithfulnessGrade` (claim counts,
per-story rates, flagged sentences, raw judge results) plus `owners` (brief_id -> [profile, day]) and
the judge model. `eval/analysis/compare_arms.py` reads it for the T2 tables. Judge calls are cached by
model, prompt and input, so re-running after a crash only pays for what is missing.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
from typing import Any

from eval.graders import brief as gbrief
from eval.runner.traces import RUNS_DIR, load_day_records

JUDGED = "judged/faithfulness_story.json"


def judge_client(model: str | None = None, ledger_dir: Path | None = None, *, cache: bool = True) -> Any:
    """The judge's ModelClient: the router (role from config/models.yaml), or bound to `model` on
    OpenRouter. Calls go to `<ledger_dir>/judge_ledger.jsonl` and an on-disk call cache."""
    from app.config.loader import ModelRole
    from app.llm.cache import CallCache
    from app.llm.factory import get_client
    from app.llm.router import BoundModelClient

    ledger_dir = Path(ledger_dir or os.environ.get("EVAL_LEDGER_DIR") or RUNS_DIR)
    ledger_dir.mkdir(parents=True, exist_ok=True)
    router = get_client(ledger_path=str(ledger_dir / "judge_ledger.jsonl"))
    if router is None:
        raise SystemExit("OPENROUTER_API_KEY not set")
    router.cache = CallCache(str(RUNS_DIR / "judge_cache.sqlite")) if cache else None
    if model:
        return BoundModelClient(router, ModelRole(provider="openrouter", model=model))
    return router


def assert_not_agent_family(model: str) -> None:
    """The T2 judge must not share the agent's model family (writer/repair Sonnet, claim check Haiku)."""
    if model.startswith("anthropic/") or "claude" in model.lower():
        raise SystemExit(f"judge model {model!r} is Anthropic, like the agent (no self-grading)")


def resolved_judge_model(model: str | None) -> str:
    from app.config import loader

    if model:
        return model
    r = loader.models().for_role("judge.faithfulness_story")
    if r.provider != "openrouter":
        raise SystemExit(f"judge.faithfulness_story is on {r.provider}; the evaluation judges on OpenRouter")
    return r.model


async def judge_run(
    client: Any, run_id: str, *, runs_dir: Path = RUNS_DIR, concurrency: int = 8, model: str = ""
) -> dict[str, Any]:
    recs = load_day_records(runs_dir, run_id)
    if not recs:
        raise FileNotFoundError(f"no traces for {run_id} in {runs_dir}")
    ordered = sorted(recs.items(), key=lambda kv: (kv[0][0], kv[0][1]))
    pairs = [(rec.brief, rec.packs) for _, rec in ordered]
    grade = await gbrief.grade_faithfulness(client, pairs, level="story", concurrency=concurrency)
    out = grade.model_dump(mode="json")
    out["run_id"] = run_id
    out["judge_model"] = model
    out["owners"] = {rec.brief.brief_id: [pid, d.isoformat()] for (pid, d), rec in ordered}
    p = runs_dir / run_id / JUDGED
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=1))
    return out


def main(argv: list[str] | None = None) -> int:
    from app.config.env_file import load_env_file

    load_env_file()
    ap = argparse.ArgumentParser(prog="python -m eval.analysis.judge_runs")
    ap.add_argument("--runs", nargs="+", required=True)
    ap.add_argument("--runs-dir", type=Path, default=RUNS_DIR)
    ap.add_argument("--model", help="judge model on OpenRouter (default: the judge.faithfulness_story role)")
    ap.add_argument("--concurrency", type=int, default=8)
    a = ap.parse_args(argv)
    model = resolved_judge_model(a.model)
    assert_not_agent_family(model)
    client = judge_client(a.model)
    failed = 0
    for r in a.runs:
        out = asyncio.run(judge_run(client, r, runs_dir=a.runs_dir, concurrency=a.concurrency, model=model))
        n_stories = len(out["per_story"])
        print(
            f"{r}: {n_stories} stories, {out['claims']} claims judged by {model}: "
            f"supported {out['supported']}, partial {out['partial']}, unsupported {out['unsupported']} "
            f"(supported rate {out['supported_rate']})"
        )
        failed += n_stories == 0
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
