"""Benchmark of the Memory model on the closed scenes of the Pietralta fixture.

Each case replays one task with the current prompts and checks the result: the code counts and compares, and a ChatGPT
judge reads what the character lived and grades the rest, so no regex pushes a model towards one wording. Nothing is
saved: the fixture is copied to a temporary project. Run it before and after a change of prompts or checks, with the
Memory model of config/settings.json or another Ollama model.

    ./rpg bench [--task recall|unify|profile] [--model OLLAMA_TAG] [--runs N] [--case TEXT] [--show] [--no-judge]
                [--judge-model ID]
"""
import argparse
import json
import statistics
import tempfile
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from app.llm.provider import Settings
from app.paths import REPO_ROOT
from bench import profile, recall, unify
from bench.common import HERE, retrying, temporary_project
from bench.judge import grade_names, judge, judge_profile


TASKS = {task.NAME: task for task in (recall, unify, profile)}
RESULTS = REPO_ROOT / ".local" / "bench" / "results"
# The judge grades from 1 to 5: a run passes when no criterion is below this.
PASS_GRADE = 4


def grade_failures(verdict, compared_only: set[str]) -> list[str]:
    """The criteria the judge graded below PASS_GRADE, with its problems."""
    low = [f"{name} {getattr(verdict, name)}" for name in grade_names(verdict)
           if name not in compared_only and getattr(verdict, name) < PASS_GRADE]
    return [f"judge: {', '.join(low)}", *(f"  - {problem}" for problem in verdict.problems)] if low else []


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--task", choices=[*TASKS, "all"], default="all")
    parser.add_argument("--model", help="an Ollama model for the Memory task, instead of the configured one")
    parser.add_argument("--runs", type=int, default=2, help="runs of each case (default 2)")
    parser.add_argument("--case", default="", help="only the cases whose name contains this text")
    parser.add_argument("--show", action="store_true", help="print the memories of every run")
    parser.add_argument("--no-judge", action="store_true", help="only the deterministic checks")
    parser.add_argument("--judge-model", help="the ChatGPT model that judges (default: the configured Memory model)")
    arguments = parser.parse_args()
    tasks = list(TASKS.values()) if arguments.task == "all" else [TASKS[arguments.task]]

    results = []
    with tempfile.TemporaryDirectory() as directory:
        project = temporary_project(Path(directory))
        settings = Settings.read(project.settings_path)
        judge_model = arguments.judge_model or (settings.memory.model if settings.memory.provider == "chatgpt" else "")
        if not arguments.no_judge and not judge_model:
            parser.error("the Memory model is not ChatGPT: pass --judge-model or --no-judge")
        for task in tasks:
            cases = json.loads((HERE / f"{task.NAME}_cases.json").read_text(encoding="utf-8"))
            graded = []
            for case in (case for case in cases if arguments.case in case["name"]):
                for number in range(1, arguments.runs + 1):
                    attempt = retrying(partial(task.attempt, project, settings, case, arguments.model))
                    failures, verdict = attempt.failures, None
                    if not arguments.no_judge:
                        verdict = retrying(partial(
                            judge, judge_profile(judge_model), task.INSTRUCTIONS, attempt.sources, task.VERDICT,
                        ))
                        failures = failures + grade_failures(verdict, task.COMPARED_ONLY)
                        graded.append(verdict)
                    names = [] if verdict is None else grade_names(verdict)
                    grades = "".join(f" {name[:4]}={getattr(verdict, name)}" for name in names)
                    print(f"[{task.NAME}] {case['name']} run {number}: {'ok' if not failures else 'FAIL'} "
                          f"({attempt.seconds:.0f}s){grades}")
                    for failure in failures:
                        print(f"    {failure}")
                    if arguments.show:
                        for line in attempt.lines:
                            print(f"    {line}")
                    results.append({
                        "task": task.NAME, "case": case["name"], "failures": failures, "seconds": round(attempt.seconds, 1),
                        "lines": attempt.lines, "verdict": verdict and verdict.model_dump(),
                    })
            if graded:
                means = ", ".join(f"{name} {statistics.mean(getattr(v, name) for v in graded):.1f}"
                                  for name in grade_names(graded[0]))
                print(f"[{task.NAME}] mean grades: {means}")

    if not results:
        parser.error("no case matches")
    passed = sum(not result["failures"] for result in results)
    print(f"\nPassed {passed}/{len(results)} runs, median {statistics.median(r['seconds'] for r in results):.0f}s per run")
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"{datetime.now(UTC).astimezone():%Y-%m-%dT%H-%M-%S}.json"
    path.write_text(json.dumps({"model": arguments.model or "configured", "results": results}, indent=1,
                               ensure_ascii=False), encoding="utf-8")
    print(f"Details in {path.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
