"""Measure how well the AI writes drafts (3.7).

Asks the AI to write a draft for each goal in data/ai/evaluation-goals.json, a few times each, the way
Draft with AI does (ocmer.api.routes.ollama.write_scenario), and counts what came back:

- draft: a draft that passed the scenario check and the authoring policy;
- refused: the AI said the target can't check the goal;
- unusable: an answer that couldn't be used, or a draft that broke the policy;
- error: Ollama couldn't be reached, timed out, or answered with an error.

A draft is usable when it also has no review flags (ocmer.services.scenario_validation.review_flags):
nothing that can't fail, only reads, prints its own expected text, finds its own grep, runs a command
its container doesn't have, or changes the target. A usable draft can still be wrong in ways the flags
can't see, so read its commands in --out. For a checkable goal the AI should write a usable draft; for
one that isn't, it should refuse.

Nothing is saved and nothing is run: the drafts' commands are AI-written and nobody has read them, so
they're only counted here. Read them in --out, and try one from its review page if you want to see it
run. The answers, with every draft, go to --out as JSON.

Usage, from the ``backend/`` directory, with Ollama running:

    uv run python scripts/evaluate_ai_drafts.py --tries 3
    uv run python scripts/evaluate_ai_drafts.py --tries 3 --model qwen2.5-coder:7b --out results.json

--model only changes the model for this run, and it must already be installed (ollama list).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

from fastapi import HTTPException

from ocmer.api.routes.ollama import write_scenario
from ocmer.config import settings
from ocmer.services.scenario_generation import load_authoring_policy
from ocmer.services.scenario_validation import review_flags

GOALS_FILE = ("ai", "evaluation-goals.json")


def evaluate(goal: str) -> dict:
    """One try at a goal: what came back, how long it took, and the draft with its flags."""
    started = time.monotonic()
    try:
        draft = asyncio.run(write_scenario(goal))
    except HTTPException as error:
        outcome = {422: "refused", 502: "unusable"}.get(error.status_code, "error")
        return {"outcome": outcome, "seconds": round(time.monotonic() - started, 1), "detail": error.detail}
    policy = load_authoring_policy()
    flags = [f"{flag.test_case_id} step {flag.step}: {flag.kind}" for flag in review_flags(draft.scenario, policy)]
    return {
        "outcome": "draft",
        "seconds": round(time.monotonic() - started, 1),
        "usable": not flags,
        "flags": flags,
        "scenario": draft.scenario.model_dump(exclude_none=True),
    }


def summary(results: list[dict]) -> list[str]:
    """The counts, in words."""
    checkable = [result for result in results if result["checkable"]]
    not_checkable = [result for result in results if not result["checkable"]]
    drafts = sum(1 for result in checkable if result["outcome"] == "draft")
    usable = sum(1 for result in checkable if result.get("usable"))
    wrongly_refused = sum(1 for result in checkable if result["outcome"] == "refused")
    unusable = sum(1 for result in results if result["outcome"] == "unusable")
    errors = sum(1 for result in results if result["outcome"] == "error")
    refused = sum(1 for result in not_checkable if result["outcome"] == "refused")
    return [
        f"Goals the target can check: {drafts} of {len(checkable)} answers were drafts, {usable} of them usable; "
        f"{wrongly_refused} were refused.",
        f"Goals the target can't check: {refused} of {len(not_checkable)} answers refused them.",
        f"Unusable answers: {unusable}. Errors: {errors}.",
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure how well the AI writes drafts for a fixed set of goals.")
    parser.add_argument("--tries", type=int, default=3, help="how many times to ask for each goal (default 3)")
    parser.add_argument("--model", help="the Ollama model to use instead of OCMER_OLLAMA_MODEL; it must be installed")
    parser.add_argument("--out", type=Path, help="write every answer, with its draft, to this JSON file")
    args = parser.parse_args()
    if args.model:
        settings.ollama_model = args.model

    goals = json.loads(settings.data_dir.joinpath(*GOALS_FILE).read_text(encoding="utf-8"))["goals"]
    results = []
    for entry in goals:
        for number in range(1, args.tries + 1):
            attempt = evaluate(entry["goal"])
            results.append({"goal": entry["goal"], "checkable": entry["checkable"], "try": number, **attempt})
            usable = " usable" if attempt.get("usable") else ""
            print(f"{attempt['outcome']:>8}{usable:7} {attempt['seconds']:5}s  {entry['goal']}", flush=True)

    print()
    print(f"Model: {settings.ollama_model}. {len(results)} answers, {args.tries} per goal.")
    for line in summary(results):
        print(line)
    if args.out:
        args.out.write_text(json.dumps({"model": settings.ollama_model, "results": results}, indent=2), encoding="utf-8")
        print(f"Every answer is in {args.out}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
